"""Pull data from the Garmin Personal API into SQLite: full backfill once, then daily at 08:00 (or on demand)."""
import json
import logging
import os
import time
from datetime import date, datetime, timedelta

from garmin_personal_api import GarminPersonalApiClient, HttpError, PersonalApiAuthenticator

from garmin_dash import store

log = logging.getLogger("garmin_sync")
SYNC_HOUR = 8  # sleep, HRV and fitness age of the night are final by then
DAY_HISTORY = 30  # intraday detail (HR curve, HRV readings) is fetched per day, so only keep the last month


def by_date(items, key="calendarDate"):
    return {i[key]: i for i in items or [] if i and i.get(key)}


# kind: (fetch(client, lo, hi) -> {day: raw json}, max days per request per Garmin docs)
# daily summaries already contain steps, stress, RHR, intensity minutes, floors, SpO2, respiration.
RANGE = {
    "daily": (lambda c, lo, hi: by_date((c.get_daily_summaries(lo, hi) or {}).get("data")), 180),
    "sleep": (lambda c, lo, hi: by_date(c.get_daily_sleep_summaries(lo, hi)), 28),
    "hrv": (lambda c, lo, hi: by_date((c.get_daily_hrv_summaries(lo, hi) or {}).get("hrvSummaries")), 180),
    "body_battery": (lambda c, lo, hi: by_date(c.get_daily_body_battery(lo, hi), "date"), 28),
    "weight": (lambda c, lo, hi: by_date((c.get_weight_measurements(lo, hi) or {}).get("dailyWeightSummaries"), "summaryDate"), 365),
}
DAY = {"heart_rate": "get_daily_heart_rate", "hrv_detail": "get_daily_hrv"}


def call(fn, *args, **kwargs):
    """Throttle to ~1 req/s and back off on rate limits / server errors (Garmin publishes no limits)."""
    for attempt in range(5):
        time.sleep(1)
        try:
            return fn(*args, **kwargs)
        except HttpError as e:
            if e.status_code not in (429, 500, 502, 503, 504) or attempt == 4:
                raise
            log.warning("HTTP %s, retry in %ss", e.status_code, 15 * 2**attempt)
            time.sleep(15 * 2**attempt)


def windows(start: date, end: date, max_days: int):
    """Yield (lo, hi) inclusive date windows of at most max_days, newest first."""
    while end >= start:
        lo = max(start, end - timedelta(days=max_days - 1))
        yield lo, end
        end = lo - timedelta(days=1)


def find_floor(fetch, kind: str, today: date, max_days: int, empty_stop: int = 2) -> date | None:
    """Walk back from today until `empty_stop` consecutive empty windows; return the oldest day with data."""
    oldest, empties = None, 0
    for lo, hi in windows(date(2000, 1, 1), today, max_days):
        rows = fetch(kind, lo, hi)
        if rows:
            oldest, empties = date.fromisoformat(min(rows)), 0
        else:
            empties += 1
            if empties >= empty_stop:
                break
    return oldest


def backfill_kind(con, fetch, kind: str, floor: date, today: date, max_days: int) -> None:
    """Fetch [floor, today] window by window; progress is kept in meta so a restart resumes."""
    done = store.get_meta(con, f"backfill:{kind}")
    end = date.fromisoformat(done) - timedelta(days=1) if done else today
    for lo, hi in windows(floor, end, max_days):
        store.put_daily(con, kind, fetch(kind, lo, hi))
        store.set_meta(con, f"backfill:{kind}", lo)


def sync_activities(con, client) -> None:
    """Page newest-first; after the first full backfill stop at the first page that hits a known activity."""
    known = {i for (i,) in con.execute("SELECT id FROM activities")}
    backfilled = store.get_meta(con, "backfill:activities")
    start = 0
    while True:
        page = call(client.search_activities, start=start, limit=50) or []
        for a in page:
            store.put_activity(con, a)
        if len(page) < 50 or (backfilled and any(a["activityId"] in known for a in page)):
            break
        start += 50
    store.set_meta(con, "backfill:activities", 1)


def refetch_since(last_sync: str | None, today: date) -> date:
    """Re-fetch since the last successful sync, min. 14 days: the watch may sync to Garmin days late, and the Pi
    may have been off. 14 days fit into one window of every kind, so this costs no extra requests."""
    if not last_sync:
        return today
    return min(today - timedelta(days=13), date.fromisoformat(last_sync[:10]) - timedelta(days=1))


def run_cycle(con, client, today: date) -> None:
    def fetch(kind, lo, hi):
        return call(RANGE[kind][0], client, lo, hi)

    if not store.get_meta(con, "floor"):
        store.set_meta(con, "floor", find_floor(fetch, "daily", today, 180) or today)
    floor = date.fromisoformat(store.get_meta(con, "floor"))
    since = refetch_since(store.get_meta(con, "last_sync"), today)

    for kind, (_, max_days) in RANGE.items():
        backfill_kind(con, fetch, kind, floor, today, max_days)
        for lo, hi in windows(max(since, floor), today, max_days):
            store.put_daily(con, kind, fetch(kind, lo, hi))
        log.info("synced %s", kind)

    for kind, method in DAY.items():
        for n in range(DAY_HISTORY):
            day = (today - timedelta(days=n)).isoformat()
            if n < 7 or not store.has_daily(con, kind, day):  # last week again: the watch may sync to Garmin days late
                store.put_daily(con, kind, {day: call(getattr(client, method), day)})

    store.put_daily(con, "fitness_age", {today.isoformat(): call(client.get_fitness_age, today)})
    store.set_meta(con, "hr_zones", json.dumps(call(client.get_heart_rate_zones)))
    sync_activities(con, client)


def next_run(now: datetime) -> datetime:
    run = now.replace(hour=SYNC_HOUR, minute=0, second=0, microsecond=0)
    return run if now < run else run + timedelta(days=1)


def sync_due(last_sync: str | None, now: datetime) -> bool:
    """True if the most recent 08:00 slot passed without a sync (e.g. the Pi was off)."""
    return not last_sync or datetime.fromisoformat(last_sync) < next_run(now) - timedelta(days=1)


def sync_once(con, key: str) -> bool:
    """One full sync; errors are logged and stored in meta for the dashboard. Returns success."""
    try:
        for force in (False, True):  # an expired/revoked cached token gives 401 -> retry once with a fresh one
            try:
                with PersonalApiAuthenticator() as auth:  # reuses its cached 24h token, renews <1h before expiry
                    token = auth.obtain_token(key, force_refresh=force)
                with GarminPersonalApiClient(token.access_token) as client:
                    run_cycle(con, client, date.today())
                break
            except HttpError as e:
                if e.status_code != 401 or force:
                    raise
        store.set_meta(con, "last_sync", datetime.now().isoformat(timespec="seconds"))
        store.set_meta(con, "last_error", "")
        log.info("sync ok")
        return True
    except Exception as e:
        log.exception("sync failed")
        store.set_meta(con, "last_error", f"{datetime.now():%d.%m. %H:%M}: {e}"[:500])
        return False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    key = os.environ["GARMIN_PERSONAL_API_KEY"]
    con = store.connect()
    if sync_due(store.get_meta(con, "last_sync"), datetime.now()):
        sync_once(con, key)
    while True:
        run = next_run(datetime.now())
        log.info("nächster Sync: %s", run)
        time.sleep(max(0, (run - datetime.now()).total_seconds()))
        sync_once(con, key)


if __name__ == "__main__":
    main()
