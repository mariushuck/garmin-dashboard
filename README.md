# Garmin Dashboard

Gesundheits- und Trainingsdashboard auf Basis der offiziellen **Garmin Connect Personal API**.
Ein Sync-Dienst holt einmal täglich um 08:00 neue Daten in eine SQLite-Datenbank (`data/garmin.db`).
Zusätzlich gibt es im Dashboard den Button „Jetzt synchronisieren“.
Beim ersten Start lädt er die komplette Historie. Ein Streamlit-Dashboard zeigt die Daten auf Port 8501.

```
.env (API-Key) → garmin-sync (täglich 08:00) → data/garmin.db → garmin-web (Streamlit :8501)
```

Tabs: Heute · Schlaf · Herz & HRV · Stress & Energie · Alltag · Training (mit Karte und Kurven pro Aktivität) · Körper

## API-Key
1. Unter https://connect.garmin.com/app/settings/personalApiToken einen Key erzeugen. Am besten mit 1 Jahr Laufzeit, denn der Key wird nur einmal angezeigt.
2. `.env` im Projektordner anlegen: `GARMIN_PERSONAL_API_KEY=...`, dann `chmod 600 .env`.

Der Key läuft spätestens nach einem Jahr ab. Garmin schickt etwa eine Woche vorher eine Mail.
Dann einen neuen Key in die `.env` eintragen und `sudo systemctl restart garmin-sync garmin-web` ausführen.
Sync-Fehler erscheinen als roter Hinweis in der Sidebar.

## Installation auf dem Raspberry Pi (Ubuntu Server)
```bash
sudo timedatectl set-timezone Europe/Berlin
curl -LsSf https://astral.sh/uv/install.sh | sh
# Code auf den Pi bringen, z. B. vom Mac aus:
#   rsync -av --exclude .venv --exclude data --exclude .env ./ <benutzer>@<pi-ip>:~/garmin-dashboard/
cd ~/garmin-dashboard
~/.local/bin/uv sync --no-dev
nano .env && chmod 600 .env
sed -i "s/<benutzer>/$USER/g" deploy/garmin-*.service   # Platzhalter durch den eigenen Benutzer ersetzen
sudo cp deploy/garmin-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now garmin-sync garmin-web
sudo ufw status | grep -q active && sudo ufw allow 8501/tcp   # nur falls ufw aktiv ist
```
Die Units erwarten das Projekt unter `~/garmin-dashboard`; bei anderem Pfad `WorkingDirectory=`, `EnvironmentFile=` und `ExecStart=` anpassen.

Aufruf:
- im LAN: `http://<pi-ip>:8501` oder `http://<hostname>:8501`
- unterwegs: `http://<tailscale-name-oder-ip>:8501`

Das Dashboard hat **keinen Login**. Jeder im LAN bzw. im Tailnet kann die Gesundheitsdaten sehen.

## Betrieb
```bash
journalctl -u garmin-sync -f          # Sync-Log
systemctl status garmin-sync garmin-web
# Update nach Code-Änderungen:
~/.local/bin/uv sync --no-dev && sudo systemctl restart garmin-sync garmin-web
```

## Entwicklung
```bash
uv sync
uv run pytest
set -a; . ./.env; set +a
uv run python -m garmin_dash.sync          # Sync-Schleife
uv run streamlit run app.py                 # Dashboard
uv run python scripts/probe.py              # alle Endpunkte einmal abrufen → data/samples/
uv run python -m scripts.export             # Export ab 01.02.2025 → garmin_export_<datum>.zip
```

## Garmin Wrapped
Jahresrückblick im Stil von Spotify Wrapped: Story-Slides im Hochformat, weiter per Tippen oder Pfeiltaste.
```bash
uv run python -m wrapped.build              # liest data/garmin.db → wrapped/garmin_wrapped.html
uv run python -m wrapped.build 2026         # für ein bestimmtes Jahr (z. B. im Januar das Vorjahr)
open wrapped/garmin_wrapped.html
```
Die HTML-Datei enthält alle Werte eingebettet und läuft offline (z. B. per AirDrop aufs Handy).
Sie enthält Gesundheitsdaten und ist deshalb in `.gitignore`. Vorher synchronisieren, damit die Daten aktuell sind.
Fehlen Daten (z. B. kein Fitness-Alter), entfällt die jeweilige Slide.

## Was die Personal API (nicht) liefert
- Enthalten: Tageszusammenfassungen (Schritte, Stress, Ruhepuls, Intensitätsminuten, Kalorien, Etagen, SpO2, Atmung),
  Schlaf mit Phasen und Score, HRV mit Baseline, Body Battery, Gewicht und Körperzusammensetzung, Fitness-Alter,
  Herzfrequenzzonen, alle Aktivitäten und die originale FIT-Datei pro Aktivität.
- Nicht enthalten: Training Readiness, Training Status, VO2max, Race Predictor.
- Tagesverläufe (Puls, HRV-Einzelmessungen) werden pro Tag abgerufen und für die letzten 30 Tage gespeichert.
- Das Fitness-Alter liefert die API nur als aktuellen Wert, der Verlauf baut sich ab dem ersten Sync täglich auf.
- Die Rohdaten werden als JSON gespeichert. Neue Felder lassen sich also später ohne erneuten Download auswerten.

## Lizenz
MIT, siehe [LICENSE](LICENSE).
