"""Helpers shared by app.py, wrapped/ and scripts/ (app.py itself is not importable: it starts Streamlit)."""


def g(d, *path, default=None):
    """Walk a path into raw Garmin JSON; `default` if any step is missing."""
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
