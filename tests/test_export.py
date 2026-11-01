from scripts.export import km_splits, mmss, strip_location


def test_mmss():
    assert mmss(250) == "04:10"
    assert mmss(59.6) == "01:00"
    assert mmss(None) == ""


def test_strip_location():
    assert strip_location("Musterstadt Laufen", "Musterstadt") == "Laufen"
    assert strip_location("Padel", "Beispielort") == "Padel"
    assert strip_location("Laufen", None) == "Laufen"


def test_km_splits_with_pause_gap():
    # 4 m/s for 2.5 km, one record per second, a 60 s pause (no movement) at 1.2 km
    recs, t = [], 0.0
    for m in range(0, 2501, 4):
        rec = {"t": t, "km": m / 1000, "hr": 150, "cad": 170, "alt": 100 + (m % 8 == 0)}
        recs.append(rec)
        if m == 1200:  # paused: next record comes 60 s later at the same position
            t += 60
            recs.append({**rec, "t": t})
        t += 1
    splits = km_splits(recs)
    assert [s["split_nr"] for s in splits] == [1, 2, 3]
    assert [s["distanz_km"] for s in splits] == [1.0, 1.0, 0.5]
    assert [s["pace_min_km"] for s in splits] == ["04:10", "04:10", "04:10"]
    assert splits[0]["puls_avg"] == 150 and splits[0]["kadenz_avg"] == 170
    assert splits[0]["hoehenmeter"] == 125  # +1 m every 8 m


def test_km_splits_empty():
    assert km_splits([]) == []
