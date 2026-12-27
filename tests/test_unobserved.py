"""Sections with no clear image must be named in the report, not silently dropped from the totals."""
import pandas as pd

from engine import long_run, report_ar


def _tab(statuses, messages=None):
    rows = [{"segment_id": f"EUPH_{i * 10:03d}_{i * 10 + 10:03d}", "status": s, "start_chainage_km": i * 10.0,
             "end_chainage_km": i * 10.0 + 10, "actual_length_km": 10.0,
             "message": (messages or {}).get(i, "")} for i, s in enumerate(statuses)]
    rows.append({"segment_id": "CORRIDOR", "status": "ok", "start_chainage_km": 0.0, "end_chainage_km": 10.0 * len(statuses),
                 "actual_length_km": 10.0 * statuses.count("ok"), "message": ""})
    return pd.DataFrame(rows)


def test_nothing_to_say_when_all_observed():
    assert report_ar.unobserved(_tab(["ok", "ok"])) is None


def test_missed_sections_are_counted_and_joined():
    gap = report_ar.unobserved(_tab(["no_imagery", "no_imagery", "ok", "no_imagery"],
                                    {0: "event: cloud", 1: "event: cloud", 3: "baseline: cloud"}))
    assert (gap["n"], gap["n_all"], gap["km"], gap["total_km"]) == (3, 4, 30.0, 40.0)
    assert gap["spans"] == [[0.0, 20.0], [30.0, 40.0]]
    assert "فترة الغمر" in gap["reason"] and "فترة المقارنة" in gap["reason"]


def test_a_failed_part_keeps_its_sections():
    segs = {"EUPH_000_010": {"segment_id": "EUPH_000_010", "start_chainage_km": 0.0, "end_chainage_km": 10.0, "actual_length_km": 10.0, "geometry_quality": "ok"}}
    t = long_run.lost_rows(segs, ["EUPH_000_010"], "network down")
    assert list(t.status) == ["no_imagery"] and report_ar.unobserved(t)["km"] == 10.0
