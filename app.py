"""Garmin health & training dashboard (Streamlit). Reads data/garmin.db written by garmin_dash.sync."""
import io
import os
import zipfile
from datetime import date, timedelta

import altair as alt
import fitdecode
import pandas as pd
import streamlit as st

from garmin_dash import store, sync

st.set_page_config(page_title="Garmin Dashboard", page_icon="❤️", layout="wide")
TZ = os.environ.get("DASH_TZ", "Europe/Berlin")
FIT_DIR = store.DB_PATH.parent / "fit"

# dataviz reference palette, categorical slots in fixed order (light / dark steps)
DARK = st.context.theme.type == "dark"
C = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181"] if DARK else ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]
GRAY = "#6b6a66" if DARK else "#b5b3ad"
DE = {"number": {"decimal": ",", "thousands": ".", "grouping": [3], "currency": ["", " €"]},
      "time": {"dateTime": "%A, %e. %B %Y, %X", "date": "%d.%m.%Y", "time": "%H:%M:%S", "periods": ["AM", "PM"],
               "days": ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"],
               "shortDays": ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"],
               "months": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"],
               "shortMonths": ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]}}


def show(c):
    st.altair_chart(c.configure(locale=DE), width="stretch")


def g(d, *path, default=None):
    for p in path:
        if not isinstance(d, dict):
            return default
        d = d.get(p)
    return default if d is None else d


SPORTS = {"running": "Laufen", "trail_running": "Trailrun", "treadmill_running": "Laufband", "cycling": "Radfahren",
          "indoor_cycling": "Indoor-Rad", "road_biking": "Rennrad", "mountain_biking": "MTB", "walking": "Gehen",
          "hiking": "Wandern", "lap_swimming": "Schwimmen", "open_water_swimming": "Freiwasser", "strength_training": "Kraft",
          "indoor_rowing": "Rudergerät", "paddelball": "Padel", "badminton": "Badminton", "yoga": "Yoga", "hiit": "HIIT"}


def sport_name(key):
    return SPORTS.get(key, key.replace("_", " ").title())


# ---------- data ----------
@st.cache_data(ttl=300)
def load():
    con = store.connect()
    rows = lambda kind: store.load_daily(con, kind)  # noqa: E731

    daily = pd.DataFrame([{
        "date": d,
        "Schritte": g(x, "movement", "steps", "value"), "Schrittziel": g(x, "movement", "steps", "goal"),
        "Distanz km": (g(x, "movement", "steps", "distanceInMeters") or 0) / 1000,
        "Etagen": g(x, "movement", "floorsAscended", "value"),
        "kcal aktiv": g(x, "calories", "burnedActive"), "kcal gesamt": g(x, "calories", "burnedTotal"),
        "Ruhepuls": g(x, "heartRate", "restingValue"), "Puls min": g(x, "heartRate", "minValue"), "Puls max": g(x, "heartRate", "maxValue"),
        "Stress Ø": g(x, "stress", "avgLevel"), "Stress max": g(x, "stress", "maxLevel"),
        "BB min": g(x, "bodyBattery", "minValue"), "BB max": g(x, "bodyBattery", "maxValue"), "BB aktuell": g(x, "bodyBattery", "latestValue"),
        "BB geladen": g(x, "bodyBattery", "chargedValue"), "BB verbraucht": g(x, "bodyBattery", "drainedValue"),
        "Moderat": g(x, "intensityMinutes", "moderate"), "Intensiv": g(x, "intensityMinutes", "vigorous"),
        "IM-Ziel": g(x, "intensityMinutes", "goal"),
        "Atmung Ø": g(x, "respiration", "avgValue"), "SpO2 Ø": g(x, "pulseOx", "avgValue"),
        **{f"Stress {k}": (g(x, "stress", f"{k.lower()}DurationInMillis") or 0) / 3.6e6 for k in ("Rest", "Low", "Medium", "High")},
    } for d, x in rows("daily")])

    sleep = pd.DataFrame([{
        "date": d, "Score": g(x, "sleepScores", "overall", "value"), "Qualität": g(x, "sleepScores", "overall", "qualifierKey"),
        "Schlaf h": (x.get("sleepTimeSeconds") or 0) / 3600, "Bedarf h": (g(x, "sleepNeed", "actual") or 0) / 60,
        "Tief": (x.get("deepSleepSeconds") or 0) / 3600, "Leicht": (x.get("lightSleepSeconds") or 0) / 3600,
        "REM": (x.get("remSleepSeconds") or 0) / 3600, "Wach": (x.get("awakeSleepSeconds") or 0) / 3600,
        "SpO2": x.get("averageSpO2Value"), "SpO2 min": x.get("lowestSpO2Value"), "Atmung": x.get("averageRespirationValue"),
        "Puls im Schlaf": x.get("avgHeartRate"), "Schlafstress": x.get("avgSleepStress"),
        "Einschlafen": x.get("sleepStartTimestampLocal"), "Aufwachen": x.get("sleepEndTimestampLocal"),
    } for d, x in rows("sleep") if x.get("sleepTimeSeconds")])

    hrv = pd.DataFrame([{
        "date": d, "HRV Nacht": x.get("lastNightAvg"), "HRV 7T": x.get("weeklyAvg"), "Status": x.get("status"),
        "Baseline unten": g(x, "baseline", "balancedLow"), "Baseline oben": g(x, "baseline", "balancedUpper"),
    } for d, x in rows("hrv")])

    weight = pd.DataFrame([{
        "date": d, "Gewicht kg": g(x, "latestWeight", "weight", default=0) / 1000 or None,
        "BMI": g(x, "latestWeight", "bmi"), "Körperfett %": g(x, "latestWeight", "bodyFat") or None,
        "Muskelmasse kg": (g(x, "latestWeight", "muscleMass") or 0) / 1000 or None,
        "Körperwasser %": g(x, "latestWeight", "bodyWater") or None,
    } for d, x in rows("weight")])

    acts = pd.DataFrame([{
        "id": a["activityId"], "Start": pd.Timestamp(a["startTimeLocal"]), "Name": a.get("activityName"),
        "Sport": sport_name(g(a, "activityType", "typeKey", default="other")),
        "Distanz km": (a.get("distance") or 0) / 1000, "Dauer min": (a.get("duration") or 0) / 60,
        "Ø Puls": a.get("averageHR"), "Max Puls": a.get("maxHR"), "kcal": a.get("calories"),
        "Aerob TE": a.get("aerobicTrainingEffect"), "Anaerob TE": a.get("anaerobicTrainingEffect"),
        "Training Load": a.get("activityTrainingLoad"), "Ø Leistung W": a.get("avgPower"),
        "Höhenmeter": a.get("elevationGain"), "Ø km/h": (a.get("averageSpeed") or 0) * 3.6,
        **{f"Zone {z}": (a.get(f"hrTimeInZone_{z}") or 0) / 60 for z in range(1, 6)},
    } for a in store.load_activities(con)])

    fitness = pd.DataFrame([{"date": d, "Fitness-Alter": x.get("fitnessAge"), "Alter": x.get("chronologicalAge")}
                            for d, x in rows("fitness_age") if x])
    intraday = {k: dict(rows(k)) for k in ("heart_rate", "body_battery", "hrv_detail")}
    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    for df in (daily, sleep, hrv, weight, fitness):
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"])
    return daily, sleep, hrv, weight, acts, fitness, intraday, meta


def ms_to_local(ms):
    return pd.to_datetime(ms, unit="ms", utc=True).dt.tz_convert(TZ).dt.tz_localize(None)


# ---------- chart helpers ----------
def chart(df, x, cols, title, kind="line", height=240, y_title=None, stack=False, rule=None, colors=None, fmt=".0f", unit="yearmonthdate"):
    """Long-format Altair chart with hover tooltips; one shared y-axis, fixed categorical colour order."""
    data = df[[x, *cols]].melt(x, var_name="Serie", value_name="Wert").dropna()
    if data.empty:
        st.caption(f"{title}: keine Daten im Zeitraum")
        return
    intraday = data[x].max() - data[x].min() < pd.Timedelta(days=2)
    axis = alt.Axis(format="%H:%M" if intraday else "%d.%m.", labelOverlap=True)
    tip = alt.Tooltip(f"{x}:T", title="Zeit" if intraday else "Datum", format="%H:%M" if intraday else "%a %d.%m.%Y")
    scale = alt.Scale(domain=cols, range=colors or C[: len(cols)])
    legend = alt.Legend(orient="top", title=None) if len(cols) > 1 else None
    enc = dict(color=alt.Color("Serie:N", scale=scale, legend=legend, sort=cols),
               tooltip=[tip, "Serie:N", alt.Tooltip("Wert:Q", format=fmt)])
    if kind == "bar":  # timeUnit gives each bar a full day/week band instead of a hairline
        layer = alt.Chart(data, title=title).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2, width={"band": 0.8}).encode(
            x=alt.X(f"{unit}({x}):T", title=None, axis=axis), y=alt.Y("Wert:Q", title=y_title, stack="zero" if stack else None),
            tooltip=[alt.Tooltip(f"{unit}({x}):T", title="Woche ab" if unit == "yearweek" else "Datum", format="%a %d.%m.%Y"), *enc["tooltip"][1:]],
            color=enc["color"])
    else:
        layer = alt.Chart(data, title=title).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=40, opacity=0 if intraday else 0.9)).encode(
            x=alt.X(f"{x}:T", title=None, axis=axis), y=alt.Y("Wert:Q", title=y_title, scale=alt.Scale(zero=False)), **enc)
    if rule is not None:
        layer += alt.Chart(pd.DataFrame({"y": [rule]})).mark_rule(strokeDash=[4, 4], color=GRAY).encode(y="y:Q")
    show(layer.properties(height=height))


def band_chart(df, x, y, lo, hi, title):
    """Line with a grey reference band (e.g. HRV baseline range)."""
    d = df[[x, y, lo, hi]].dropna(subset=[y])
    if d.empty:
        st.caption(f"{title}: keine Daten im Zeitraum")
        return
    band = alt.Chart(d).mark_area(opacity=0.25, color=GRAY).encode(x=alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%d.%m.", labelOverlap=True)), y=alt.Y(f"{lo}:Q", scale=alt.Scale(zero=False)), y2=f"{hi}:Q")
    line = alt.Chart(d).mark_line(strokeWidth=2, color=C[0], point=alt.OverlayMarkDef(size=40, opacity=0)).encode(
        x=f"{x}:T", y=alt.Y(f"{y}:Q", title=None),
        tooltip=[alt.Tooltip(f"{x}:T", title="Datum", format="%a %d.%m.%Y"), y, lo, hi])
    show((band + line).properties(title=title, height=260))


def kpi(col, label, series, fmt="{:.0f}", unit="", inverse=False, help=None, delta=True):
    """Stat tile: latest value, delta vs. previous-7-day mean, 14-day sparkline."""
    s = series.dropna()
    if s.empty:
        col.metric(label, "–", border=True)
        return
    now, prev = s.iloc[-1], s.iloc[-8:-1].mean()
    diff = f"{now - prev:+.0f} vs. Ø 7T" if delta and pd.notna(prev) else None
    col.metric(label, fmt.format(now).replace(",", ".") + unit, diff, delta_color="inverse" if inverse else "normal",
               chart_data=s.iloc[-14:].round(1).tolist(), border=True, help=help)


# ---------- FIT (on demand) ----------
def fit_zip(activity_id: int) -> bytes:
    path = FIT_DIR / f"{activity_id}.zip"
    if not path.exists():
        from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator
        with PersonalApiAuthenticator() as auth:
            token = auth.obtain_token(os.environ["GARMIN_PERSONAL_API_KEY"])
        with GarminPersonalApiClient(token.access_token) as client:
            FIT_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(client.download_activity(activity_id))
    return path.read_bytes()


@st.cache_data(max_entries=20)
def fit_records(activity_id: int) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(fit_zip(activity_id))) as z:
        raw = z.read(next(n for n in z.namelist() if n.lower().endswith(".fit")))
    recs = []
    with fitdecode.FitReader(io.BytesIO(raw)) as r:
        for f in r:
            if isinstance(f, fitdecode.FitDataMessage) and f.name == "record":
                v = lambda k: f.get_value(k, fallback=None)  # noqa: E731
                recs.append({"t": v("timestamp"), "lat": v("position_lat"), "lon": v("position_long"),
                             "Puls": v("heart_rate"), "speed": v("enhanced_speed") or v("speed"),
                             "Höhe": v("enhanced_altitude") or v("altitude"), "Leistung": v("power"),
                             "Kadenz": v("cadence"), "km": (v("distance") or 0) / 1000})
    df = pd.DataFrame(recs)
    if df.empty:
        return df
    df["t"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert(TZ).dt.tz_localize(None)
    for c in ("lat", "lon"):  # FIT stores positions in semicircles
        df[c] = df[c].astype(float) * 180 / 2**31
    df["km/h"] = df["speed"].astype(float) * 3.6
    df["Pace min/km"] = (60 / df["km/h"]).where(df["km/h"] > 2)
    return df


# ---------- layout ----------
daily, sleep, hrv, weight, acts, fitness, intraday, meta = load()

with st.sidebar:
    st.title("Garmin Dashboard")
    span = st.segmented_control("Zeitraum", ["7T", "30T", "90T", "1J", "Alles"], default="30T") or "30T"
    st.caption(f"Letzter Sync: {meta.get('last_sync', '–').replace('T', ' ')}")
    if meta.get("last_error"):
        st.error(f"Sync-Fehler: {meta['last_error']}")
    if st.button("Jetzt synchronisieren"):
        with st.spinner("Hole neue Daten von Garmin …"):
            sync.sync_once(store.connect(), os.environ["GARMIN_PERSONAL_API_KEY"])
        st.cache_data.clear()
        st.rerun()

if daily.empty:
    st.info("Noch keine Daten – läuft der Sync-Dienst?")
    st.stop()

days = {"7T": 7, "30T": 30, "90T": 90, "1J": 365, "Alles": 100_000}[span]
start = pd.Timestamp(date.today() - timedelta(days=days - 1))
cut = lambda df, col="date": df[df[col] >= start] if not df.empty else df  # noqa: E731
D, S, H, W = cut(daily), cut(sleep), cut(hrv), cut(weight)
A = cut(acts, "Start")

tabs = st.tabs(["Heute", "Schlaf", "Herz & HRV", "Stress & Energie", "Alltag", "Training", "Körper"])

# Heute
with tabs[0]:
    c = st.columns(4)
    kpi(c[0], "Body Battery", daily["BB aktuell"], help="Aktueller Stand; Verlauf = Stand am Tagesende", delta=False)
    kpi(c[1], "Schlaf-Score", sleep["Score"] if not sleep.empty else pd.Series(dtype=float))
    if not hrv.empty:
        last = hrv.dropna(subset=["HRV Nacht"]).iloc[-1]
        status = {"BALANCED": "ausgeglichen", "UNBALANCED": "unausgeglichen", "LOW": "niedrig", "POOR": "schlecht"}.get(last["Status"], last["Status"] or "")
        kpi(c[2], f"HRV (ms) · {status}", hrv["HRV Nacht"])
    else:
        kpi(c[2], "HRV (ms)", pd.Series(dtype=float))
    kpi(c[3], "Ruhepuls", daily["Ruhepuls"], unit=" bpm", inverse=True)
    c = st.columns(4)
    kpi(c[0], "Stress Ø", daily["Stress Ø"], inverse=True)
    kpi(c[1], "Schritte heute", daily["Schritte"], fmt="{:,.0f}", help="Bisheriger Tagesstand")
    week = daily[daily["date"] >= pd.Timestamp(date.today() - timedelta(days=date.today().weekday()))]
    im = (week["Moderat"].fillna(0) + 2 * week["Intensiv"].fillna(0)).sum()  # Garmin counts vigorous minutes double
    c[2].metric("Intensitätsminuten Woche", f"{im:.0f} / {daily['IM-Ziel'].dropna().iloc[-1] if daily['IM-Ziel'].notna().any() else 150:.0f}", border=True)
    if not fitness.empty:
        f = fitness.iloc[-1]
        c[3].metric("Fitness-Alter", f"{f['Fitness-Alter']:.1f}", f"{f['Fitness-Alter'] - f['Alter']:+.1f} vs. echtes Alter", delta_color="inverse", border=True)

    day = st.date_input("Tagesverlauf", date.today(), max_value=date.today(), format="DD.MM.YYYY").isoformat()
    left, right = st.columns(2)
    with left:
        hr = g(intraday["heart_rate"].get(day), "heartRateValues") or []
        hr = pd.DataFrame([v for v in hr if v and v[1] is not None], columns=["ts", "Puls"])
        if not hr.empty:
            hr["Zeit"] = ms_to_local(hr["ts"])
        chart(hr if not hr.empty else pd.DataFrame(columns=["Zeit", "Puls"]), "Zeit", ["Puls"], "Herzfrequenz (bpm)")
    with right:
        bb = g(intraday["body_battery"].get(day), "bodyBatteryValuesArray") or []
        bb = pd.DataFrame([v[:2] for v in bb if v and v[1] is not None], columns=["ts", "Body Battery"])
        if not bb.empty:
            bb["Zeit"] = ms_to_local(bb["ts"])
        chart(bb if not bb.empty else pd.DataFrame(columns=["Zeit", "Body Battery"]), "Zeit", ["Body Battery"], "Body Battery", colors=[C[2]])

# Schlaf
with tabs[1]:
    if S.empty:
        st.caption("Keine Schlafdaten im Zeitraum")
    else:
        c = st.columns(4)
        c[0].metric("Ø Score", f"{S['Score'].mean():.0f}", border=True)
        c[1].metric("Ø Dauer", f"{S['Schlaf h'].mean():.1f} h", border=True)
        c[2].metric("Ø Tiefschlaf", f"{S['Tief'].mean() * 60:.0f} min", border=True)
        c[3].metric("Ø REM", f"{S['REM'].mean() * 60:.0f} min", border=True)
        chart(S, "date", ["Score"], "Schlaf-Score")
        chart(S, "date", ["Tief", "Leicht", "REM", "Wach"], "Schlafphasen (h)", kind="bar", stack=True, fmt=".1f")
        chart(S, "date", ["Schlaf h", "Bedarf h"], "Schlafdauer vs. Schlafbedarf (h)", fmt=".1f")
        l, r = st.columns(2)
        with l:
            chart(S, "date", ["SpO2"], "SpO2 im Schlaf (%)")
        with r:
            chart(S, "date", ["Atmung"], "Atemfrequenz im Schlaf (/min)")

# Herz & HRV
with tabs[2]:
    band_chart(H, "date", "HRV Nacht", "Baseline unten", "Baseline oben", "HRV nachts (ms) mit Baseline-Bereich")
    chart(D, "date", ["Ruhepuls"], "Ruhepuls (bpm)")
    l, r = st.columns(2)
    with l:
        chart(D, "date", ["Puls min", "Puls max"], "Tages-Puls min/max (bpm)")
    with r:
        if len(fitness) > 1:
            chart(cut(fitness), "date", ["Fitness-Alter"], "Fitness-Alter", fmt=".1f")
        else:  # the API only returns the current value, so history builds up one sync per day
            st.caption("Fitness-Alter: Der Verlauf wird ab dem ersten Sync täglich aufgezeichnet.")
    with st.expander("HRV-Messungen einer Nacht"):
        d = st.date_input("Nacht", date.today(), max_value=date.today(), format="DD.MM.YYYY", key="hrvd").isoformat()
        readings = pd.DataFrame(g(intraday["hrv_detail"].get(d), "hrvReadings") or [])
        if readings.empty:
            st.caption("Keine Messungen (Detaildaten werden für die letzten 30 Tage gespeichert)")
        else:
            readings["Zeit"] = pd.to_datetime(readings["readingTimeLocal"])
            chart(readings.rename(columns={"hrvValue": "HRV"}), "Zeit", ["HRV"], "HRV-Messungen (ms)")

# Stress & Energie
with tabs[3]:
    chart(D, "date", ["Stress Ø"], "Stress-Durchschnitt pro Tag", kind="bar")
    chart(D, "date", ["Stress Rest", "Stress Low", "Stress Medium", "Stress High"], "Stress-Verteilung (h)", kind="bar", stack=True,
          colors=[C[2], C[0], C[3], C[1]], fmt=".1f")
    l, r = st.columns(2)
    with l:
        chart(D, "date", ["BB geladen", "BB verbraucht"], "Body Battery geladen / verbraucht", kind="bar", colors=[C[2], C[1]])
    with r:
        chart(D, "date", ["BB max", "BB min"], "Body Battery Tageshoch / -tief", colors=[C[2], C[1]])

# Alltag
with tabs[4]:
    goal = D["Schrittziel"].dropna()
    chart(D, "date", ["Schritte"], "Schritte", kind="bar", rule=goal.iloc[-1] if not goal.empty else None, fmt=",.0f")
    wk = D.set_index("date")[["Moderat", "Intensiv"]].fillna(0).resample("W-MON", label="left", closed="left").sum().reset_index()
    wk["Intensiv ×2"] = wk.pop("Intensiv") * 2
    chart(wk, "date", ["Moderat", "Intensiv ×2"], "Intensitätsminuten pro Woche", kind="bar", stack=True, rule=150, unit="yearweek")
    l, r = st.columns(2)
    with l:
        chart(D, "date", ["kcal aktiv"], "Aktive Kalorien", kind="bar")
    with r:
        chart(D, "date", ["Etagen"], "Etagen hoch", kind="bar")

# Training
with tabs[5]:
    if A.empty:
        st.caption("Keine Aktivitäten im Zeitraum")
    else:
        c = st.columns(4)
        c[0].metric("Einheiten", len(A), border=True)
        c[1].metric("Zeit", f"{A['Dauer min'].sum() / 60:.1f} h", border=True)
        c[2].metric("Distanz", f"{A['Distanz km'].sum():.1f} km", border=True)
        c[3].metric("Training Load Σ", f"{A['Training Load'].sum():.0f}", border=True)
        sports = A.groupby("Sport")["Dauer min"].sum().sort_values(ascending=False).index.tolist()
        top = sports[:4]  # >4 categorical series fold into "Andere"
        wk = A.assign(Sport=A["Sport"].where(A["Sport"].isin(top), "Andere"), Woche=A["Start"].dt.to_period("W-SUN").dt.start_time)
        wk = wk.pivot_table(index="Woche", columns="Sport", values="Dauer min", aggfunc="sum").fillna(0).div(60).reset_index()
        cols = [s for s in [*top, "Andere"] if s in wk]
        chart(wk, "Woche", cols, "Trainingszeit pro Woche nach Sportart (h)", kind="bar", stack=True, fmt=".1f", unit="yearweek")
        zones = A[[f"Zone {z}" for z in range(1, 6)]].sum().rename("min").reset_index().rename(columns={"index": "Zone"})
        l, r = st.columns(2)
        with l:
            show(alt.Chart(zones, title="Zeit in Herzfrequenzzonen (min)").mark_bar(cornerRadiusEnd=2).encode(
                y=alt.Y("Zone:N", title=None), x=alt.X("min:Q", title=None),
                color=alt.Color("Zone:N", scale=alt.Scale(range=["#cde2fb", "#86b6ef", "#3987e5", "#1c5cab", "#0d366b"]), legend=None),
                tooltip=["Zone", alt.Tooltip("min:Q", format=".0f")]).properties(height=220))
        with r:
            chart(A.sort_values("Start"), "Start", ["Aerob TE", "Anaerob TE"], "Trainingseffekt", fmt=".1f")

        table = A.sort_values("Start", ascending=False)
        st.subheader("Aktivitäten")
        sel = st.dataframe(
            table[["Start", "Name", "Sport", "Dauer min", "Distanz km", "Ø Puls", "Max Puls", "kcal", "Aerob TE", "Anaerob TE", "Training Load", "Ø Leistung W", "Höhenmeter"]],
            hide_index=True, on_select="rerun", selection_mode="single-row", width="stretch",
            column_config={"Start": st.column_config.DatetimeColumn(format="DD.MM.YY HH:mm"),
                           "Dauer min": st.column_config.NumberColumn(format="%.0f"), "Training Load": st.column_config.NumberColumn(format="%.0f"),
                           "Aerob TE": st.column_config.NumberColumn(format="%.1f"), "Anaerob TE": st.column_config.NumberColumn(format="%.1f"), "Distanz km": st.column_config.NumberColumn(format="%.2f")})
        if sel.selection.rows:
            a = table.iloc[sel.selection.rows[0]]
            st.subheader(f"{a['Name']} · {a['Start']:%d.%m.%Y %H:%M}")
            try:
                rec = fit_records(int(a["id"]))
            except Exception as e:  # download needs the API key; show why instead of crashing the page
                st.error(f"FIT-Datei konnte nicht geladen werden: {e}")
                rec = pd.DataFrame()
            if rec.empty:
                st.caption("Keine Aufzeichnung")
            else:
                gps = rec.dropna(subset=["lat", "lon"])
                if not gps.empty:
                    st.map(gps, latitude="lat", longitude="lon", size=2, color=C[1], height=350)
                pace = "Pace min/km" if a["Sport"] in ("Laufen", "Trailrun", "Gehen", "Wandern", "Laufband") else "km/h"
                l, r = st.columns(2)
                with l:
                    chart(rec, "t", ["Puls"], "Puls (bpm)", height=200)
                    chart(rec, "t", ["Höhe"], "Höhe (m)", height=200)
                with r:
                    chart(rec, "t", [pace], pace, height=200, fmt=".2f")
                    if rec["Leistung"].notna().any():
                        chart(rec, "t", ["Leistung"], "Leistung (W)", height=200)
        else:
            st.caption("Zeile anklicken für Karte und Verlauf")

# Körper
with tabs[6]:
    if weight.empty:
        st.caption("Keine Gewichtsdaten")
    else:
        lw = weight.dropna(subset=["Gewicht kg"]).iloc[-1]
        c = st.columns(4)
        c[0].metric("Gewicht", f"{lw['Gewicht kg']:.1f} kg", border=True)
        c[1].metric("BMI", f"{lw['BMI']:.1f}" if pd.notna(lw["BMI"]) else "–", border=True)
        c[2].metric("Körperfett", f"{lw['Körperfett %']:.1f} %" if pd.notna(lw["Körperfett %"]) else "–", border=True)
        c[3].metric("Muskelmasse", f"{lw['Muskelmasse kg']:.1f} kg" if pd.notna(lw["Muskelmasse kg"]) else "–", border=True)
        W = W if not W.empty else weight
        chart(W, "date", ["Gewicht kg"], "Gewicht (kg)", fmt=".1f")
        l, r = st.columns(2)
        with l:
            chart(W, "date", ["Körperfett %"], "Körperfett (%)", fmt=".1f")
        with r:
            chart(W, "date", ["Muskelmasse kg"], "Muskelmasse (kg)", fmt=".1f")
