"""SQLite storage: raw Garmin JSON per (metric, day), activities, and sync metadata."""
import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("GARMIN_DB", "data/garmin.db"))


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    # WAL lets the dashboard read while the sync process writes.
    con.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS daily(kind TEXT, date TEXT, json TEXT, PRIMARY KEY(kind, date));
        CREATE TABLE IF NOT EXISTS activities(id INTEGER PRIMARY KEY, start TEXT, json TEXT);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
    """)
    return con


def put_daily(con, kind: str, rows: dict) -> None:
    with con:
        con.executemany(
            "INSERT OR REPLACE INTO daily VALUES (?, ?, ?)",
            [(kind, day, json.dumps(obj)) for day, obj in rows.items()],
        )


def load_daily(con, kind: str) -> list[tuple[str, object]]:
    rows = con.execute("SELECT date, json FROM daily WHERE kind = ? ORDER BY date", (kind,))
    return [(day, json.loads(raw)) for day, raw in rows]


def has_daily(con, kind: str, day: str) -> bool:
    return con.execute("SELECT 1 FROM daily WHERE kind = ? AND date = ?", (kind, day)).fetchone() is not None


def put_activity(con, activity: dict) -> None:
    with con:
        con.execute(
            "INSERT OR REPLACE INTO activities VALUES (?, ?, ?)",
            (activity["activityId"], activity.get("startTimeLocal"), json.dumps(activity)),
        )


def load_activities(con) -> list[dict]:
    return [json.loads(raw) for (raw,) in con.execute("SELECT json FROM activities ORDER BY start")]


def get_meta(con, key: str, default=None):
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(con, key: str, value) -> None:
    with con:
        con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))
