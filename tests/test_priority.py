"""The levels of the places of new inundation: the rules, the grouping, and a whole small result."""
import csv
import json

import geopandas as gpd
import numpy as np
from osgeo import gdal, osr
from shapely.geometry import LineString, Point, box

from engine import priority as P

RULES = P.DEFAULT_RULES


def site(**kw):
    base = {"area_dunam": 2.0, "farm_dunam": 0.0, "builtup_m": None, "dates_wet": 2, "river_m": 50, "assets": []}
    return base | kw


def test_levels_and_their_reasons():
    assert P.judge(site(), RULES)["level"] == "low"
    big = P.judge(site(area_dunam=60), RULES)
    assert big["level"] == "high" and "60 دونم" in big["reasons"][0]
    assert P.judge(site(builtup_m=80), RULES)["level"] == "high"
    assert P.judge(site(builtup_m=80, area_dunam=0.4), RULES)["level"] == "medium"      # a speck near a house is not "high"
    assert P.judge(site(builtup_m=250), RULES)["level"] == "medium"
    assert P.judge(site(farm_dunam=25), RULES)["level"] == "high"
    assert P.judge(site(area_dunam=6, dates_wet=3), RULES)["level"] == "medium"
    near = P.judge(site(assets=[{"name": "مضخة", "m": 40}]), RULES)
    assert near["level"] == "high" and "مضخة" in near["reasons"][0]


def test_confidence_is_separate_from_level():
    weak = P.judge(site(area_dunam=60, dates_wet=1, river_m=800), RULES, radar=True)
    assert weak["level"] == "high" and weak["confidence"] == P.ASK
    assert len(weak["confidence_reasons"]) == 3
    assert P.judge(site(), RULES)["confidence"] == "أوضح"


def test_cluster():
    groups = P.cluster([box(0, 0, 20, 20), box(100, 0, 140, 40), box(5000, 0, 5030, 30)], 300)
    assert sorted(len(g) for g in groups) == [1, 2]
    assert P.cluster([], 300) == []


def _raster(path, a, x0, y0, nodata):
    ds = gdal.GetDriverByName("GTiff").Create(str(path), a.shape[1], a.shape[0], 1, gdal.GDT_Byte)
    ds.SetGeoTransform((x0, 10, 0, y0, 0, -10))
    s = osr.SpatialReference(); s.ImportFromEPSG(32638); ds.SetProjection(s.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(nodata); ds.GetRasterBand(1).WriteArray(a); ds.FlushCache(); ds = None


def test_a_whole_result_with_own_layer(tmp_path):
    run = tmp_path / "run"
    for d in ("rasters", "vectors", "tables", "report"):
        (run / d).mkdir(parents=True)
    x0, y0 = 300000, 3700000
    line = LineString([(x0, y0 - 1000), (x0 + 3000, y0 - 1000)])
    gpd.GeoDataFrame(geometry=[line], crs=32638).to_file(run / "route.gpkg", layer="river_route", driver="GPKG")
    (run / "config.json").write_text(json.dumps({"route_path": str(run / "route.gpkg"), "route_layer": "river_route",
                                                 "sensor": "s2"}), encoding="utf-8")
    with open(run / "tables" / "section_statistics.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["segment_id", "start_chainage_km", "end_chainage_km"])
        w.writerow(["EUPH_000_010", 0, 3])
    # two places: a small one beside a house and a pump, and a larger one in open cropland
    small = box(x0 + 500, y0 - 900, x0 + 540, y0 - 860)
    large = box(x0 + 2000, y0 - 800, x0 + 2200, y0 - 600)
    gpd.GeoDataFrame(geometry=[small, large], crs=32638).to_file(run / "vectors" / "flood_change.gpkg",
                                                                 layer="new_inundation_filled", driver="GPKG")
    land = np.full((200, 300), 60, np.uint8)
    land[60:90, 195:230] = 40                                 # cropland under the large place
    land[80:84, 58:60] = 50                                   # a building a few tens of metres from the small one
    _raster(run / "rasters" / "landcover.tif", land, x0, y0, 0)
    _raster(run / "rasters" / "event_wet_count.tif", np.full((200, 300), 2, np.uint8), x0, y0, 255)
    gpd.GeoDataFrame(geometry=[Point(x0 + 480, y0 - 880)], crs=32638).to_crs(4326).to_file(run / "pumps.gpkg", layer="p", driver="GPKG")

    data = P.compute(run, assets=[{"path": str(run / "pumps.gpkg"), "layer": "p", "name": "مضخات"}])
    first, second = data["sites"]
    assert first["level"] == "high" and first["assets"][0]["name"] == "مضخات" and first["builtup_m"] < 100
    assert second["level"] == "medium" or second["level"] == "high"
    assert second["farm_dunam"] > 0 and second["dates_wet"] == 2
    assert data["counts"]["high"] >= 1 and data["sites"][0]["rank"] == 1
    assert (run / "tables" / "priority_sites.csv").exists() and (run / "report" / "priority.json").exists()
    assert P.for_report(data)["rows"][0][1].endswith("عالية")

    again = P.compute(run)                                    # the chosen layer is remembered
    assert again["assets"] == ["مضخات"]
    assert P.compute(run, assets=[])["assets"] == []          # and can be dropped


def test_the_dashboard_map_keeps_the_measured_areas(tmp_path):
    from engine import webmap
    run = tmp_path / "run"
    (run / "vectors").mkdir(parents=True)
    (run / "rasters").mkdir()
    x0, y0 = 300000, 3700000
    gpd.GeoDataFrame(geometry=[box(x0, y0, x0 + 100, y0 + 50)], crs=32638).to_file(
        run / "vectors" / "flood_change.gpkg", layer="new_inundation_filled", driver="GPKG")
    pic = np.zeros((40, 60), np.uint8)
    pic[10:30, 10:40] = 120                                   # the rest has no picture and must stay transparent
    _raster(run / "rasters" / "truecolor_event.tif", pic, x0, y0 + 400, 0)
    packed = webmap.collect(run, {}, {"sites": []}, False)
    assert [f["properties"]["m2"] for f in packed["flood"]["features"]] == [5000]
    lon, lat = packed["flood"]["features"][0]["geometry"]["coordinates"][0][0]
    assert 40 < lon < 46 and 32 < lat < 35
    assert len(packed["tiles"]) == 1 and packed["tiles"][0]["url"].startswith("data:image/webp;base64,")
    (s, w), (n, e) = packed["tiles"][0]["bounds"]
    assert s < n and w < e and abs((n - s) * 111000 - 200) < 40        # 20 pixels of 10 m
    page = webmap.section(run, {}, {"sites": []}, False)
    assert 'id="efm-map"' in page and "efm-data" in page
