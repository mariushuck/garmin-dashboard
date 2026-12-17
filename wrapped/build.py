"""Garmin Wrapped: compute year-in-review stats from data/garmin.db and bake them into one offline HTML file.

Run from the repo root: `uv run python -m wrapped.build` → wrapped/garmin_wrapped.html (gitignored: health data).
"""
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from garmin_dash import store

HERE = Path(__file__).parent
OUT = HERE / "garmin_wrapped.html"
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
# same labels as app.py (not importable: it starts Streamlit on import)
SPORTS = {"running": "Laufen", "trail_running": "Trailrun", "treadmill_running": "Laufband", "cycling": "Radfahren",
          "indoor_cycling": "Indoor-Rad", "road_biking": "Rennrad", "mountain_biking": "MTB", "walking": "Gehen",
          "hiking": "Wandern", "lap_swimming": "Schwimmen", "open_water_swimming": "Freiwasser", "strength_training": "Kraft",
          "indoor_rowing": "Rudergerät", "paddelball": "Padel", "badminton": "Badminton", "yoga": "Yoga", "hiit": "HIIT"}


def g(d, *path):
    for p in path:
        d = d.get(p) if isinstance(d, dict) else None
    return d


def de_date(day) -> str:
    d = pd.Timestamp(day)
    return f"{d.day}. {MONTHS[d.month - 1]}"


def clock(minutes) -> str:
    m = round(minutes) % 1440
    return f"{m // 60}:{m % 60:02d}"


def frame(rows, **cols) -> pd.DataFrame:
    """One row per day; each column is a path into the raw Garmin JSON."""
    df = pd.DataFrame([{"date": d, **{c: g(x, *p) for c, p in cols.items()}} for d, x in rows],
                      columns=["date", *cols])
    df["date"] = pd.to_datetime(df["date"])
    return df.astype({c: "float" for c in cols if c != "status"})


def compute_stats(con) -> dict:
    daily = frame(store.load_daily(con, "daily"),
                  steps=("movement", "steps", "value"), meters=("movement", "steps", "distanceInMeters"),
                  climb=("movement", "floorsAscended", "distanceInMeters"), floors=("movement", "floorsAscended", "value"),
                  kcal=("calories", "burnedActive"), rhr=("heartRate", "restingValue"),
                  stress=("stress", "avgLevel"), rest_ms=("stress", "restDurationInMillis"),
                  bb_max=("bodyBattery", "maxValue"), mod=("intensityMinutes", "moderate"),
                  vig=("intensityMinutes", "vigorous"), im_goal=("intensityMinutes", "goal"))
    sleep = frame([r for r in store.load_daily(con, "sleep") if g(r[1], "sleepTimeSeconds")],
                  secs=("sleepTimeSeconds",), deep=("deepSleepSeconds",), score=("sleepScores", "overall", "value"),
                  start=("sleepStartTimestampLocal",), end=("sleepEndTimestampLocal",))
    hrv = frame(store.load_daily(con, "hrv"), night=("lastNightAvg",), status=("status",))
    fitness = [x for _, x in store.load_daily(con, "fitness_age") if x]
    acts = pd.DataFrame([{
        "date": pd.Timestamp(a["startTimeLocal"]), "type": g(a, "activityType", "typeKey") or "other",
        "km": (a.get("distance") or 0) / 1000, "min": (a.get("duration") or 0) / 60,
        "max_hr": a.get("maxHR"), "fastest_km": a.get("fastestSplit_1000"),
    } for a in store.load_activities(con)], columns=["date", "type", "km", "min", "max_hr", "fastest_km"])
    if daily.empty:
        raise SystemExit("Keine Tageswerte in der Datenbank – erst synchronisieren.")

    # one Wrapped per calendar year: the year of the newest day; older years would mix into totals and month bars
    last = daily["date"].max()
    daily, sleep, hrv = (df[df["date"].dt.year == last.year] for df in (daily, sleep, hrv))
    first = daily["date"].min()
    acts = acts[(acts["date"] >= first) & (acts["date"] < last + pd.Timedelta(days=1))]
    s = {"first": de_date(first), "last": de_date(last), "year": int(last.year), "days": (last - first).days + 1}

    best = daily.loc[daily["steps"].idxmax()] if daily["steps"].notna().any() else None
    if best is not None:
        km = daily["meters"].sum() / 1000
        s["steps"] = {"total": int(daily["steps"].sum()), "km": round(km), "marathons": round(km / 42.195, 1),
                      "avg": round(daily["steps"].mean()), "best": int(best["steps"]), "best_day": de_date(best["date"])}
    if daily["climb"].notna().any():
        s["floors"] = {"total": int(daily["floors"].sum()), "meters": round(daily["climb"].sum()),
                       "eiffel": round(daily["climb"].sum() / 330, 1)}  # Eiffel Tower: 330 m

    if not acts.empty:
        acts["sport"] = acts["type"].map(lambda k: SPORTS.get(k, k.replace("_", " ").title()))
        top = acts.groupby("sport").agg(h=("min", "sum"), n=("min", "size")).sort_values("h", ascending=False)
        s["sports"] = {"count": len(acts), "hours": round(acts["min"].sum() / 60),
                       "top_type": acts.groupby("type")["min"].sum().idxmax(), "top": [
            {"name": n, "hours": round(r.h / 60, 1), "count": int(r.n)} for n, r in top.head(5).iterrows()]}
        hr = acts.dropna(subset=["max_hr"])
        if not hr.empty:
            r = hr.loc[hr["max_hr"].idxmax()]
            s["max_hr"] = {"bpm": int(r["max_hr"]), "sport": r["sport"], "day": de_date(r["date"])}
        runs = acts[acts["type"].str.contains("running") & (acts["km"] > 0)]
        if not runs.empty:
            longest = runs.loc[runs["km"].idxmax()]
            fast = runs["fastest_km"].dropna()
            s["running"] = {"count": len(runs), "km": round(runs["km"].sum(), 1),
                            "longest": round(longest["km"], 1), "longest_day": de_date(longest["date"]),
                            "fastest_km": f"{int(fast.min() // 60)}:{round(fast.min() % 60):02d}" if not fast.empty else None}

    if daily["mod"].notna().any():
        daily["im"] = daily["mod"].fillna(0) + 2 * daily["vig"].fillna(0)  # Garmin counts vigorous minutes double
        weeks = daily.groupby(daily["date"].dt.to_period("W")).agg(im=("im", "sum"), goal=("im_goal", "max"), n=("im", "size"))
        weeks = weeks[weeks["n"] == 7]  # a started first/current week can't reach a weekly goal fairly
        s["intensity"] = {"minutes": int(daily["im"].sum()), "weeks": len(weeks),
                          "weeks_hit": int((weeks["im"] >= weeks["goal"].fillna(150)).sum()),
                          "kcal": int(daily["kcal"].sum()), "pizzas": round(daily["kcal"].sum() / 800)}

    if not sleep.empty:
        # local timestamps are epoch ms of the local wall clock; minutes after 18:00 so bedtimes around midnight average well
        bed = pd.to_datetime(sleep["start"], unit="ms")
        wake = pd.to_datetime(sleep["end"], unit="ms")
        bed_min = ((bed.dt.hour * 60 + bed.dt.minute) - 18 * 60) % 1440 + 18 * 60
        wake_min = wake.dt.hour * 60 + wake.dt.minute
        best_n = sleep.loc[sleep["score"].idxmax()] if sleep["score"].notna().any() else None
        hours = sleep["secs"].sum() / 3600
        s["sleep"] = {"hours": round(hours), "days": round(hours / 24, 1), "nights": len(sleep),
                      "avg_h": round(sleep["secs"].mean() / 3600, 1), "deep_pct": round(100 * sleep["deep"].sum() / sleep["secs"].sum()),
                      "score": round(sleep["score"].mean()) if best_n is not None else None,
                      "best": int(best_n["score"]) if best_n is not None else None,
                      "best_day": de_date(best_n["date"]) if best_n is not None else None,
                      "bed": clock(bed_min.mean()), "wake": clock(wake_min.mean()),
                      "owl": bool(bed_min.mean() >= 23.75 * 60)}

    rhr = daily.dropna(subset=["rhr"])
    if not rhr.empty:
        low = rhr.loc[rhr["rhr"].idxmin()]
        s["heart"] = {"start": round(rhr.head(30)["rhr"].mean()), "end": round(rhr.tail(30)["rhr"].mean()),
                      "low": int(low["rhr"]), "low_day": de_date(low["date"])}
    hn = hrv.dropna(subset=["night"])
    if not hn.empty:
        s["hrv"] = {"avg": round(hn["night"].mean()), "best": int(hn["night"].max()),
                    "balanced_pct": round(100 * (hn["status"] == "BALANCED").mean())}

    st = daily[daily["stress"] >= 0]  # Garmin uses negatives for "no data"
    if not st.empty:
        wd = st.groupby(st["date"].dt.day_of_week)["stress"].mean()
        bb = daily["bb_max"].dropna()
        s["stress"] = {"avg": round(st["stress"].mean()), "calm_day": WEEKDAYS[wd.idxmin()], "calm": round(wd.min()),
                       "tense_day": WEEKDAYS[wd.idxmax()], "tense": round(wd.max()),
                       "rest_h": round(daily["rest_ms"].sum() / 3.6e6),
                       "bb_max": round(bb.mean()) if not bb.empty else None, "bb_full": int((bb >= 100).sum())}

    month = daily.groupby(daily["date"].dt.month)["steps"].sum()
    if month.any():
        train = acts.groupby(acts["date"].dt.month)["min"].sum() if not acts.empty else pd.Series(dtype=float)
        m = int(month.idxmax())
        s["month"] = {"name": MONTHS[m - 1], "steps": int(month.max()),
                      "train_name": MONTHS[int(train.idxmax()) - 1] if not train.empty else None,
                      "train_h": round(train.max() / 60, 1) if not train.empty else None,
                      "bars": [{"m": MONTHS[k - 1][:3], "v": int(v)} for k, v in month.items()]}

    fa = fitness[-1] if fitness else {}
    if fa.get("fitnessAge") is not None and fa.get("chronologicalAge") is not None:
        s["fitness_age"] = {"fit": round(fa["fitnessAge"], 1), "real": int(fa["chronologicalAge"])}

    s["persona"] = persona(s)
    return s


def persona(s) -> dict:
    """Spotify-'Aura'-style label from three traits: main sport, sleep rhythm, stress level."""
    top = g(s, "sports", "top_type") or "other"
    kind = ("Läufer" if "running" in top else "Ballkünstler" if top in ("paddelball", "badminton", "tennis") else
            "Kilometerfresser" if "cycling" in top or "biking" in top else "Entdecker" if top in ("walking", "hiking") else "Allrounder")
    when = "Nachteulen-" if g(s, "sleep", "owl") else "Frühaufsteher-"
    calm = (g(s, "stress", "avg") or 0) < 35
    return {"name": f"{when}{kind}", "mood": "tiefenentspannt" if calm else "unter Strom, aber unaufhaltsam"}


def render(stats: dict) -> str:
    template = (HERE / "template.html").read_text(encoding="utf-8")
    data = json.dumps(stats, ensure_ascii=False).replace("</", "<\\/")  # keep the JSON from closing the <script>
    return template.replace("/*DATA*/null", data)


def main():
    stats = compute_stats(store.connect())
    OUT.write_text(render(stats), encoding="utf-8")
    print(f"{OUT} ({datetime.now():%d.%m.%Y %H:%M}, {stats['first']} – {stats['last']})")


if __name__ == "__main__":
    main()
