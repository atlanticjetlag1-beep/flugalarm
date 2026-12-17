#!/usr/bin/env python3
"""Flugpreis-Alarm: findet sehr tiefe Flugpreise ab Zuerich (alle Ziele) und ab
europaeischen Hubs (nur Langstrecke) und meldet sie per ntfy-Push.

Datenquelle: Travelpayouts / Aviasales Data API (gratis, zwischengespeicherte Preise).
Laeuft ohne Zusatzpakete (nur Python-Standardbibliothek).

Umgebungsvariablen:
  TP_TOKEN      Travelpayouts API-Token (Pflicht, ausser im Testmodus)
  NTFY_TOPIC    geheimer ntfy-Kanal (ohne Kanal wird nichts gepusht)
  NTFY_SERVER   Standard https://ntfy.sh
  APP_URL       Adresse der App (GitHub Pages), fuer den Klick auf die Nachricht
  STATE_DIR     Ordner fuer das Preisgedaechtnis (Standard: state)
  OUT_FILE      Ausgabe fuer die App (Standard: docs/deals.json)
  API_BASE      Standard https://api.travelpayouts.com
  TEST_PUSH=1   schickt nur eine Test-Nachricht und beendet sich
  DRY_RUN=1     sucht und rechnet, schickt aber keine Push-Nachrichten
"""
import gzip
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

HERE = os.path.dirname(os.path.abspath(__file__))

ORIGINS = {
    "ZRH": {"name": "Zürich", "lat": 47.4647, "lon": 8.5492},
    "FRA": {"name": "Frankfurt", "lat": 50.0379, "lon": 8.5622},
    "MUC": {"name": "München", "lat": 48.3538, "lon": 11.7861},
    "CDG": {"name": "Paris", "lat": 49.0097, "lon": 2.5479},
    "AMS": {"name": "Amsterdam", "lat": 52.3105, "lon": 4.7683},
    "LHR": {"name": "London", "lat": 51.4700, "lon": -0.4543},
    "VIE": {"name": "Wien", "lat": 48.1103, "lon": 16.5697},
    "MXP": {"name": "Mailand", "lat": 45.6306, "lon": 8.7281},
    "IST": {"name": "Istanbul", "lat": 41.2753, "lon": 28.7519},
    "MAD": {"name": "Madrid", "lat": 40.4983, "lon": -3.5676},
    "BCN": {"name": "Barcelona", "lat": 41.2974, "lon": 2.0833},
    "CPH": {"name": "Kopenhagen", "lat": 55.6180, "lon": 12.6508},
}

REGION_COUNTRIES = {
    "Europa": "AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GE GI GR HR HU IE IS IT XK LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM TR UA VA AM AZ",
    "Nordamerika": "US CA MX GL PM BM",
    "Lateinamerika & Karibik": "AR BO BR CL CO EC GY PE PY SR UY VE GF BZ CR GT HN NI PA SV AG AI AW BB BL BQ BS CU CW DM DO GD GP HT JM KN KY LC MF MQ MS PR SX TC TT VC VG VI",
    "Afrika": "DZ AO BJ BW BF BI CM CV CF TD KM CG CD CI DJ EG GQ ER SZ ET GA GM GH GN GW KE LS LR LY MG MW ML MR MU YT MA MZ NA NE NG RE RW SH ST SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW",
    "Naher Osten": "AE BH IL IQ IR JO KW LB OM PS QA SA SY YE",
    "Asien": "AF BD BT BN KH CN HK IN ID JP KZ KG LA MO MY MV MN MM NP KP PK PH SG KR LK TW TJ TH TL TM UZ VN",
    "Ozeanien": "AU NZ FJ PF NC PG WS TO VU CK FM GU MH MP NR NU PW SB TV KI",
}
COUNTRY_REGION = {c: r for r, cs in REGION_COUNTRIES.items() for c in cs.split()}


# ----------------------------------------------------------------- Hilfen

def log(*a):
    print(*a, flush=True)


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_json(path, default):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def save_json(path, data, compact=False):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    if path.endswith(".gz"):
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
    else:
        with open(tmp, "w", encoding="utf-8") as f:
            if compact:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def month_list(now, n):
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def next_month(ym):
    y, m = int(ym[:4]), int(ym[5:7]) + 1
    if m > 12:
        y, m = y + 1, 1
    return f"{y:04d}-{m:02d}"


def parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None


# ----------------------------------------------------------------- API

class Api:
    def __init__(self, base, token, pause=0.12):
        self.base = base.rstrip("/")
        self.token = token
        self.pause = pause
        self.requests = 0
        self.errors = 0
        self._last = 0.0

    def get(self, path, params=None, tries=4):
        params = dict(params or {})
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for attempt in range(tries):
            wait = self.pause - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            req = urllib.request.Request(url, headers={
                "X-Access-Token": self.token or "",
                "Accept-Encoding": "gzip",
                "User-Agent": "flugalarm/1.0",
            })
            try:
                self.requests += 1
                with urllib.request.urlopen(req, timeout=40) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                    time.sleep(2 ** attempt * 3)
                    continue
                self.errors += 1
                log(f"  ! HTTP {e.code} bei {path} {params.get('origin', '')} {params.get('departure_at', '')}")
                return None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                if attempt < tries - 1:
                    time.sleep(2 ** attempt * 2)
                    continue
                self.errors += 1
                log(f"  ! Fehler bei {path}: {e}")
                return None
        return None


def load_cities(api, state_dir, now):
    """Staedte mit Land und Koordinaten (einmal pro Woche neu geladen)."""
    path = os.path.join(state_dir, "cities.json.gz")
    cached = load_json(path, None)
    if cached and now.timestamp() - cached.get("ts", 0) < 7 * 86400:
        return cached["cities"]
    data = api.get("/data/en/cities.json")
    if not isinstance(data, list):
        return cached["cities"] if cached else {}
    cities = {}
    for c in data:
        code = c.get("code")
        coord = c.get("coordinates") or {}
        if not code or coord.get("lat") is None:
            continue
        tr = c.get("name_translations") or {}
        cities[code] = {
            "n": tr.get("de") or tr.get("en") or c.get("name") or code,
            "c": c.get("country_code") or "",
            "lat": coord["lat"],
            "lon": coord["lon"],
        }
    save_json(path, {"ts": now.timestamp(), "cities": cities})
    return cities


def fetch_offers(api, cfg, origin, months):
    """Alle zwischengespeicherten Angebote ab einem Abflugort, pro Monat."""
    out = []
    cur = cfg["waehrung"]
    for m in months:
        queries = [
            ("OW", {"one_way": "true"}),
            ("RT", {"one_way": "false", "return_at": m}),
            ("RT", {"one_way": "false", "return_at": next_month(m)}),
        ]
        for kind, extra in queries:
            params = {
                "origin": origin, "departure_at": m, "sorting": "price",
                "direct": "false", "unique": "false", "limit": 1000, "page": 1,
                "currency": cur,
            }
            params.update(extra)
            res = api.get("/aviasales/v3/prices_for_dates", params)
            if not res or res.get("success") is False:
                continue
            for o in res.get("data") or []:
                o["_kind"] = kind
                o["_month"] = m
                o["_origin"] = origin
                out.append(o)
    return out


# ----------------------------------------------------------------- Bewertung

def evaluate(cfg, offers, cities, history, today, now):
    """Bestes Angebot pro Strecke/Typ/Monat finden, mit Normalpreis vergleichen."""
    home = cfg["heimat"]
    min_km = cfg["langstrecke_ab_km"]
    fav_c = set(cfg.get("favoriten_laender", []))
    fav_s = set(cfg.get("favoriten_staedte", []))
    th = cfg["schwellen"]
    best = {}
    for o in offers:
        dest = o.get("destination")
        org = o["_origin"]
        price = o.get("price")
        if not dest or not isinstance(price, (int, float)) or price <= 0:
            continue
        dep = parse_dt(o.get("departure_at"))
        if not dep or dep < now + timedelta(days=1):
            continue
        city = cities.get(dest)
        oc = ORIGINS.get(org)
        if not city or not oc:
            continue
        km = haversine_km(oc["lat"], oc["lon"], city["lat"], city["lon"])
        if km < 150:
            continue
        if org != home and km < min_km:
            continue
        key = f"{org}|{dest}|{o['_kind']}|{o['_month']}"
        if key not in best or price < best[key]["price"]:
            best[key] = {"o": o, "price": price, "km": km, "city": city, "org": org, "dest": dest}

    # Preisgedaechtnis: Tagesminimum pro Strecke/Typ/Monat
    for key, b in best.items():
        h = history.setdefault(key, {})
        if today not in h or b["price"] < h[today]:
            h[today] = b["price"]

    # Querschnitt: Monate derselben Strecke untereinander (fuer den Start)
    route_months = {}
    for key, b in best.items():
        org, dest, kind, _ = key.split("|")
        route_months.setdefault((org, dest, kind), []).append(b["price"])

    deals = []
    need_days = cfg["tage_bis_normalpreis"]
    for key, b in best.items():
        org, dest, kind, month = key.split("|")
        past = [p for d, p in history.get(key, {}).items() if d != today]
        source = None
        if len(past) >= need_days:
            normal = statistics.median(past)
            source = "verlauf"
        else:
            others = route_months.get((org, dest, kind), [])
            if len(others) >= 4:
                normal = statistics.median(others)
                source = "monate"
            else:
                normal = None
        price = b["price"]
        km = b["km"]
        rt_factor = 1 if kind == "RT" else 0.5
        crazy_cut = th["unglaublich_chf_pro_km_retour"] * km * rt_factor
        crazy = km >= min_km and price <= crazy_cut
        disc = (1 - price / normal) if normal else 0.0
        country = b["city"]["c"]
        fav = country in fav_c or dest in fav_s
        if crazy or disc >= th["fehlertarif"]:
            level = "fehler"
        elif disc >= th["stark"]:
            level = "stark"
        elif disc >= (th["gut_favorit"] if fav else th["gut"]):
            level = "gut"
        else:
            continue
        o = b["o"]
        stops = max(int(o.get("transfers") or 0), int(o.get("return_transfers") or 0))
        if stops > cfg["max_umstiege"] and not (crazy or disc >= cfg["mehr_umstiege_ab_rabatt"]):
            continue
        dep = (o.get("departure_at") or "")[:10]
        ret = (o.get("return_at") or "")[:10] if kind == "RT" else ""
        link = o.get("link") or ""
        avia = ("https://www.aviasales.com" + link) if link.startswith("/") else (
            f"https://www.aviasales.com/search/{org}{dep[8:10]}{dep[5:7]}{dest}{(ret[8:10] + ret[5:7]) if ret else ''}1")
        q = f"Flights from {org} to {dest} on {dep}" + (f" through {ret}" if ret else " one way")
        gflights = "https://www.google.com/travel/flights?" + urllib.parse.urlencode(
            {"q": q, "curr": cfg["waehrung"].upper(), "hl": "de"})
        deals.append({
            "id": f"{org}-{dest}-{kind}-{dep}-{ret}",
            "key": key,
            "from": org, "from_name": ORIGINS[org]["name"],
            "to": dest, "to_name": b["city"]["n"], "country": country,
            "region": COUNTRY_REGION.get(country, "Andere"),
            "type": kind, "depart": dep, "return": ret,
            "price": round(price), "normal": round(normal) if normal else None,
            "discount": round(disc, 3), "level": level, "crazy": crazy,
            "normal_source": source, "favorite": fav,
            "stops": int(o.get("transfers") or 0),
            "stops_back": int(o.get("return_transfers") or 0) if kind == "RT" else None,
            "airline": o.get("airline") or "", "km": round(km),
            "links": {"aviasales": avia, "google": gflights},
        })
    return deals, len(best)


def prune_history(history, keep_days, now):
    cut = (now - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    for k in list(history):
        h = {d: p for d, p in history[k].items() if d >= cut}
        if h:
            history[k] = h
        else:
            del history[k]


# ----------------------------------------------------------------- Push

LEVEL_TEXT = {"fehler": "Möglicher Fehlertarif", "stark": "Sehr tiefer Preis", "gut": "Guter Deal"}
LEVEL_TAGS = {"fehler": ["rotating_light", "airplane"], "stark": ["fire", "airplane"], "gut": ["airplane"]}
LEVEL_RANK = {"fehler": 0, "stark": 1, "gut": 2}


def is_quiet(cfg, now):
    q = cfg.get("nachtruhe") or {}
    if not q:
        return False
    tz = ZoneInfo(q.get("zeitzone", "Europe/Zurich")) if ZoneInfo else timezone.utc
    h = now.astimezone(tz).hour
    a, b = q.get("von", 23), q.get("bis", 7)
    return (h >= a or h < b) if a > b else (a <= h < b)


def priority(level, quiet):
    if level == "fehler":
        return 5
    if level == "stark":
        return 3 if quiet else 4
    return 2 if quiet else 3


def fmt_date(d):
    return f"{d[8:10]}.{d[5:7]}." if d else ""


def push(server, topic, payload):
    body = dict(payload)
    body["topic"] = topic
    req = urllib.request.Request(server.rstrip("/"), data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return 200 <= r.status < 300
    except (urllib.error.URLError, TimeoutError) as e:
        log(f"  ! Push fehlgeschlagen: {e}")
        return False


def build_push(d, cfg, app_url, quiet):
    cur = cfg["waehrung"].upper()
    trip = f"{fmt_date(d['depart'])}–{fmt_date(d['return'])}" if d["return"] else f"{fmt_date(d['depart'])} (einfach)"
    stops = "direkt" if max(d["stops"], d["stops_back"] or 0) == 0 else f"{max(d['stops'], d['stops_back'] or 0)}x umsteigen"
    if d["normal"]:
        line2 = f"Statt ca. {cur} {d['normal']} · {round(d['discount'] * 100)}% günstiger"
    else:
        line2 = "Extrem tief für diese Distanz"
    star = " ⭐" if d["favorite"] else ""
    click = (app_url.rstrip("/") + "/#" + urllib.parse.quote(d["id"])) if app_url else d["links"]["aviasales"]
    return {
        "title": f"{LEVEL_TEXT[d['level']]}: {d['from_name']} → {d['to_name']}{star}",
        "message": f"{cur} {d['price']} · {trip} · {stops}\n{line2}\nPreis ist zwischengespeichert – vor dem Buchen kurz prüfen.",
        "priority": priority(d["level"], quiet),
        "tags": LEVEL_TAGS[d["level"]],
        "click": click,
        "actions": [
            {"action": "view", "label": "Ansehen & buchen", "url": d["links"]["aviasales"]},
            {"action": "view", "label": "Google Flights", "url": d["links"]["google"]},
        ],
    }


# ----------------------------------------------------------------- Ablauf

def main():
    cfg = load_json(os.environ.get("CONFIG", os.path.join(HERE, "config.json")), None)
    if not cfg:
        log("config.json fehlt oder ist ungültig.")
        return 2
    state_dir = os.environ.get("STATE_DIR", os.path.join(HERE, "state"))
    out_file = os.environ.get("OUT_FILE", os.path.join(HERE, "docs", "deals.json"))
    token = os.environ.get("TP_TOKEN", "").strip()
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").strip() or "https://ntfy.sh"
    app_url = os.environ.get("APP_URL", "").strip()
    dry = os.environ.get("DRY_RUN") == "1"
    now = datetime.now(timezone.utc)
    quiet = is_quiet(cfg, now)

    if os.environ.get("TEST_PUSH") == "1":
        if not topic:
            log("NTFY_TOPIC fehlt – Test-Nachricht kann nicht gesendet werden.")
            return 1
        ok = push(server, topic, {
            "title": "Flugalarm ist verbunden ✈️",
            "message": "So sehen deine Alarme aus. Tippe hier, um die App zu öffnen.",
            "priority": 3, "tags": ["white_check_mark"],
            "click": app_url or "https://ntfy.sh",
        })
        log("Test-Nachricht gesendet." if ok else "Test-Nachricht fehlgeschlagen.")
        return 0 if ok else 1

    if not token:
        log("TP_TOKEN fehlt. Trage den Travelpayouts-Token als GitHub-Secret ein.")
        return 1

    api = Api(os.environ.get("API_BASE", "https://api.travelpayouts.com"), token,
              pause=float(os.environ.get("API_PAUSE", "0.12")))
    log(f"Start {now.isoformat(timespec='minutes')} · Nachtruhe: {'ja' if quiet else 'nein'}")
    cities = load_cities(api, state_dir, now)
    if not cities:
        log("Städteliste konnte nicht geladen werden – Abbruch.")
        return 1

    months = month_list(now, cfg["monate_voraus"])
    origins = [cfg["heimat"]] + [h for h in cfg["hubs_nur_langstrecke"] if h != cfg["heimat"]]
    unknown = [o for o in origins if o not in ORIGINS]
    if unknown:
        log(f"Unbekannte Flughäfen in config.json (werden übersprungen): {', '.join(unknown)}")
        origins = [o for o in origins if o in ORIGINS]

    offers = []
    for org in origins:
        got = fetch_offers(api, cfg, org, months)
        log(f"  {org}: {len(got)} Angebote")
        offers.extend(got)

    hist_path = os.path.join(state_dir, "history.json.gz")
    history = load_json(hist_path, {})
    today = now.strftime("%Y-%m-%d")
    deals, keys = evaluate(cfg, offers, cities, history, today, now)
    prune_history(history, cfg["tage_im_gedaechtnis"], now)
    save_json(hist_path, history)

    # Mit bisherigen Deals zusammenfuehren (erstmals gesehen, zuletzt gesehen)
    prev = load_json(out_file, {}).get("deals", [])
    prev_by_id = {d["id"]: d for d in prev}
    stamp = now.isoformat(timespec="minutes")
    merged = {}
    for d in deals:
        p = prev_by_id.get(d["id"])
        d["first_seen"] = p["first_seen"] if p else stamp
        d["last_seen"] = stamp
        d["active"] = True
        merged[d["id"]] = d
    keep_after = now - timedelta(hours=cfg["deals_in_app_stunden"])
    for p in prev:
        if p["id"] in merged:
            continue
        ls = parse_dt(p.get("last_seen"))
        dep = parse_dt(p.get("depart"))
        if ls and ls >= keep_after and dep and dep > now:
            p["active"] = False
            merged[p["id"]] = p
    all_deals = sorted(merged.values(), key=lambda d: (not d.get("active"), LEVEL_RANK[d["level"]], -d["discount"]))

    # Push: nur neue oder deutlich billigere Deals
    sent_path = os.path.join(state_dir, "sent.json")
    sent = load_json(sent_path, {})
    again_after = cfg["erneut_melden_nach_stunden"] * 3600
    cheaper = cfg["erneut_melden_wenn_billiger_um"]
    # pro Strecke (Abflug, Ziel, Typ) eine Nachricht mit dem besten Termin
    groups = {}
    for d in all_deals:
        if d.get("active"):
            groups.setdefault((d["from"], d["to"], d["type"]), []).append(d)
    min_rank = LEVEL_RANK.get(cfg.get("push_ab", "gut"), 2)
    to_send = []
    for (org, dest, kind), items in groups.items():
        items = [x for x in items if LEVEL_RANK[x["level"]] <= min_rank]
        if not items:
            continue
        gid = f"{org}-{dest}-{kind}"
        best_d = min(items, key=lambda x: x["price"])
        s = sent.get(gid)
        if s and now.timestamp() - s["ts"] < again_after and best_d["price"] > s["price"] * (1 - cheaper):
            continue
        to_send.append((gid, best_d, len(items) - 1))
    to_send.sort(key=lambda t: (LEVEL_RANK[t[1]["level"]], -t[1]["discount"]))
    to_send = to_send[: cfg["max_push_pro_lauf"]]
    pushed = 0
    if topic and not dry:
        for gid, d, more in to_send:
            msg = build_push(d, cfg, app_url, quiet)
            if more:
                msg["message"] = msg["message"].replace("\nPreis ist", f"\n+ {more} weitere{'r' if more == 1 else ''} Termin{'' if more == 1 else 'e'} in der App.\nPreis ist")
            if push(server, topic, msg):
                sent[gid] = {"ts": now.timestamp(), "price": d["price"]}
                pushed += 1
    for k in [k for k, v in sent.items() if now.timestamp() - v["ts"] > 30 * 86400]:
        del sent[k]
    save_json(sent_path, sent)

    out = {
        "generated_at": stamp,
        "currency": cfg["waehrung"].upper(),
        "stats": {
            "origins": origins, "months": len(months), "routes": keys,
            "offers": len(offers), "requests": api.requests, "errors": api.errors,
            "deals": len([d for d in all_deals if d.get("active")]), "pushed": pushed,
            "learning": sum(1 for d in deals if d["normal_source"] != "verlauf"),
        },
        "thresholds": cfg["schwellen"],
        "deals": all_deals,
    }
    save_json(out_file, out, compact=True)
    log(f"Fertig: {keys} Strecken-Monate, {len(deals)} Deals, {pushed} Push, "
        f"{api.requests} Abfragen, {api.errors} Fehler")
    if api.requests and api.errors > api.requests * 0.5:
        log("Mehr als die Hälfte der Abfragen ist fehlgeschlagen – Token prüfen.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
