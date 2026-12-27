"""The arithmetic of the printed maps (the layout itself needs a QGIS window and is checked by eye)."""
import importlib.util
import math
from pathlib import Path

from shapely.geometry import box

_spec = importlib.util.spec_from_file_location(
    "map_math", Path(__file__).resolve().parents[1] / "qgis_plugin" / "euphrates_flood_monitor" / "map_math.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)


def test_scale_and_grid_rounding():
    assert M.nice_scale(27000) == 30000 and M.nice_scale(75000) == 75000
    assert M.nice_step(14000) == 5000 and M.nice_step(900) == 200


def test_strip_rows_cover_the_stretch():
    assert M.strip_rows(30) == [(0.0, 30.0)]
    assert len(M.strip_rows(70)) == 1 and len(M.strip_rows(100)) == 2 and len(M.strip_rows(186)) == 3
    assert len(M.strip_rows(900)) == 3                      # never more than three rows
    rows = M.strip_rows(186)
    assert rows[0][0] == 0 and math.isclose(rows[-1][1], 186) and math.isclose(rows[0][1], rows[1][0])


def test_strip_frame_puts_the_start_on_the_right():
    for end in ((10000, 0), (0, -10000), (-7000, 7000), (3000, 9000)):
        coords = [(500000, 3700000), (500000 + end[0], 3700000 + end[1])]
        rotation, centre, scale = M.strip_frame(coords, 400, 60)
        c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
        dx, dy = end
        assert dx * c + dy * s < 0 and abs(-dx * s + dy * c) < 1e-6          # on screen: pointing left, level
        assert math.isclose(centre[0], 500000 + end[0] / 2) and math.isclose(centre[1], 3700000 + end[1] / 2)
        assert math.isclose(scale, 1.08 * math.hypot(*end) / 0.4)


def test_spots_join_neighbours_and_rank_by_area():
    near_a, near_b, far = box(0, 0, 20, 20), box(100, 0, 140, 40), box(5000, 0, 5030, 30)
    found = M.spots([far, near_a, near_b], join_m=300)
    assert [round(s["area_m2"]) for s in found] == [2000, 900] and found[0]["patches"] == 2
    assert M.spots([]) == []


def test_missed_ranges_join_neighbouring_sections():
    rows = [{"segment_id": f"s{i}", "status": st, "start_chainage_km": i * 10, "end_chainage_km": i * 10 + 10}
            for i, st in enumerate(["ok", "no_imagery", "no_imagery", "ok", "no_imagery"])]
    rows.append({"segment_id": "CORRIDOR", "status": "partial", "start_chainage_km": 0, "end_chainage_km": 50})
    assert M.missed_ranges(rows) == [(10.0, 30.0), (40.0, 50.0)]


def test_close_numbers_are_lifted_apart():
    assert M.marker_tiers([(0, 0), (50, 0), (60, 10), (5000, 0)], 100) == [0, 1, 2, 0]
    assert M.marker_tiers([(0, 0), (0, 0)], 0) == [0, 0]          # no distance given: nothing moves
