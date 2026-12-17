"""Offline-Test: simuliert Travelpayouts und ntfy auf localhost und laesst alert.py
mehrere Tage laufen. Aufruf:  python3 tests/test_offline.py
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CITIES = [
    {"code": "NYC", "name": "New York", "country_code": "US", "coordinates": {"lat": 40.71, "lon": -74.0}, "name_translations": {"en": "New York"}},
    {"code": "MCT", "name": "Muscat", "country_code": "OM", "coordinates": {"lat": 23.59, "lon": 58.28}, "name_translations": {"en": "Muscat"}},
    {"code": "BKK", "name": "Bangkok", "country_code": "TH", "coordinates": {"lat": 13.75, "lon": 100.5}, "name_translations": {"en": "Bangkok"}},
    {"code": "LIS", "name": "Lisbon", "country_code": "PT", "coordinates": {"lat": 38.72, "lon": -9.14}, "name_translations": {"en": "Lisbon"}},
    {"code": "BCN", "name": "Barcelona", "country_code": "ES", "coordinates": {"lat": 41.39, "lon": 2.17}, "name_translations": {"en": "Barcelona"}},
    {"code": "CPT", "name": "Cape Town", "country_code": "ZA", "coordinates": {"lat": -33.92, "lon": 18.42}, "name_translations": {"en": "Cape Town"}},
]
BASE = {"NYC": 620, "MCT": 540, "BKK": 780, "LIS": 160, "BCN": 120, "CPT": 900}

STATE = {"day": 0, "pushes": [], "requests": 0}


def fake_offers(origin, month, kind):
    out = []
    for dest, base in BASE.items():
        if dest == origin:
            continue
        rnd = random.Random(f"{origin}{dest}{month}{kind}{STATE['day']}")
        price = base * (1 if kind == "RT" else 0.6) * rnd.uniform(0.9, 1.1)
        # Tag 6: Fehlertarif ZRH-NYC im 3. Monat, Tag 6: stark reduziert FRA-BKK
        if STATE["day"] >= 6 and origin == "ZRH" and dest == "NYC" and month.endswith(("03", "04")) and kind == "RT":
            price = 140
        if STATE["day"] >= 6 and origin == "FRA" and dest == "BKK" and kind == "RT":
            price = base * 0.38
        # ein Angebot mit 3 Umstiegen, nur 45% guenstiger -> darf nicht kommen
        transfers = 3 if dest == "CPT" else 1
        if STATE["day"] >= 6 and origin == "ZRH" and dest == "CPT" and kind == "RT":
            price = base * 0.55
        dep = f"{month}-15T09:00:00+01:00"
        ret = f"{month}-25T18:00:00+01:00" if kind == "RT" else None
        out.append({"origin": origin, "destination": dest, "price": round(price), "airline": "LX",
                    "departure_at": dep, "return_at": ret, "transfers": transfers,
                    "return_transfers": transfers if kind == "RT" else 0,
                    "link": f"/search/{origin}1503{dest}25031?t=x"})
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        STATE["requests"] += 1
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        assert self.headers.get("X-Access-Token") == "testtoken"
        if u.path == "/data/en/cities.json":
            return self._send(CITIES)
        if u.path == "/aviasales/v3/prices_for_dates":
            assert q.get("currency") == "chf"
            kind = "OW" if q.get("one_way") == "true" else "RT"
            return self._send({"success": True, "data": fake_offers(q["origin"], q["departure_at"], kind), "currency": "chf"})
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        STATE["pushes"].append(json.loads(self.rfile.read(n)))
        self._send({"id": "x"})


def run(env):
    r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "alert.py")], env=env,
                       capture_output=True, text=True, timeout=300)
    print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "", r.stderr[-500:])
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    tmp = tempfile.mkdtemp()
    try:
        env = dict(os.environ, TP_TOKEN="testtoken", NTFY_TOPIC="geheim", NTFY_SERVER=base,
                   API_BASE=base, APP_URL="https://beispiel.github.io/flugalarm/",
                   STATE_DIR=os.path.join(tmp, "state"), API_PAUSE="0", OUT_FILE=os.path.join(tmp, "docs", "deals.json"))
        # Preisgedaechtnis ueber mehrere "Tage" aufbauen, indem wir das Datum im Verlauf verschieben
        for day in range(7):
            STATE["day"] = day
            run(env)
            hp = os.path.join(tmp, "state", "history.json.gz")
            import gzip
            with gzip.open(hp, "rt") as f:
                h = json.load(f)
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            fake = (datetime.now(timezone.utc) - timedelta(days=7 - day)).strftime("%Y-%m-%d")
            if day < 6:
                for k in h:
                    if today in h[k]:
                        h[k][fake] = h[k].pop(today)
                with gzip.open(hp, "wt") as f:
                    json.dump(h, f)
        out = json.load(open(os.path.join(tmp, "docs", "deals.json")))
        active = [d for d in out["deals"] if d["active"]]
        print(f"\nAbfragen: {STATE['requests']}, Deals aktiv: {len(active)}, Push gesamt: {len(STATE['pushes'])}")
        for d in active[:10]:
            print(f"  {d['level']:6} {d['from']}->{d['to']} {d['type']} {d['depart']} CHF {d['price']} "
                  f"normal {d['normal']} -{round(d['discount']*100)}% stops {d['stops']} [{d['normal_source']}]")
        levels = {(d["from"], d["to"], d["level"]) for d in active}
        assert ("ZRH", "NYC", "fehler") in levels, "Fehlertarif ZRH-NYC fehlt"
        assert any(d["from"] == "FRA" and d["to"] == "BKK" and d["level"] == "stark" for d in active), "FRA-BKK fehlt"
        assert not any(d["from"] != "ZRH" and d["to"] in ("LIS", "BCN") for d in active), "Kurzstrecke ab Hub gemeldet"
        assert not any(d["to"] == "CPT" for d in active), "CPT mit 3 Umstiegen bei nur 45% haette nicht kommen duerfen"
        assert STATE["pushes"], "keine Push-Nachricht"
        p = STATE["pushes"][0]
        assert p["topic"] == "geheim" and p["click"].startswith("https://beispiel.github.io/flugalarm/#")
        print("\nErste Push-Nachricht:\n", json.dumps(p, ensure_ascii=False, indent=1))
        n_before = len(STATE["pushes"])
        run(env)  # gleicher Tag nochmal: keine doppelten Alarme
        assert len(STATE["pushes"]) == n_before, "doppelte Push-Nachrichten"
        shutil.copy(os.path.join(tmp, "docs", "deals.json"), os.path.join(ROOT, "tests", "beispiel-deals.json"))
        print("\nAlle Tests bestanden.")
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
