import json

from garmin_dash import store
from wrapped.build import compute_stats, render


def day(steps, stress=30, rhr=55):
    return {"movement": {"steps": {"value": steps, "distanceInMeters": steps * 0.8}},
            "stress": {"avgLevel": stress}, "heartRate": {"restingValue": rhr},
            "intensityMinutes": {"moderate": 10, "vigorous": 5, "goal": 150}}


def activity(i, start, sport, minutes, km=0):
    return {"activityId": i, "startTimeLocal": start, "activityType": {"typeKey": sport},
            "duration": minutes * 60, "distance": km * 1000, "maxHR": 170 + i, "fastestSplit_1000": 330.4}


def test_stats_from_small_db(tmp_path):
    con = store.connect(tmp_path / "t.db")
    store.put_daily(con, "daily", {"2026-03-01": day(1000), "2026-03-02": day(5000, stress=-1, rhr=50),
                                   "2026-04-01": day(2000),
                                   "2025-12-31": day(99999, rhr=40)})  # previous year: must not count
    store.put_daily(con, "sleep", {"2026-03-02": {"sleepTimeSeconds": 8 * 3600, "deepSleepSeconds": 3600,
                                                  "sleepStartTimestampLocal": 1772409600000,  # 2026-03-02 00:00
                                                  "sleepEndTimestampLocal": 1772438400000}})
    store.put_daily(con, "weight", {})  # empty kinds must not break anything
    store.put_activity(con, activity(1, "2026-03-01 18:00:00", "running", 30, km=5))
    store.put_activity(con, activity(2, "2026-03-02 18:00:00", "indoor_cycling", 60))

    s = compute_stats(con)
    assert s["days"] == 32
    assert s["steps"]["total"] == 8000 and s["steps"]["best_day"] == "2. März"
    assert s["sports"]["top"][0] == {"name": "Indoor-Rad", "hours": 1.0, "count": 1}
    assert s["running"] == {"count": 1, "km": 5.0, "longest": 5.0, "longest_day": "1. März", "fastest_km": "5:30"}
    assert s["sleep"]["hours"] == 8 and s["sleep"]["bed"] == "0:00" and s["sleep"]["owl"]
    assert s["intensity"]["minutes"] == 60  # vigorous counts double
    assert s["intensity"]["weeks"] == 0  # no full Monday–Sunday week in the data
    assert s["stress"]["avg"] == 30  # the -1 "no data" day is ignored
    assert s["heart"]["low"] == 50
    assert "fitness_age" not in s and s["month"]["name"] == "März"

    html = render(s)
    assert "/*DATA*/" not in html
    assert json.dumps(s["persona"]["name"], ensure_ascii=False) in html

    old = compute_stats(con, 2025)  # e.g. built in January for the year before
    assert old["year"] == 2025 and old["days"] == 1 and old["steps"]["total"] == 99999
    assert "sports" not in old  # activities of 2026 stay out
