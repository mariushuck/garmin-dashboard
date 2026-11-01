"""Read-only export of Garmin data (01.02.2025 – today) to garmin_export/ as CSV/JSON + zip, for training planning.

Run from the repo root: `uv run python -m scripts.export` (needs GARMIN_PERSONAL_API_KEY in the environment).
Resumable: every raw API response is cached in garmin_export/.cache/ and only missing pieces are fetched.
The cache holds FIT files with GPS, so it is never zipped and is deleted after a successful export.
"""
import csv
import io
import json
import logging
import os
import shutil
import tempfile
import zipfile
from datetime import date
from math import floor
from pathlib import Path

import fitdecode
from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator

from garmin_dash.sync import RANGE, call, windows

START = date(2025, 2, 1)
OUT = Path("garmin_export")
CACHE = OUT / ".cache"
log = logging.getLogger("garmin_export")
fetched = 0


def g(d, *path):
    for p in path:
        d = d.get(p) if isinstance(d, dict) else None
    return d


def rnd(x, n=0):
    return "" if x is None else (round(x) if n == 0 else round(x, n))


def mmss(seconds):
    if seconds is None:
        return ""
    s = round(seconds)
    return f"{s // 60:02d}:{s % 60:02d}"


def strip_location(name, location):
    """Garmin auto-names activities '<town> <sport>'; drop the town so no place ends up in the export."""
    if location and name and name.startswith(location):
        return name[len(location):].strip(" -–,") or name
    return name


def km_splits(recs, max_gap=30):
    """Per-km splits from FIT records {t (s), km (cumulative), hr, cad (spm), alt}; gaps > max_gap s are pauses."""
    acc = {}
    for a, b in zip(recs, recs[1:]):
        dt = b["t"] - a["t"]
        if dt > max_gap:
            continue
        s = acc.setdefault(floor(a["km"] + 1e-9), dict(s=0, km=0, hr=0, hr_t=0, cad=0, cad_t=0, up=0))
        s["s"] += dt
        s["km"] += b["km"] - a["km"]
        if a["hr"] is not None:
            s["hr"] += a["hr"] * dt
            s["hr_t"] += dt
        if a["cad"]:
            s["cad"] += a["cad"] * dt
            s["cad_t"] += dt
        if a["alt"] is not None and b["alt"] is not None and b["alt"] > a["alt"]:
            s["up"] += b["alt"] - a["alt"]
    return [{
        "split_nr": i + 1, "distanz_km": round(s["km"], 3),
        "pace_min_km": mmss(s["s"] / s["km"]) if s["km"] > 0 else "",
        "puls_avg": round(s["hr"] / s["hr_t"]) if s["hr_t"] else "",
        "kadenz_avg": round(s["cad"] / s["cad_t"]) if s["cad_t"] else "",
        "hoehenmeter": round(s["up"]),
    } for i, s in sorted(acc.items())]


# ---------- fetching (resumable) ----------
def cached(name, fetch):
    """Return the cached response, fetching it once; written via a temp file so an abort never leaves half a file."""
    global fetched
    path = CACHE / name
    if not path.exists():
        data = fetch()
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        tmp.rename(path)
        fetched += 1
    return path.read_bytes() if name.endswith(".zip") else json.loads(path.read_text())


def fetch_all(client, today):
    for kind in ("daily", "sleep", "hrv"):
        fn, max_days = RANGE[kind]
        for lo, hi in windows(START, today, max_days):
            cached(f"{kind}_{lo}_{hi}.json", lambda: call(fn, client, lo, hi))
        log.info("%s geladen", kind)
    acts, start = [], 0
    while True:
        page = cached(f"activities_{START}_{today}_{start}.json", lambda: call(
            client.search_activities, start=start, limit=50, start_date=START, end_date=today)) or []
        acts += page
        if len(page) < 50:
            break
        start += 50
    log.info("%d Aktivitäten", len(acts))
    for a in acts:
        if is_run(a) or a["activityType"]["typeKey"] == "strength_training":
            try:
                cached(f"fit_{a['activityId']}.zip", lambda: call(client.download_activity, a["activityId"]))
            except Exception as e:  # e.g. manually entered activities have no file
                log.warning("Keine FIT-Datei für %s: %s", a["activityId"], e)
    cached("hr_zones.json", lambda: call(client.get_heart_rate_zones))
    return acts


def is_run(a):
    return "running" in a["activityType"]["typeKey"]


# ---------- building ----------
def fit_frames(activity_id, name):
    path = CACHE / f"fit_{activity_id}.zip"
    if not path.exists():
        return []
    with zipfile.ZipFile(path) as z:
        raw = z.read(next(n for n in z.namelist() if n.lower().endswith(".fit")))
    with fitdecode.FitReader(io.BytesIO(raw)) as r:
        return [f for f in r if isinstance(f, fitdecode.FitDataMessage) and f.name == name]


def activity_row(a):
    cad = next(((a.get(f"average{k}"), a.get(f"max{k}")) for k in (
        "RunningCadenceInStepsPerMinute", "BikingCadenceInRevPerMinute", "SwimCadenceInStrokesPerMinute")
        if a.get(f"average{k}") is not None), (None, None))
    dist, speed = a.get("distance"), a.get("averageSpeed")
    return {
        "datum": a["startTimeLocal"][:10], "startzeit": a["startTimeLocal"][11:19],
        "typ": a["activityType"]["typeKey"], "name": strip_location(a.get("activityName"), a.get("locationName")),
        "dauer_s": rnd(a.get("duration")), "distanz_km": rnd(dist / 1000 if dist is not None else None, 3),
        "pace_min_km": mmss(1000 / speed) if dist and speed else "",
        "puls_avg": rnd(a.get("averageHR")), "puls_max": rnd(a.get("maxHR")),
        "kadenz_avg": rnd(cad[0]), "kadenz_max": rnd(cad[1]),
        "schrittlaenge_avg_m": rnd(a["avgStrideLength"] / 100, 2) if a.get("avgStrideLength") else "",
        "hoehenmeter_auf": rnd(a.get("elevationGain")),
        "aerobic_te": rnd(a.get("aerobicTrainingEffect"), 1), "anaerobic_te": rnd(a.get("anaerobicTrainingEffect"), 1),
        "training_load": rnd(a.get("activityTrainingLoad")),
        **{f"zeit_in_zone_{i}_s": rnd(a.get(f"hrTimeInZone_{i}")) for i in range(1, 6)},
        "bodenkontaktzeit_ms": rnd(a.get("avgGroundContactTime")),
        "vertikale_oszillation_cm": rnd(a.get("avgVerticalOscillation"), 1),
    }


def split_rows(a):
    recs = []
    for f in fit_frames(a["activityId"], "record"):
        v = lambda k: f.get_value(k, fallback=None)  # noqa: E731
        if v("distance") is None or v("timestamp") is None:
            continue
        cad = v("cadence")
        recs.append({"t": v("timestamp").timestamp(), "km": v("distance") / 1000, "hr": v("heart_rate"),
                     "cad": 2 * (cad + (v("fractional_cadence") or 0)) if cad is not None else None,  # FIT stores strides/min
                     "alt": v("enhanced_altitude") or v("altitude")})
    return [{"activity_id": a["activityId"], "datum": a["startTimeLocal"][:10], **s} for s in km_splits(recs)]


def set_rows(a):
    # FIT sets are the raw watch recording: exercise fields are only auto-detection guesses, so `uebung` stays empty
    active = [f for f in fit_frames(a["activityId"], "set") if f.get_value("set_type", fallback=None) == "active"]
    return [{"activity_id": a["activityId"], "datum": a["startTimeLocal"][:10], "uebung": "", "satz_nr": i,
             "wiederholungen": rnd(f.get_value("repetitions", fallback=None)),
             "gewicht_kg": rnd(f.get_value("weight", fallback=None), 1)} for i, f in enumerate(active, 1)]


def daily_rows(today):
    merged = {k: {} for k in ("daily", "sleep", "hrv")}
    for kind, days in merged.items():
        for p in sorted(CACHE.glob(f"{kind}_*.json")):
            days.update(json.loads(p.read_text()))
    rows = []
    for day in sorted(set().union(*merged.values())):
        if not START.isoformat() <= day <= today.isoformat():
            continue
        d, s, h = (merged[k].get(day) or {} for k in ("daily", "sleep", "hrv"))
        stress = g(d, "stress", "avgLevel")
        row = {
            "datum": day, "ruhepuls": rnd(g(d, "heartRate", "restingValue")),
            "hrv_nacht_avg_ms": rnd(h.get("lastNightAvg")), "hrv_status": h.get("status") or "",
            "schlaf_dauer_h": rnd(s["sleepTimeSeconds"] / 3600, 2) if s.get("sleepTimeSeconds") else "",
            "schlaf_score": rnd(g(s, "sleepScores", "overall", "value")),
            "tiefschlaf_min": rnd(s["deepSleepSeconds"] / 60) if s.get("deepSleepSeconds") is not None else "",
            "rem_min": rnd(s["remSleepSeconds"] / 60) if s.get("remSleepSeconds") is not None else "",
            "body_battery_max": rnd(g(d, "bodyBattery", "maxValue")), "body_battery_min": rnd(g(d, "bodyBattery", "minValue")),
            "stress_avg": stress if stress is not None and stress >= 0 else "",  # Garmin uses negatives for "no data"
            "schritte": rnd(g(d, "movement", "steps", "value")),
        }
        if any(v != "" for k, v in row.items() if k != "datum"):
            rows.append(row)
    return rows


def profile(today):
    zones = json.loads((CACHE / "hr_zones.json").read_text()) or []
    z = next((x for x in zones if x.get("sport") == "DEFAULT"), zones[0] if zones else {})
    floors = [z.get(f"zone{i}Floor") for i in range(1, 6)] + [z.get("maxHeartRateUsed")]
    return {
        "stand": today.isoformat(),
        "max_puls": {"eingestellt_bpm": z.get("maxHeartRateUsed"), "erkannt_bpm": None,
                     "hinweis": "eingestellt = Wert aus den Garmin-Zoneneinstellungen; einen automatisch erkannten Maximalpuls liefert die Personal API nicht"},
        "puls_zonen": {"methode": z.get("trainingMethod"), "sport": z.get("sport"), **{
            f"zone_{i}": {"von_bpm": floors[i - 1], "bis_bpm": floors[i] - 1 if i < 5 else floors[5]} for i in range(1, 6)
            if floors[i - 1] is not None and floors[i] is not None}},
        "laktatschwelle": {"puls_bpm": z.get("lactateThresholdHeartRateUsed"), "pace_min_km": None,
                           "hinweis": "Puls aus den Zoneneinstellungen (bei Methode HR_MAX ggf. nur ein Standardwert); eine Laktatschwellen-Pace liefert die Personal API nicht"},
        "vo2max_laufen": {"aktuell": None, "verlauf": [],
                          "hinweis": "VO2max ist in der Garmin Personal API nicht enthalten (weder in den Aktivitäten noch in den FIT-Dateien)"},
    }


def write_csv(name, rows, fields):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    empty = [c for c in fields if rows and all(r.get(c, "") in ("", None) for r in rows)]
    return len(rows), empty


ACT_FIELDS = ["datum", "startzeit", "typ", "name", "dauer_s", "distanz_km", "pace_min_km", "puls_avg", "puls_max",
              "kadenz_avg", "kadenz_max", "schrittlaenge_avg_m", "hoehenmeter_auf", "aerobic_te", "anaerobic_te",
              "training_load", *[f"zeit_in_zone_{i}_s" for i in range(1, 6)], "bodenkontaktzeit_ms", "vertikale_oszillation_cm"]
SPLIT_FIELDS = ["activity_id", "datum", "split_nr", "distanz_km", "pace_min_km", "puls_avg", "kadenz_avg", "hoehenmeter"]
DAILY_FIELDS = ["datum", "ruhepuls", "hrv_nacht_avg_ms", "hrv_status", "schlaf_dauer_h", "schlaf_score", "tiefschlaf_min",
                "rem_min", "body_battery_max", "body_battery_min", "stress_avg", "schritte"]
SET_FIELDS = ["activity_id", "datum", "uebung", "satz_nr", "wiederholungen", "gewicht_kg"]


def readme(today, stats, acts, daily, no_fit):
    lines = [
        "# Garmin-Export", "",
        f"- Zeitraum angefragt: {START} bis {today}",
        f"- Erste vorhandene Daten: Aktivitäten ab {min((a['startTimeLocal'][:10] for a in acts), default='–')}, "
        f"Tageswerte ab {daily[0]['datum'] if daily else '–'} (davor liefert Garmin keine Daten)",
        "- Quelle: Garmin Connect Personal API (nur lesend), Gerät Garmin Venu 4", "",
        "## Dateien", "", "| Datei | Zeilen (ohne Kopfzeile) | Komplett leere Spalten |", "|---|---|---|",
        *[f"| {n} | {c} | {', '.join(e) or '–'} |" for n, (c, e) in stats.items()],
        "| profile.json | – | erkannt_bpm, laktatschwelle.pace_min_km, vo2max_laufen (von der API nicht geliefert) |", "",
        "## Format und Einheiten", "",
        "CSV, UTF-8, Komma als Trenner, Kopfzeile, Datum `YYYY-MM-DD`, Uhrzeit lokal `HH:MM:SS`, Dezimalpunkt. Leere Felder = vom Gerät/der API nicht geliefert.", "",
        "| Feld | Einheit |", "|---|---|",
        "| dauer_s, zeit_in_zone_*_s | Sekunden |", "| distanz_km | Kilometer |",
        "| pace_min_km | mm:ss pro km (Gesamtdauer/Distanz; bei Sportarten ohne Strecke wenig aussagekräftig) |",
        "| puls_* | Schläge/min |",
        "| kadenz_* | Laufen/Gehen: Schritte/min; Rad: Umdrehungen/min; Schwimmen: Züge/min |",
        "| schrittlaenge_avg_m | Meter |", "| hoehenmeter_auf, hoehenmeter | Meter Anstieg |",
        "| aerobic_te, anaerobic_te | Garmin Training Effect 0–5 |", "| training_load | Garmin Training Load (EPOC) |",
        "| bodenkontaktzeit_ms | Millisekunden |", "| vertikale_oszillation_cm | Zentimeter |",
        "| hrv_nacht_avg_ms | Millisekunden (RMSSD, Nachtdurchschnitt) |", "| schlaf_dauer_h | Stunden |",
        "| tiefschlaf_min, rem_min | Minuten |", "| body_battery_*, stress_avg | Garmin-Skala 0–100 |",
        "| gewicht_kg | Kilogramm |", "",
        "## Hinweise", "",
        "- Keine GPS-Koordinaten, Strecken oder Start-/Zielorte im Export. Garmin setzt bei automatisch benannten Aktivitäten den Ort vor den Namen "
        "(z. B. „<Ort> Laufen“); dieses Präfix wurde entfernt.",
        "- run_splits.csv: aus den Sekunden-Aufzeichnungen der FIT-Dateien berechnet, je voller Kilometer ein Split, der letzte Teil-Split ist kürzer. "
        "Pausen (Lücken > 30 s) zählen nicht zur Zeit. Höhenmeter = Summe der Anstiege im Split (barometrisch, auf dem Laufband nur Rauschen). "
        "Wurde die Distanz eines Laufband-Laufs am Ende korrigiert (Kalibrierung), weicht die Summe der Splits von distanz_km in activities.csv ab, "
        "weil die Splits auf der Messung der Uhr beruhen.",
        "- Nicht in der Personal API enthalten: VO2max, automatisch erkannter Maximalpuls, Laktatschwellen-Pace, Training Readiness/Status.",
    ]
    if no_fit:
        lines.append(f"- Für {len(no_fit)} Läufe/Krafttrainings gab es keine FIT-Datei, dafür fehlen Splits bzw. Sätze: {', '.join(map(str, no_fit))}")
    strength = [a for a in acts if a.get("summarizedExerciseSets")]
    if strength:
        lines += ["", "## Krafttraining", "",
                  "strength_sets.csv enthält die Sätze so, wie die Uhr sie aufgezeichnet hat (Wiederholungen, Gewicht). Die Uhr speichert pro Satz nur "
                  "automatisch geratene Übungs-Kandidaten, daher ist `uebung` leer. Die in Garmin Connect korrigierte Zuordnung gibt die API nur als "
                  "Summe pro Übung; sie kann von den Uhr-Sätzen abweichen:", "",
                  "| Datum | Übung | Sätze | Wiederholungen gesamt | Max. Gewicht kg |", "|---|---|---|---|---|"]
        for a in strength:
            for s in a["summarizedExerciseSets"]:
                lines.append(f"| {a['startTimeLocal'][:10]} | {s.get('subCategory') or s.get('category')} | {s.get('sets')} | {s.get('reps')} | "
                             f"{rnd((s.get('maxWeight') or 0) / 1000, 1)} |")
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("garmin_personal_api").setLevel(logging.WARNING)
    today = date.today()
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:  # keep the bearer token out of ~/.config and out of the export
        with PersonalApiAuthenticator(bearer_token_cache_file=Path(tmp) / "token.json") as auth:
            token = auth.obtain_token(os.environ["GARMIN_PERSONAL_API_KEY"])
        with GarminPersonalApiClient(token.access_token) as client:
            acts = fetch_all(client, today)
    log.info("Requests neu: %d (Rest aus Cache)", fetched)

    acts = sorted({a["activityId"]: a for a in acts}.values(), key=lambda a: a["startTimeLocal"])
    runs = [a for a in acts if is_run(a)]
    lifts = [a for a in acts if a["activityType"]["typeKey"] == "strength_training"]
    no_fit = [a["activityId"] for a in runs + lifts if not (CACHE / f"fit_{a['activityId']}.zip").exists()]
    daily = daily_rows(today)
    stats = {
        "activities.csv": write_csv("activities.csv", [activity_row(a) for a in acts], ACT_FIELDS),
        "run_splits.csv": write_csv("run_splits.csv", [r for a in runs for r in split_rows(a)], SPLIT_FIELDS),
        "daily_health.csv": write_csv("daily_health.csv", daily, DAILY_FIELDS),
    }
    sets = [r for a in lifts for r in set_rows(a)]
    if sets:  # only if the API delivers strength sets at all
        stats["strength_sets.csv"] = write_csv("strength_sets.csv", sets, SET_FIELDS)
    (OUT / "profile.json").write_text(json.dumps(profile(today), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    readme(today, stats, acts, daily, no_fit)

    zip_path = Path(f"garmin_export_{today}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(OUT.iterdir()):
            if p.is_file():
                z.write(p, f"garmin_export/{p.name}")
    shutil.rmtree(CACHE)  # raw cache contains FIT files with GPS; only removed once the zip exists
    log.info("Fertig: %s (%s)", zip_path.resolve(), ", ".join(f"{n}: {c}" for n, (c, _) in stats.items()))


if __name__ == "__main__":
    main()
