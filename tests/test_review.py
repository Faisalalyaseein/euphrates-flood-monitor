"""Review of a finished run on a made-up 100 x 100 pixel result: distances, decisions, approved numbers."""
import json

from osgeo import gdal, osr  # before geopandas

import geopandas as gpd
import numpy as np
from shapely.geometry import LineString, box

from engine import review
from engine import water as W

X0, Y0 = 300000.0, 3700000.0


def _tif(path, a):
    ds = gdal.GetDriverByName("GTiff").Create(str(path), a.shape[1], a.shape[0], 1, gdal.GDT_Byte)
    ds.SetGeoTransform((X0, 10, 0, Y0, 0, -10))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32638)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(a)
    ds = None


def _run(tmp_path):
    cls = np.full((100, 100), W.NON_WATER, np.uint8)
    base = np.zeros((100, 100), np.uint8)
    base[48:53, :] = 1                       # the river along row 50
    base[53:95, 20] = 1                      # a one-pixel canal hanging on it
    cls[base == 1] = W.BASELINE_WATER
    cls[44:48, 60:65] = W.NEW_INUNDATION     # 20 pixels next to the river
    cls[90:95, 21:25] = W.NEW_INUNDATION     # 20 pixels at the far end of the canal
    (tmp_path / "rasters").mkdir()
    (tmp_path / "report").mkdir()
    _tif(tmp_path / "rasters" / "change_classes_filled.tif", cls)
    _tif(tmp_path / "rasters" / "baseline_water.tif", base)
    route = tmp_path / "route.gpkg"
    gpd.GeoDataFrame(geometry=[LineString([(X0, Y0 - 505), (X0 + 1000, Y0 - 505)])], crs="EPSG:32638").to_file(
        route, layer="river_route", driver="GPKG")
    (tmp_path / "config.json").write_text(json.dumps({"route_path": str(route), "route_layer": "river_route"}), encoding="utf-8")
    s = {"title": "t", "subtitle": "s", "generated": "", "engine_version": "", "meta": [["a", "b"]], "kpis": [["a", "1"]] * 4,
         "read": ["x", "y"], "legend": [["مياه", "#1f78b4"]], "date_table_head": ["1", "2", "3", "4"], "date_table": [],
         "baseline_water_km2": 0.1, "chart_note": "", "accuracy_rows": [["a", "b"]], "accuracy_note": "", "top_head": ["a"],
         "top_rows": [], "notes": ["n"], "images": {}}
    (tmp_path / "report" / "summary.json").write_text(json.dumps(s), encoding="utf-8")
    return tmp_path


def test_patches_and_distance_from_the_river_not_the_canal(tmp_path):
    run = _run(tmp_path)
    assert review.prepare(run)["patches"] == 2
    g = gpd.read_file(run / "review" / "review.gpkg", layer="patches").sort_values("dist_m")
    assert list(g.area_m2) == [2000.0, 2000.0]
    near, far = g.dist_m.iloc[0], g.dist_m.iloc[1]
    assert near < 60 and far > review.FAR_M          # the canal does not bring the river to the far patch


def test_decisions_are_kept_and_counted(tmp_path):
    run = _run(tmp_path)
    review.prepare(run)
    f = run / "review" / "review.gpkg"
    g = gpd.read_file(f, layer="patches")
    g.loc[g.dist_m > review.FAR_M, ["status", "reason"]] = ["removed", "ظل"]
    drawn = g.iloc[[0]].copy()
    drawn["patch_id"], drawn["source"], drawn["status"], drawn["area_m2"] = 0, "manual", "kept", 0.0
    drawn["geometry"] = [box(X0 + 100, Y0 - 300, X0 + 200, Y0 - 200).buffer(0)]
    drawn["geometry"] = [review._multi(drawn.geometry.iloc[0])]
    import pandas as pd
    gpd.GeoDataFrame(pd.concat([g, drawn], ignore_index=True), crs=g.crs).to_file(f, layer="patches", driver="GPKG")
    assert review.prepare(run)["new"] is False       # a second open never overwrites the decisions
    out = review.approve(run, "مراجع")
    assert (out["auto_m2"], out["removed_m2"], out["added_m2"], out["approved_m2"]) == (4000.0, 2000.0, 10000.0, 12000.0)
    assert out["removed_n"] == 1 and out["added_n"] == 1 and out["reasons"] == {"ظل": 1}
    s = json.loads((run / "review" / "summary.json").read_text(encoding="utf-8"))
    assert "0.012" in s["kpis"][0][1] and (run / "review" / "map_flood.png").exists()
    assert out["far_kept_n"] == 0 and "قبل المراجعة" in s["chart_flag"] and s["generated"] == out["approved_at"]
    assert review.approve(run, "مراجع", far_m=10)["far_kept_n"] == 1     # a kept patch beyond the limit is said in the report
    a = gpd.read_file(run / "review" / "approved.gpkg", layer="approved_inundation")
    assert round(a.area.sum()) == 12000
    assert json.loads((run / "report" / "summary.json").read_text(encoding="utf-8"))["title"] == "t"   # the automatic report is untouched
