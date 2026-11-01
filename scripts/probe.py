"""Call every Personal API endpoint once and dump the raw JSON to data/samples/ (schema discovery)."""
import json
import os
from datetime import date, timedelta
from pathlib import Path

from garmin_personal_api import GarminPersonalApiClient, PersonalApiAuthenticator

out = Path("data/samples")
out.mkdir(parents=True, exist_ok=True)
today = date.today()
d1, d7, d28 = today - timedelta(days=1), today - timedelta(days=6), today - timedelta(days=27)

with PersonalApiAuthenticator() as auth:
    token = auth.obtain_token(os.environ["GARMIN_PERSONAL_API_KEY"])

with GarminPersonalApiClient(token.access_token) as c:
    calls = {
        "profile": lambda: c.get_user_profile_settings(),
        "daily_summaries": lambda: c.get_daily_summaries(d7, today),
        "sleep_summaries": lambda: c.get_daily_sleep_summaries(d7, today),
        "daily_sleep": lambda: c.get_daily_sleep(d1),
        "hrv_summaries": lambda: c.get_daily_hrv_summaries(d7, today),
        "hrv": lambda: c.get_daily_hrv(d1),
        "body_battery": lambda: c.get_daily_body_battery(d7, today),
        "stress": lambda: c.get_daily_stress(d7, today),
        "steps": lambda: c.get_daily_steps(d7, today),
        "heart_rate": lambda: c.get_daily_heart_rate(d1),
        "hr_zones": lambda: c.get_heart_rate_zones(),
        "spo2": lambda: c.get_daily_spo2(d1),
        "fitness_age": lambda: c.get_fitness_age(today),
        "hydration": lambda: c.get_daily_hydration(d7, today),
        "weight": lambda: c.get_weight_measurements(d28, today),
        "weight_goals": lambda: c.get_effective_weight_goals(d28, today),
        "food_logs": lambda: c.get_daily_food_logs(d1),
        "wellness_activities": lambda: c.get_wellness_activity_summaries(d7, today),
        "activities": lambda: c.search_activities(limit=5),
    }
    for name, call in calls.items():
        try:
            data = call()
            (out / f"{name}.json").write_text(json.dumps(data, indent=2))
            print(f"ok   {name}: {type(data).__name__} {len(data) if hasattr(data, '__len__') else ''}")
        except Exception as e:
            print(f"FAIL {name}: {e}"[:300])
    acts = json.loads((out / "activities.json").read_text() or "[]") if (out / "activities.json").exists() else []
    if acts:
        aid = acts[0]["activityId"]
        (out / "activity.json").write_text(json.dumps(c.get_activity(aid), indent=2))
        (out / "activity.zip").write_bytes(c.download_activity(aid))
        print(f"ok   activity {aid} + FIT zip")
