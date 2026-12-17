from datetime import date, timedelta

from garmin_dash import store
from garmin_dash.sync import backfill_kind, find_floor, windows


def test_windows_cover_range_newest_first_without_gaps():
    ws = list(windows(date(2026, 1, 1), date(2026, 1, 20), 7))
    assert ws == [
        (date(2026, 1, 14), date(2026, 1, 20)),
        (date(2026, 1, 7), date(2026, 1, 13)),
        (date(2026, 1, 1), date(2026, 1, 6)),
    ]


def test_windows_single_day():
    assert list(windows(date(2026, 1, 1), date(2026, 1, 1), 7)) == [(date(2026, 1, 1), date(2026, 1, 1))]


def fake_fetch(first_day, last_day):
    """Pretend data exists for every day in [first_day, last_day]."""
    calls = []

    def fetch(kind, lo, hi):
        calls.append((lo, hi))
        days = (lo + timedelta(n) for n in range((hi - lo).days + 1))
        return {d.isoformat(): {"d": d.isoformat()} for d in days if first_day <= d <= last_day}

    return fetch, calls


def test_find_floor_stops_after_two_empty_windows():
    fetch, calls = fake_fetch(date(2025, 3, 10), date(2026, 10, 28))
    assert find_floor(fetch, "daily_summaries", date(2026, 10, 28), 180) == date(2025, 3, 10)
    assert len(calls) == 6  # 4 windows with data + 2 empty


def test_find_floor_no_data():
    fetch, _ = fake_fetch(date(2030, 1, 1), date(2030, 1, 1))
    assert find_floor(fetch, "daily_summaries", date(2026, 10, 28), 180) is None


def test_backfill_stores_all_days_and_resumes(tmp_path):
    con = store.connect(tmp_path / "t.db")
    floor, today = date(2026, 10, 1), date(2026, 10, 28)
    fetch, calls = fake_fetch(floor, today)
    backfill_kind(con, fetch, "stress", floor, today, 7)
    assert con.execute("select count(*) from daily where kind='stress'").fetchone()[0] == 28
    calls.clear()
    backfill_kind(con, fetch, "stress", floor, today, 7)  # already done -> no calls
    assert calls == []


def test_upsert_overwrites_same_day(tmp_path):
    con = store.connect(tmp_path / "t.db")
    store.put_daily(con, "steps", {"2026-10-28": {"v": 1}})
    store.put_daily(con, "steps", {"2026-10-28": {"v": 2}})
    assert store.load_daily(con, "steps") == [("2026-10-28", {"v": 2})]


class FakeClient:
    def __init__(self, n):
        self.acts = [{"activityId": i, "startTimeLocal": f"2026-01-01 00:00:{i:02d}"} for i in range(n, 0, -1)]
        self.calls = 0

    def search_activities(self, *, start=0, limit=20):
        self.calls += 1
        return self.acts[start:start + limit]


def test_activities_backfill_then_incremental(tmp_path, monkeypatch):
    from garmin_dash import sync
    monkeypatch.setattr(sync.time, "sleep", lambda s: None)
    con = store.connect(tmp_path / "t.db")
    client = FakeClient(120)
    sync.sync_activities(con, client)
    assert len(store.load_activities(con)) == 120 and client.calls == 3
    client.acts.insert(0, {"activityId": 999, "startTimeLocal": "2026-02-01 00:00:00"})
    client.calls = 0
    sync.sync_activities(con, client)
    assert len(store.load_activities(con)) == 121 and client.calls == 1


def test_by_date_skips_items_without_date():
    from garmin_dash.sync import by_date
    assert by_date([{"calendarDate": "2026-10-01", "v": 1}, {"v": 2}, None]) == {"2026-10-01": {"calendarDate": "2026-10-01", "v": 1}}


def test_next_run_is_next_8am():
    from datetime import datetime
    from garmin_dash.sync import next_run
    assert next_run(datetime(2026, 10, 28, 7, 59)) == datetime(2026, 10, 28, 8, 0)
    assert next_run(datetime(2026, 10, 28, 8, 0)) == datetime(2026, 10, 29, 8, 0)
    assert next_run(datetime(2026, 10, 28, 23, 0)) == datetime(2026, 10, 29, 8, 0)


def test_sync_due_catches_up_missed_8am():
    from datetime import datetime
    from garmin_dash.sync import sync_due
    now = datetime(2026, 10, 28, 13, 0)
    assert sync_due(None, now)
    assert sync_due("2026-10-28T07:30:00", now)       # last sync before today's 08:00 -> missed
    assert not sync_due("2026-10-28T08:00:05", now)
    assert not sync_due("2026-10-27T09:00:00", datetime(2026, 10, 28, 7, 0))  # today's 08:00 not reached yet


def test_refetch_since_covers_late_data_and_downtime():
    from garmin_dash.sync import refetch_since
    today = date(2026, 12, 17)
    assert refetch_since(None, today) == today  # first run: the backfill covers everything
    assert refetch_since("2026-12-16T08:00:01", today) == date(2026, 12, 4)  # at least 14 days
    assert refetch_since("2026-11-27T08:00:01", today) == date(2026, 11, 26)  # Pi was off for 20 days
