from datetime import date

import numpy as np
import pytest
from shapely.geometry import box

from engine import s2, water as W


def refl(water_px, shape=(6, 6)):
    """Synthetic reflectance: water where mask True (green > nir, green > swir), land elsewhere."""
    w = np.asarray(water_px)
    r = {}
    r["B02"] = np.where(w, 0.06, 0.15).astype(np.float32)
    r["B03"] = np.where(w, 0.08, 0.20).astype(np.float32)
    r["B04"] = np.where(w, 0.06, 0.25).astype(np.float32)
    r["B08"] = np.where(w, 0.03, 0.35).astype(np.float32)
    r["B11"] = np.where(w, 0.02, 0.40).astype(np.float32)
    r["B12"] = np.where(w, 0.01, 0.35).astype(np.float32)
    return r


def obs(d, water_px, valid=None):
    water_px = np.asarray(water_px)
    valid = np.ones(water_px.shape, bool) if valid is None else np.asarray(valid)
    r = refl(water_px)
    for b in r:
        r[b] = np.where(valid, r[b], np.nan).astype(np.float32)
    return s2.DateObservation(d, [f"s{d}"], r, valid, ~valid)


def left_half(n=6):
    m = np.zeros((n, n), bool); m[:, : n // 2] = True
    return m


@pytest.mark.parametrize("m", W.METHODS)
def test_all_methods_find_synthetic_water_and_not_land(m):
    wm = left_half()
    w, _ = W.classify_obs(refl(wm), method=m)
    assert (w == wm).all()


def test_nan_is_never_water():
    o = obs(date(2026, 1, 1), left_half(), valid=np.ones((6, 6), bool))
    o.refl["B03"][0, 0] = np.nan
    w, _ = W.classify_obs(o.refl)
    assert not w[0, 0]


def test_missing_band_raises():
    r = refl(left_half()); del r["B11"]
    with pytest.raises(ValueError):
        W.classify_obs(r, method="mndwi")


def test_change_classes_never_calls_unobserved_dry_or_new():
    bw = np.array([[1, 1, 0, 0, 0]], bool); bv = np.array([[1, 1, 1, 1, 0]], bool)
    ew = np.array([[1, 0, 1, 0, 1]], bool); ev = np.array([[1, 1, 1, 0, 1]], bool)
    c = W.change_classes(bw, bv, ew, ev)
    assert list(c[0]) == [W.BASELINE_WATER, W.RECESSION, W.NEW_INUNDATION, W.UNOBSERVED, W.UNOBSERVED]
    # pixel 3: event unobserved though baseline dry -> not non-water; pixel 4: baseline unobserved but event water -> not new


def test_class_areas_conserve_region_area():
    rng = np.random.default_rng(1)
    bw, ew = rng.random((50, 50)) > .7, rng.random((50, 50)) > .6
    bv, ev = rng.random((50, 50)) > .1, rng.random((50, 50)) > .2
    c = W.change_classes(bw, bv, ew, ev)
    mask = np.ones((50, 50), bool)
    st = W.change_stats(c, bw, bv, ew, ev, mask, 10.0)
    total = sum(int((c == k).sum()) for k in range(5))
    assert total == 2500
    assert st["new_inundation"]["m2"] == int((c == 3).sum()) * 100
    assert st["new_inundation"]["dunam"] == pytest.approx(st["new_inundation"]["m2"] / 2500)
    assert st["net_change"]["m2"] == pytest.approx(st["event_water_on_comparable_px"]["m2"] - st["baseline_water_on_comparable_px"]["m2"])
    assert 0 < st["valid_comparison_pct"] < 100


def test_baseline_frequency_and_unobserved():
    a = left_half(); b = np.zeros((6, 6), bool); c = left_half()
    v = np.ones((6, 6), bool); vb = v.copy(); vb[:, 0] = False       # col 0 unobserved on date b
    ow = W.classify_period([obs(date(2026, 8, 1), a), obs(date(2026, 8, 2), b, vb), obs(date(2026, 8, 3), c)])
    bw, bv, freq, n = W.baseline_water(ow)
    assert bw[:, :3].all() and not bw[:, 3:].any()
    assert n[0, 0] == 2 and n[0, 5] == 3
    assert freq[3, 1] == pytest.approx(2 / 3)


def test_best_and_max_observed():
    cloudy = np.ones((6, 6), bool); cloudy[:, :4] = False        # only 2 columns valid
    o1 = obs(date(2026, 10, 12), left_half(), valid=cloudy)
    o2 = obs(date(2026, 10, 17), left_half())
    o3 = obs(date(2026, 10, 19), np.ones((6, 6), bool), valid=np.pad(np.ones((1, 6), bool), ((0, 5), (0, 0))))
    ow = W.classify_period([o1, o2, o3])
    best, cov = W.best_observed(ow, np.ones((6, 6), bool))
    assert best.obs_date == date(2026, 10, 17) and cov == 100.0
    mw, mv, nvalid = W.max_observed(ow)
    assert mw[0].all() and mv.all()                  # row 0 water in 19 Oct only; max-observed includes it
    assert not best.water[0].all()


def test_edge_flag():
    m = np.ones((40, 40), bool)
    g = s2.Grid("EPSG:32638", 0, 400, 10.0, 40, 40)
    ring = W.edge_ring(m, g, 30.0)
    assert ring.sum() == 40 * 40 - 34 * 34
    inner_water = np.zeros((40, 40), bool); inner_water[15:25, 15:25] = True
    assert not W.edge_flag(inner_water, m, ring)["possible_underestimation"]
    edge_water = inner_water.copy(); edge_water[:, :3] = True
    assert W.edge_flag(edge_water, m, ring)["possible_underestimation"]


def test_small_patch_removal_off_by_default_and_works():
    m = np.zeros((10, 10), bool); m[1, 1] = True; m[5:8, 5:8] = True
    assert W.remove_small_patches(m, 0).sum() == 10
    assert W.remove_small_patches(m, 3).sum() == 9


def test_compare_methods_reports_all_and_iou():
    o = [obs(date(2026, 8, 1), left_half())]
    res = W.compare_methods(o, np.ones((6, 6), bool), 10.0)
    assert res["mndwi"]["water_km2"] == pytest.approx(18 * 100 / 1e6)
    assert all(v == 1.0 for v in res["iou"].values())


def test_vectorize_area_matches_mask():
    g = s2.Grid("EPSG:32638", 500000, 3700000, 10.0, 20, 20)
    m = np.zeros((20, 20), bool); m[2:7, 3:9] = True; m[12:14, 12:14] = True
    gdf = W.vectorize(m, g)
    assert gdf.area.sum() == pytest.approx(m.sum() * 100)
    assert len(gdf) == 2


def test_dark_floor_pixels_are_water_candidates_and_switchable():
    r = refl(np.zeros((4, 4), bool))                     # all land
    for b in ("B02", "B03", "B04", "B08"):
        r[b][0, 0] = -0.0999                              # DN at the floor in green and NIR (clear deep water)
    w, near = W.classify_obs(r)
    assert w[0, 0] and near[0, 0] and w.sum() == 1       # NDWI alone would give exactly 0 -> land
    w2, _ = W.classify_obs(r, cfg=W.WaterConfig(dark_floor_water=False))
    assert not w2.any()
    r["B03"][1, 1] = np.nan; r["B08"][1, 1] = np.nan     # unobserved is never water
    assert not W.classify_obs(r)[0][1, 1]


def test_turbid_method_keeps_turbid_water_and_rejects_dark_land():
    r = {b: np.full((1, 4), v, np.float32) for b, v in
         {"B02": 0.04, "B03": 0.2, "B04": 0.2, "B08": 0.35, "B11": 0.4, "B12": 0.35}.items()}          # all bright sand
    # pixel 0: sediment-laden water (NIR slightly above green, dark in NIR and both SWIR)
    for b, v in {"B03": 0.045, "B04": 0.04, "B08": 0.050, "B11": 0.065, "B12": 0.055}.items():
        r[b][0, 0] = v
    # pixel 1: clear water (NIR below green)
    for b, v in {"B03": 0.08, "B04": 0.06, "B08": 0.03, "B11": 0.02, "B12": 0.01}.items():
        r[b][0, 1] = v
    # pixel 2: dark vegetation or shadow: NIR well above green, so NDWI is far below the lower limit
    for b, v in {"B03": 0.05, "B04": 0.04, "B08": 0.09, "B11": 0.08, "B12": 0.06}.items():
        r[b][0, 2] = v
    w, near = W.classify_obs(r, method="turbid")
    assert list(w[0]) == [True, True, False, False]
    assert near[0, 0] and not near[0, 1]                      # the relaxed-only pixel is flagged uncertain, clear water is not
    assert not W.classify_obs(r, method="ndwi")[0][0, 0]      # plain NDWI misses the turbid pixel
    assert W.WaterConfig().method == "turbid"


def test_ndwi_is_stable_for_slightly_negative_reflectance():
    r = {"B03": np.array([-0.0999, 0.01], np.float32), "B08": np.array([-0.0999, 0.005], np.float32)}
    nd = W.ndwi(r)
    assert nd[0] == 0 and nd[1] > 0                           # floored at 0.0001: no sign flip from negative denominators


def test_fill_gaps_fills_cloud_from_nearest_dates_and_keeps_unobserved():
    d = lambda n: date(2026, 10, n)
    best_valid = np.ones((1, 6), bool); best_valid[0, 2:] = False                  # 4 pixels clouded on the best date (17 Oct)
    o17 = obs(d(17), np.zeros((1, 6), bool), valid=best_valid)                     # all dry on the best date
    v14 = np.zeros((1, 6), bool); v14[0, 2:4] = True                               # 14 Oct sees pixels 2 and 3 (water there)
    o14 = obs(d(14), np.ones((1, 6), bool), valid=v14)
    v12 = np.zeros((1, 6), bool); v12[0, 3:5] = True                               # 12 Oct sees pixels 3 and 4
    o12 = obs(d(12), np.zeros((1, 6), bool), valid=v12)
    ow = W.classify_period([o17, o14, o12])
    best = [o for o in ow if o.obs_date == d(17)][0]
    water, valid, src, dates = W.fill_gaps(ow, best)
    assert dates == [d(17), d(14), d(12)]                                          # nearest in time first
    assert list(valid[0]) == [True, True, True, True, True, False]                 # pixel 5 stays unobserved
    assert list(src[0]) == [0, 0, 1, 1, 2, 255]                                    # pixel 3 comes from 14 Oct, not 12 Oct
    assert list(water[0]) == [False, False, True, True, False, False]
    assert not best.valid[0, 2] and best.water.sum() == 0                          # the best date itself is not modified
