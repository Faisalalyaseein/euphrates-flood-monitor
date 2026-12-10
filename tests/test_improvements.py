"""Tests for the false-positive cleanup, stored reference, clear-date pick and the speed limits."""
from osgeo import gdal  # noqa: F401  must precede geopandas (PROJ DLL)
from datetime import date

import numpy as np
import pytest
from shapely.geometry import LineString, box

from engine import ancillary as A, pipeline as P, reference as REF, river as R, s2, water as W
from test_water import obs


# ---------------------------------------------------------------- terrain mask
def _grid(n=40, res=10.0):
    return s2.Grid(crs="EPSG:32638", x0=500000.0, y0=3700000.0, res=res, nx=n, ny=n)


def test_height_above_river_excludes_high_ground_only():
    g = _grid()
    route = LineString([(500000.0, 3700000.0 - 200.0), (500400.0, 3700000.0 - 200.0)])   # river across the middle row
    dem = np.full((g.ny, g.nx), 100.0, np.float32)
    dem[:, :] += 0.0
    dem[:5, :] = 150.0                                                                      # a plateau 50 m above the river
    out = A.height_above_river(dem, g, route, A.MaskConfig(sample_step_m=50.0))
    assert out is not None
    hand, dist = out
    assert hand[:5].min() > 40 and abs(float(np.median(hand[20:]))) < 1.0


def test_slope_degrees_flat_and_steep():
    flat = np.full((10, 10), 50.0, np.float32)
    assert float(A.slope_degrees(flat, 30.0).max()) < 0.01
    ramp = np.tile(np.arange(10, dtype=np.float32) * 30.0, (10, 1))                         # 30 m per 30 m = 45 degrees
    assert 40 < float(A.slope_degrees(ramp, 30.0)[5, 5]) < 50


# ---------------------------------------------------------------- cleaning
def test_clean_removes_isolated_speck_keeps_river_attached_flood():
    n = 60
    bw = np.zeros((n, n), bool); bw[:, 10:20] = True                # river in the baseline
    bv = np.ones((n, n), bool)
    ew = bw.copy()
    ew[:, 20:28] = True                                              # flood attached to the river: kept
    ew[50:52, 50:52] = True                                          # 4 px speck far from the river: removed
    cfg = W.CleanConfig()
    out, st = W.clean_event_water(bw, bv, ew, bv, 10.0, cfg)
    assert out[:, 20:28].all() and not out[50:52, 50:52].any()
    assert st["new_px_rejected"] == 4


def test_clean_restores_tiny_recession_holes():
    n = 40
    bw = np.zeros((n, n), bool); bw[:, 10:30] = True
    bv = np.ones((n, n), bool)
    ew = bw.copy(); ew[20, 20] = False                               # one dry pixel inside the river
    out, st = W.clean_event_water(bw, bv, ew, bv, 10.0, W.CleanConfig())
    assert out[20, 20] and st["recession_px_restored"] == 1


def test_relaxed_water_only_next_to_ordinary_water():
    # a dark, turbid-like pixel block far from any ordinary water must not become water
    n = 40
    wm = np.zeros((n, n), bool); wm[:, :5] = True                    # ordinary water at the left edge
    o = obs(date(2026, 10, 14), wm)
    far = (slice(30, 34), slice(30, 34))
    for b, v in (("B03", 0.06), ("B08", 0.05), ("B11", 0.05), ("B12", 0.05)):
        o.refl[b][far] = v                                           # NDWI about 0.09... make it slightly negative
    o.refl["B03"][far] = 0.045                                       # NDWI = (0.045-0.05)/(0.095) < 0 but > -0.10, dark in SWIR
    res = W.classify_period([o], W.WaterConfig(), clean=W.CleanConfig())[0]
    assert res.water[:, :5].all() and not res.water[far].any()


def test_apply_exclusion_marks_unobserved_not_land():
    wm = np.zeros((10, 10), bool); wm[:, :5] = True
    ow = W.classify_period([obs(date(2026, 10, 14), wm)], W.WaterConfig())
    ex = np.zeros((10, 10), bool); ex[:, 3:7] = True
    W.apply_exclusion(ow, ex)
    assert not ow[0].valid[:, 3:7].any() and not ow[0].water[:, 3:7].any() and ow[0].water[:, :3].all()


# ---------------------------------------------------------------- clear-date pick
def test_pick_clear_scenes_takes_cleanest_then_fills_gap(monkeypatch, tmp_path):
    region = box(500000, 3699600, 500400, 3700000)
    mk = lambda i, d: s2.Scene(None, i, d, "", "T", "S2A", 0.0, "05.09", 100.0)
    scenes = [mk("a", date(2026, 10, 12)), mk("b", date(2026, 10, 14)), mk("c", date(2026, 10, 17))]
    g = s2.Grid.from_geom(region, "EPSG:32638", 20.0)

    def fake_read(sc, band, grid, cache, cfg, cancel=None):
        scl = np.full((grid.ny, grid.nx), 4, np.uint8)              # vegetation = clear
        h = grid.nx // 2
        if sc.id == "a":
            scl[:, h:] = 9                                           # right half cloud
        if sc.id == "b":
            scl[:, :] = 9; scl[:, :h] = 4                            # left half clear only ... (right cloud)
        if sc.id == "c":
            scl[:, :h] = 9                                           # left half cloud (right clear)
        return scl
    monkeypatch.setattr(s2, "read_band", fake_read)
    chosen, rows, note = s2.pick_clear_scenes(scenes, region, "EPSG:32638", tmp_path, target_clear_pct=90.0, max_dates=3)
    ids = {sc.id for sc in chosen}
    assert len(ids) == 2 and "c" in ids and (ids & {"a", "b"})      # two dates together cover the section
    assert sum(r["chosen"] for r in rows) == 2


def test_pick_clear_scenes_single_clean_date_is_enough(monkeypatch, tmp_path):
    region = box(500000, 3699600, 500400, 3700000)
    mk = lambda i, d: s2.Scene(None, i, d, "", "T", "S2A", 0.0, "05.09", 100.0)
    scenes = [mk("a", date(2026, 10, 12)), mk("b", date(2026, 10, 14))]
    monkeypatch.setattr(s2, "read_band", lambda sc, band, grid, cache, cfg, cancel=None:
                        np.full((grid.ny, grid.nx), 4 if sc.id == "b" else 9, np.uint8))
    chosen, rows, _ = s2.pick_clear_scenes(scenes, region, "EPSG:32638", tmp_path)
    assert [sc.id for sc in chosen] == ["b"]


# ---------------------------------------------------------------- limits
def test_event_window_longer_than_31_days_is_refused():
    cfg = P.AnalysisConfig(event=("2026-09-01", "2026-10-15"))
    with pytest.raises(s2.DateRangeError):
        P.run_analysis(cfg)


def test_stretch_limit_message_and_allow_long():
    import pandas as pd
    sel = pd.DataFrame({"actual_length_km": [10.0] * 6})
    cfg = P.AnalysisConfig()
    with pytest.raises(R.RouteError) as e:
        P.check_limits(cfg, sel, date(2026, 10, 10), date(2026, 10, 20))
    assert "40" in str(e.value) and "long-stretch" in str(e.value)
    cfg.allow_long = True
    P.check_limits(cfg, sel, date(2026, 10, 10), date(2026, 10, 20))
    P.check_limits(P.AnalysisConfig(), pd.DataFrame({"actual_length_km": [10.0] * 4}), date(2026, 10, 10), date(2026, 10, 20))


# ---------------------------------------------------------------- stored reference
def test_reference_window_and_compatibility(tmp_path):
    g = _grid(30)
    arr = np.full((g.ny, g.nx), 255, np.uint8); arr[:, :10] = 1; arr[:, 10:20] = 0
    s2.write_geotiff(tmp_path / REF.FILE_TIF, arr, g, nodata=255)
    cfg = P.AnalysisConfig(buffer_m=1000.0)
    meta = {"dates": ["2026-08-28"], "buffer_m": 2000.0, "settings": REF.settings_fingerprint(cfg)}
    import json
    (tmp_path / REF.FILE_JSON).write_text(json.dumps(meta), encoding="utf-8")
    ref = REF.Reference(tmp_path)
    sub = s2.Grid(crs=g.crs, x0=g.x0 + 50, y0=g.y0 - 50, res=10.0, nx=20, ny=20)
    w, v = ref.window(sub)
    assert w[:, :5].all() and not w[:, 5:].any() and v[:, :15].all() and not v[:, 15:].any()
    assert ref.compatible(cfg, "x")[0]
    wide = P.AnalysisConfig(buffer_m=3000.0)
    assert not ref.compatible(wide, "x")[0]
    other = P.AnalysisConfig(buffer_m=1000.0, water=W.WaterConfig(ndwi_thr=0.2))
    assert not ref.compatible(other, "x")[0]


def test_polygon_baseline_window(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from engine import s2
    from engine.reference import PolygonBaseline
    f = tmp_path / "b.gpkg"
    gpd.GeoDataFrame({"a": [1]}, geometry=[box(300000, 3700000, 300100, 3700100)], crs="EPSG:32638").to_file(f, layer="b", driver="GPKG")
    pb = PolygonBaseline(f, "b")
    grid = s2.Grid("EPSG:32638", 300000.0, 3700200.0, 10.0, 20, 20)
    w, v = pb.window(grid)
    assert v.all() and w.sum() == 100 and w[10:, :10].all()


def test_extras_accuracy_and_validation(tmp_path):
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import box
    from engine import pipeline as P, s2, water as W
    grid = s2.Grid("EPSG:32638", 300000.0, 3700200.0, 10.0, 20, 20)
    cf = np.full((20, 20), W.NON_WATER, np.uint8)
    cf[5:10, 5:10] = W.NEW_INUNDATION                      # 25 px = 2,500 m2
    f = tmp_path / "v.gpkg"
    gpd.GeoDataFrame({"a": [1]}, geometry=[box(300050, 3700100, 300100, 3700150)], crs="EPSG:32638").to_file(f, layer="v", driver="GPKG")
    cfg = P.AnalysisConfig(validation_path=str(f), validation_layer="v")
    tab = pd.DataFrame([{"segment_id": "CORRIDOR", "newly_inundated_confident_area_km2_filled": 0.0025, "valid_coverage_pct_filled": 100.0, "excluded_pct": 0.0}])
    sel = pd.DataFrame({"segment_id": ["A"], "actual_length_km": [1.0]})
    ex = P._extras(cfg, {"cls_filled": cf}, grid, tab, {"2026-10-14": {"new": 25, "rec": 0, "water": 30, "valid": 400, "comp": 400, "sections": 1}},
                   {"analysis": 400, "baseline_water": 10}, None, "EPSG:32638", 1e-4, sel, {})
    assert abs(ex["accuracy"]["new_km2"] - 0.0025) < 1e-9
    assert ex["accuracy"]["boundary_uncertainty_km2"] > 0                      # 20 boundary edges x 10 m x 5 m
    assert abs(ex["accuracy"]["boundary_uncertainty_km2"] - 20 * 50 / 1e6) < 1e-9
    assert ex["validation"]["precision"] == 1.0 and ex["validation"]["recall"] == 1.0
    assert ex["by_date"][0]["observed_pct"] == 100.0


def test_flood_patches_far_from_the_river_are_removed_even_when_big():
    """A new patch that is not connected to the river and lies more than 100 m from its water goes, however big;
    a patch next to the river stays; a big pond that is not the river does not count as river water."""
    n = 100
    bw = np.zeros((n, n), bool); bw[45:55, :] = True                    # the river (a strip across the grid)
    bv = np.ones((n, n), bool); ev = bv.copy()
    ew = bw.copy()
    ew[56:62, 40:46] = True                                             # A: next to the river -> kept
    ew[80:95, 40:55] = True                                             # B: 15 x 15 px (2.25 ha), 250 m away -> removed
    ew[0:30, 0:30] = True                                               # C: a pond (9 ha), 160 m from the river -> removed
    ew[31:37, 0:6] = True                                               # D: 90 m from the river, not connected -> kept (within 100 m)
    seed = np.zeros((n, n), bool); seed[49:51, :] = True                # pixels near the river line
    out, st = W.clean_event_water(bw, bv, ew, ev, 10.0, W.CleanConfig(), seed)
    new = out & ~bw
    assert new[56:62, 40:46].all()
    assert not new[80:95, 40:55].any() and not new[0:30, 0:30].any()
    assert new[31:37, 0:6].all()
    assert st["new_patches_rejected"] >= 2


def test_dark_river_water_connected_to_the_river_line_is_kept():
    """Very dark clear water has water index 0 (below the floor of both bands) and only passes the relaxed rule. With no ordinary water
    nearby it used to vanish; water connected to the river line is now kept, a dark patch away from the river still goes."""
    n = 60
    R = lambda v: np.full((n, n), v, np.float32)
    refl = {"B02": R(0.04), "B03": R(0.0001), "B04": R(0.05), "B08": R(0.0001), "B11": R(0.01), "B12": R(0.01)}   # everything dark
    refl["B03"][:, :] = 0.08; refl["B04"][:, :] = 0.09; refl["B08"][:, :] = 0.25; refl["B11"][:, :] = 0.2; refl["B12"][:, :] = 0.15  # land
    for r_, c_ in ((slice(25, 35), slice(0, 60)), (slice(2, 10), slice(2, 10))):                  # the river, and a dark patch far from it
        for b in ("B03", "B08", "B04", "B02"):
            refl[b][r_, c_] = 0.0001
        refl["B11"][r_, c_] = 0.01; refl["B12"][r_, c_] = 0.01
    valid = np.ones((n, n), bool)
    o = s2.DateObservation(date(2026, 8, 5), ["s"], refl, valid, ~valid)
    seed = np.zeros((n, n), bool); seed[28:32, :] = True
    plain = W.classify_period([o], W.WaterConfig(), clean=W.CleanConfig(), res=10.0)[0]
    linked = W.classify_period([o], W.WaterConfig(), clean=W.CleanConfig(), res=10.0, seed=seed)[0]
    assert not plain.water[25:35, :].any()                       # old behaviour: no ordinary water anywhere, so the river disappeared
    assert linked.water[25:35, :].all()                          # now kept
    assert not linked.water[2:10, 2:10].any()                    # the far dark patch is not connected to the river line
