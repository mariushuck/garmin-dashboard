# Garmin Dashboard

Gesundheits- und Trainingsdaten aus der Garmin Connect Personal API (Venu 4, Daten ab 26.02.2026). Details zu Betrieb und Pi-Deployment: README.md.

## Befehle
```bash
uv sync
uv run pytest
set -a; . ./.env; set +a                    # API-Key für alles, was die API aufruft
# einmaliger Sync (python -m garmin_dash.sync läuft dagegen endlos als Dienst):
uv run python -c "import os; from garmin_dash import store, sync; sync.sync_once(store.connect(), os.environ['GARMIN_PERSONAL_API_KEY'])"
uv run streamlit run app.py                 # Dashboard :8501
uv run python -m scripts.export             # CSV/JSON-Export → garmin_export_<datum>.zip
uv run python -m wrapped.build [jahr]       # Garmin Wrapped → wrapped/garmin_wrapped.html (Standard: Jahr des neuesten Tages)
```

## Aufbau
- `garmin_dash/sync.py`: API → SQLite (`data/garmin.db`), Roh-JSON pro `(kind, date)`; Backfill einmalig, dann täglich 08:00; holt jedes Mal die letzten 14 Tage neu (Uhr synchronisiert manchmal verspätet)
- `garmin_dash/store.py`: Tabellen `daily`, `activities`, `meta`; `load_daily(con, kind)`, `load_activities(con)`
- `app.py`: Streamlit-Dashboard
- `scripts/export.py`: eigener, cache-basierter Abruf für den Export
- `wrapped/`: `build.py` berechnet Werte und ersetzt `/*DATA*/null` in `template.html` (Vanilla JS, keine Abhängigkeiten)

## Regeln und Fallstricke
- Gesundheitsdaten nie committen oder veröffentlichen (auch nicht als Artifact): `data/`, `.env`, `garmin_export*`, `wrapped/garmin_wrapped.html` sind gitignored, Dateien einzeln stagen statt `git add .`.
- `app.py` ist nicht importierbar (startet Streamlit beim Import). Gemeinsame Helfer (`g()`, `SPORTS`, `sport_name()`) liegen deshalb in `garmin_dash/__init__.py`.
- Rohdaten bleiben JSON; neue Felder über die Pfade der API-Antwort lesen (z. B. `movement.steps.value`). Beispielantworten: `data/samples/` (erzeugt von `scripts/probe.py`).
- Garmin nutzt negative Stresswerte für „keine Daten“. `sleepStartTimestampLocal` ist Epoch-ms der lokalen Uhrzeit (als UTC lesen).
- Nicht in der Personal API: VO2max, Training Readiness, Training Status, Race Predictor.
- UI-Texte, Doku und Commit-Messages auf Deutsch.
- Screenshots: Headless Chrome hat ~500 px Mindestbreite → Seite für Handy-Breite in ein 390-px-iframe einbetten; mit `--force-prefers-reduced-motion`, sonst bleiben CSS-Animationen mittendrin stehen.
