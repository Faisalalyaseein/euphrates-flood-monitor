from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import box

from engine import s2

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- dates

def test_dates_ok_future_and_invalid():
    t = date(2026, 10, 20)
    assert s2.check_dates(date(2026, 8, 1), date(2026, 8, 31), t)["status"] == "ok"
    assert s2.check_dates(date(2026, 10, 10), date(2026, 10, 25), t)["status"] == "partly_future"
    f = s2.check_dates(date(2026, 11, 1), date(2026, 11, 10), t)
    assert f["status"] == "future" and "not available" in f["message"]
    with pytest.raises(s2.DateRangeError):
        s2.check_dates(date(2026, 8, 31), date(2026, 8, 1), t)


def test_future_search_returns_nothing_without_network():
    scenes, info = s2.search_scenes(box(0, 0, 1000, 1000), "EPSG:32638", date(2099, 1, 1), date(2099, 1, 5),
                                    catalog=object())  # catalog must not be touched
    assert scenes == [] and info["status"] == "future"


def test_save_run_config(tmp_path):
    p = s2.save_run_config(tmp_path / "c.json", {"baseline": ["2099-01-01", "2099-01-05"]})
    import json
    assert json.loads(p.read_text())["status"] == "saved_for_later_execution"


# ---------------------------------------------------------------- grid / io

def test_grid_snaps_outward_to_resolution():
    g = s2.Grid.from_geom(box(100003, 3700004, 100207, 3700111), "EPSG:32638", 10)
    minx, miny, maxx, maxy = g.bounds
    assert minx == 100000 and maxx == 100210 and miny == 3700000 and maxy == 3700120
    assert (g.nx, g.ny) == (21, 12) and minx % 10 == 0


def test_polygon_mask_area_and_geotiff_roundtrip(tmp_path):
    poly = box(100000, 3700000, 100500, 3700300)
    g = s2.Grid.from_geom(poly, "EPSG:32638", 10)
    m = s2.polygon_mask(poly, g)
    assert m.sum() == 50 * 30
    p = s2.write_geotiff(tmp_path / "a.tif", m.astype(np.uint8), g, nodata=0)
    from osgeo import gdal
    ds = gdal.Open(str(p))
    assert ds.GetGeoTransform() == g.transform and "32638" in ds.GetProjection()
    assert (ds.GetRasterBand(1).ReadAsArray() == m).all()


# ---------------------------------------------------------------- preprocessing logic

def test_parse_radiometry():
    xml = ('<BOA_QUANTIFICATION_VALUE unit="none">10000</BOA_QUANTIFICATION_VALUE>'
           + "".join(f'<BOA_ADD_OFFSET band_id="{i}">-1000</BOA_ADD_OFFSET>' for i in range(13)))
    p = s2.parse_radiometry(xml)
    assert p["quantification"] == 10000 and p["offset_dn"]["B03"] == -1000 and p["offset_dn"]["B12"] == -1000
    with pytest.raises(s2.ImageryError):
        s2.parse_radiometry("<x/>", "S2X")


def test_scl_masks_default_and_improved():
    scl = np.full((20, 20), 4, np.uint8)
    scl[10, 10] = 9      # cloud
    scl[2, 2] = 0        # no data
    scl[15, 15] = 11     # snow
    bad, cloudy, nodata = s2.scl_masks(scl)
    assert bad[10, 10] and bad[2, 2] and not bad[15, 15] and nodata[2, 2] and not bad[10, 11]
    bad2, _, _ = s2.scl_masks(scl, s2.CloudMaskConfig(improved=True, dilate_px=2))
    assert bad2[10, 12] and bad2[8, 8] and not bad2[10, 14]
    bad3, _, _ = s2.scl_masks(scl, s2.CloudMaskConfig(snow_invalid=True))
    assert bad3[15, 15]


def _sd(sid, d, cloud, refl_val, valid):
    sc = SimpleNamespace(id=sid, obs_date=d, cloud_pct=cloud)
    r = np.where(valid, refl_val, np.nan).astype(np.float32)
    return s2.SceneData(sc, {"B03": r}, np.zeros(valid.shape, np.uint8), valid, ~valid, np.zeros(valid.shape, bool))


def test_mosaic_same_day_tiles_count_once_and_fill_gaps():
    v1 = np.zeros((4, 4), bool); v1[:, :2] = True
    v2 = np.zeros((4, 4), bool); v2[:, 1:] = True
    obs = s2.mosaic_by_date([_sd("a", date(2026, 10, 17), 5, 0.1, v1), _sd("b", date(2026, 10, 17), 1, 0.2, v2)])
    assert len(obs) == 1 and obs[0].valid.all()
    assert obs[0].refl["B03"][0, 0] == pytest.approx(0.1)
    assert obs[0].refl["B03"][0, 1] == pytest.approx(0.2)   # lower-cloud tile "b" wins where both are valid


def test_composite_median_count_and_unobserved_stays_nan():
    allv = np.ones((3, 3), bool)
    part = allv.copy(); part[0, 0] = False
    none = np.zeros((3, 3), bool)
    o = s2.mosaic_by_date([_sd("a", date(2026, 8, 1), 0, 0.10, allv), _sd("b", date(2026, 8, 2), 0, 0.30, part),
                           _sd("c", date(2026, 8, 3), 0, 0.50, allv)])
    c = s2.composite(o, ["B03"])
    assert c.count[1, 1] == 3 and c.count[0, 0] == 2
    assert c.refl["B03"][1, 1] == pytest.approx(0.30)
    assert c.refl["B03"][0, 0] == pytest.approx(0.30)       # median of 0.1 and 0.5
    o2 = s2.mosaic_by_date([_sd("a", date(2026, 8, 1), 0, 0.1, none)])
    c2 = s2.composite(o2, ["B03"])
    assert c2.count.max() == 0 and np.isnan(c2.refl["B03"]).all()   # never turned into land/zero


def test_valid_coverage_pct():
    reg = np.zeros((4, 4), bool); reg[:2] = True
    val = np.zeros((4, 4), bool); val[0] = True; val[3] = True
    assert s2.valid_coverage_pct(val, reg) == 50.0


# ---------------------------------------------------------------- real data (network)

REAL = ROOT / "outputs" / "sections_2000m.gpkg"


@pytest.mark.network
@pytest.mark.skipif(not REAL.exists(), reason="Phase 1 output missing")
def test_real_small_area_event_and_baseline(tmp_path):
    import geopandas as gpd
    poly = gpd.read_file(REAL, layer="sections_polygon")
    c = poly[poly.segment_id == "EUPH_000_010"].geometry.iloc[0].centroid
    region = box(c.x - 1000, c.y - 1000, c.x + 1000, c.y + 1000)
    cache = ROOT / "cache"
    try:
        base = s2.build_period("baseline", region, "EPSG:32638", date(2026, 8, 10), date(2026, 8, 20), cache)
        ev = s2.build_period("event", region, "EPSG:32638", date(2026, 10, 10), date(2026, 10, 20), cache,
                             cm=s2.CloudMaskConfig(improved=True))
    except s2.ImageryError as e:
        pytest.skip(f"network/service problem: {e}")
    for r in (base, ev):
        assert r.composite is not None, r.messages
        assert r.composite.count.max() >= 1
        assert -0.1 <= np.nanmin(r.composite.refl["B03"]) and np.nanmax(r.composite.refl["B03"]) < 1.5
        files = s2.save_period(r, ROOT / "outputs" / "phase2_test")
        assert Path(files["truecolor"]).exists() and Path(files["count"]).exists()
