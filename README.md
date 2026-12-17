# Flugalarm ✈️

Sucht alle 30 Minuten nach sehr tiefen Flugpreisen und möglichen Fehlertarifen:

- **ab Zürich:** alle Ziele (Europa und Langstrecke)
- **ab Frankfurt, München, Paris, Amsterdam, London, Wien, Mailand:** nur Langstrecke (ab 3'500 km)
- **Favoriten** (USA, Oman, Argentinien, Sri Lanka, Singapur, Hongkong, Südafrika) werden schon ab 30 % Rabatt gemeldet

Gute Funde kommen als Push-Nachricht aufs Handy (App **ntfy**) und erscheinen in deiner eigenen **Flugalarm-App**.

Alles ist gratis: GitHub führt das Programm aus, Travelpayouts liefert die Preise, ntfy schickt die Nachrichten.

---

## Einrichten (einmalig, ca. 20 Minuten)

### 1. Travelpayouts-Token holen
1. Auf **travelpayouts.com** registrieren.
2. Das Programm **Aviasales** hinzufügen («Join»).
3. Im Menü **Profil → API token** öffnen und den **API-Token** kopieren. Nicht auf «neu erstellen» klicken, sonst wird der alte Token ungültig.

### 2. Projekt auf GitHub anlegen
1. Auf **github.com** anmelden und oben rechts **+ → New repository** wählen.
2. Name: `flugalarm` · Sichtbarkeit **Public** (nur so ist die Rechenzeit unbegrenzt gratis) · **Create repository**.
3. Auf der leeren Projektseite **uploading an existing file** anklicken und **alle Dateien und Ordner aus dem ZIP** hineinziehen, also `alert.py`, `config.json`, `README.md` und die Ordner `docs`, `tests` und `.github`. Dann **Commit changes**.
   - Auf dem Mac ist der Ordner `.github` versteckt. Im Finder mit **Cmd + Shift + .** einblenden.
   - Klappt der Upload des Ordners `.github` nicht: **Add file → Create new file**, als Namen `.github/workflows/flugalarm.yml` eingeben und den Inhalt der gleichnamigen Datei aus dem ZIP hineinkopieren.

### 3. Geheime Werte eintragen
Im Projekt: **Settings → Secrets and variables → Actions → New repository secret**

| Name | Wert |
|---|---|
| `TP_TOKEN` | dein Travelpayouts-Token |
| `NTFY_TOPIC` | dein geheimer Kanalname, z. B. `flugalarm-z6srq9slfaq8da` |

Wer den Kanalnamen kennt, kann deine Nachrichten mitlesen. Deshalb sollte er lang und zufällig sein und nirgends öffentlich stehen.

### 4. App einschalten
**Settings → Pages →** bei «Source» **GitHub Actions** wählen.

### 5. ntfy aufs Handy
1. App **ntfy** installieren (App Store oder Google Play).
2. **+** tippen, deinen Kanalnamen eingeben, Server `ntfy.sh` lassen, **Abonnieren**.
3. Mitteilungen für ntfy erlauben.

### 6. Testen
1. Im Projekt oben auf **Actions** → links **Flugalarm** → rechts **Run workflow**.
2. Häkchen bei **«Nur eine Test-Nachricht ans Handy schicken»** → **Run workflow**. Nach etwa einer Minute kommt «Flugalarm ist verbunden».
3. Nochmals **Run workflow**, diesmal **ohne** Häkchen. Das ist der erste echte Suchlauf und dauert 1–3 Minuten. Im Protokoll siehst du z. B. `ZRH: 3120 Angebote`.

Ab jetzt läuft alles automatisch alle 30 Minuten.

### 7. App auf den Home-Bildschirm
Öffne `https://DEIN-GITHUB-NAME.github.io/flugalarm/`.
- **iPhone (Safari):** Teilen → **Zum Home-Bildschirm**
- **Android (Chrome):** Menü → **App installieren**

In der App oben rechts bei den Einstellungen deinen ntfy-Kanal eintragen. Dann kannst du ihn von dort aus direkt abonnieren.

---

## Wie es bewertet

| Stufe | Wann | Push |
|---|---|---|
| 🚨 Möglicher Fehlertarif | ≥ 70 % unter normal, oder extrem tief für die Distanz | immer laut, auch nachts |
| 🔥 Sehr tiefer Preis | ≥ 60 % unter normal | tagsüber laut, nachts leise |
| ✈️ Guter Deal | ≥ 40 % unter normal (Favoriten ≥ 30 %) | tagsüber normal, nachts lautlos |

- **Normalpreis:** Mittelwert der Tagestiefstpreise der letzten 45 Tage für dieselbe Strecke und denselben Reisemonat. In den ersten 5 Tagen schätzt das System den Normalpreis aus den anderen Monaten derselben Strecke. Es lernt also noch.
- **Umsteigen:** höchstens 2-mal, ausser der Preis ist mindestens 60 % unter normal.
- **Keine Wiederholungen:** Pro Strecke gibt es eine Nachricht. Erneut gemeldet wird erst nach 72 Stunden oder wenn der Preis nochmals mindestens 10 % fällt.
- **Nachtruhe:** 23–7 Uhr.

Alles lässt sich in **`config.json`** ändern: Datei auf GitHub öffnen → Stift-Symbol → ändern → **Commit changes**.

## Wichtig zu wissen

- Die Preise stammen aus dem **Zwischenspeicher** von Aviasales, also aus Suchen anderer Nutzer der letzten Stunden bis Tage. Darum vor dem Buchen immer kurz mit dem Knopf **Google Flights** prüfen.
- Fehlertarife sind selten und oft nach Minuten bis Stunden weg. Wenn einer kommt: **sofort buchen**, möglichst direkt bei der Airline, und Hotels erst später buchen.
- **GitHub pausiert automatische Läufe**, wenn 60 Tage lang nichts am Projekt geändert wurde. Du bekommst dann eine E-Mail. Unter **Actions → Flugalarm** wieder einschalten oder einfach eine kleine Änderung an `config.json` speichern.
- Geplante Läufe können bei GitHub ein paar Minuten zu spät starten.

## Für Neugierige
- `alert.py` – das Suchprogramm (nur Python-Standardbibliothek)
- `config.json` – deine Einstellungen
- `docs/` – die App
- `.github/workflows/flugalarm.yml` – Zeitplan und Ablauf auf GitHub
- `tests/test_offline.py` – Test mit simulierten Preisen: `python3 tests/test_offline.py`
