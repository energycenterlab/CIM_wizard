"""value_at on inline (TVP) Dynamizer series: linear and step interpolation, yearly cycle."""

from datetime import datetime, timezone

from app.citydb.dynamizer import value_at


def series(interpolation):
    return {"interpolation": interpolation, "points": [
        {"time": "2026-01-01T00:00:00+01:00", "value": [0.0, 0.0, 0.0], "comment": "dark"},
        {"time": "2026-01-01T08:00:00+01:00", "value": [1.0, 1.0, 1.0], "comment": "day"},
        {"time": "2027-01-01T00:00:00+01:00", "value": [1.0, 1.0, 1.0], "comment": "day"},
    ]}


def test_linear_series_blends_between_points():
    v = value_at(series("Continuous"), datetime(2026, 1, 1, 3, 0, tzinfo=timezone.utc), None)  # 04:00 +01:00
    assert v["value"] == [0.5, 0.5, 0.5] and v["comment"] == "day"


def test_step_series_holds_the_last_value():
    v = value_at(series("ConstSucc"), datetime(2026, 1, 1, 6, 59, tzinfo=timezone.utc), None)  # 07:59 +01:00
    assert v["value"] == [0.0, 0.0, 0.0] and v["comment"] == "dark"
    v = value_at(series("ConstSucc"), datetime(2026, 1, 1, 7, 0, tzinfo=timezone.utc), None)   # 08:00 +01:00
    assert v["value"] == [1.0, 1.0, 1.0] and v["comment"] == "day"


def test_step_series_repeats_yearly():
    v = value_at(series("ConstSucc"), datetime(2028, 1, 1, 5, 0, tzinfo=timezone.utc), 1)
    assert v["comment"] == "dark"
