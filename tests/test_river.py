from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point

from engine import river as R

ROOT = Path(__file__).resolve().parents[1]
CFG = R.CorridorConfig()


def straight(km=25.0):
    return LineString([(400000, 3700000), (400000 + km * 1000, 3700000)])


def curvy(km=35.0):
    x = np.linspace(0, km * 1000, 400)
    y = 1500 * np.sin(x / 3000)
    return LineString(np.c_[400000 + x, 3700000 + y])


def test_section_count_ids_and_lengths():
    s = R.make_sections(straight(25), CFG)
    assert list(s.segment_id) == ["EUPH_000_010", "EUPH_010_020", "EUPH_020_025"]
    assert list(s.actual_length_km) == [10.0, 10.0, 5.0]
    assert s.start_chainage_km.iloc[1] == 10.0


def test_exact_multiple_has_no_empty_tail():
    s = R.make_sections(straight(20), CFG)
    assert len(s) == 2 and s.actual_length_km.iloc[-1] == 10.0


def test_length_measured_along_path_not_straight():
    r = curvy(35)
    s = R.make_sections(r, CFG)
    assert s.actual_length_km.sum() == pytest.approx(r.length / 1000, abs=0.01)
    assert r.length > 35000  # wiggles are longer than the 35 km straight extent


@pytest.mark.parametrize("route", [straight(25), curvy(35)])
@pytest.mark.parametrize("buf", [500.0, 2000.0])
def test_partition_no_overlap_full_cover(route, buf):
    cfg = R.CorridorConfig(buffer_m=buf)
    s = R.make_sections(route, cfg)
    corridor = R.make_corridor(route, cfg)
    p = R.partition_corridor(s, corridor, cfg)
    chk = R.check_partition(p, corridor)
    assert chk["ok"], chk
    assert (p.area > 0).all()


def test_each_polygon_contains_its_own_centerline():
    s = R.make_sections(curvy(35))
    corridor = R.make_corridor(curvy(35))
    p = R.partition_corridor(s, corridor)
    for sid, line in zip(s.segment_id, s.geometry):
        poly = p.set_index("segment_id").geometry[sid]
        assert poly.buffer(30).contains(line)


def test_select_all_one_range_and_errors():
    s = R.make_sections(straight(45))
    assert len(R.select_sections(s)) == 5
    assert list(R.select_sections(s, ids=["EUPH_010_020"]).segment_id) == ["EUPH_010_020"]
    assert len(R.select_sections(s, first="EUPH_010_020", last="EUPH_030_040")) == 3
    with pytest.raises(R.RouteError):
        R.select_sections(s, ids=["NOPE"])
    with pytest.raises(R.RouteError):
        R.select_sections(s, first="EUPH_030_040", last="EUPH_010_020")


def test_extract_route_snaps_and_orients(tmp_path):
    line = straight(30)
    gdf = gpd.GeoDataFrame({"name": ["a"]}, geometry=[line], crs="EPSG:32638")
    start, end = Point(400000 + 2000, 3700000 + 50), Point(400000 + 22000, 3700000 - 30)
    route, info = R.extract_route(gdf, start, end)
    assert route.length == pytest.approx(20000, abs=1)
    assert info["start_snap_dist_m"] == pytest.approx(50)
    # reversed order gives reversed direction, same length
    route2, info2 = R.extract_route(gdf, end, start)
    assert route2.coords[0][0] > route2.coords[-1][0] and info2["reversed_source"]


def test_extract_route_never_straight_line_across_disconnected_lines():
    a = LineString([(400000, 3700000), (405000, 3700000)])
    b = LineString([(420000, 3700000), (425000, 3700000)])
    gdf = gpd.GeoDataFrame({"n": [1, 2]}, geometry=[a, b], crs="EPSG:32638")
    with pytest.raises(R.RouteError):
        R.extract_route(gdf, Point(400100, 3700000), Point(424900, 3700000))


def test_duplicates_removed():
    a = LineString([(0, 0), (1000, 0)])
    gdf = gpd.GeoDataFrame({"n": [1, 2]}, geometry=[a, LineString(list(a.coords)[::-1])], crs="EPSG:32638")
    assert len(R.drop_duplicate_lines(gdf)) == 1


def test_read_lines_requires_crs(tmp_path):
    p = tmp_path / "x.geojson"
    gpd.GeoDataFrame({"n": [1]}, geometry=[straight(5)], crs="EPSG:32638").to_crs("EPSG:4326").to_file(p, driver="GeoJSON")
    assert len(R.read_lines(p)) == 1
    with pytest.raises(R.RouteError):
        R.read_lines(tmp_path / "missing.gpkg")


def test_bad_buffer():
    with pytest.raises(R.RouteError):
        R.make_corridor(straight(5), R.CorridorConfig(buffer_m=0))


REAL = ROOT / "data" / "river_route.gpkg"


@pytest.mark.skipif(not REAL.exists(), reason="Phase 0 route not present")
def test_real_haditha_ramadi_route():
    route = R.load_route(REAL, layer="river_route")
    assert route.is_simple
    assert route.length / 1000 == pytest.approx(181.85, abs=0.05)
    s = R.make_sections(route)
    assert len(s) == 19 and s.segment_id.iloc[-1] == "EUPH_180_182"
    assert s.actual_length_km.iloc[:-1].between(9.9, 10.1).all()
    corridor = R.make_corridor(route)
    chk = R.check_partition(R.partition_corridor(s, corridor), corridor)
    assert chk["ok"], chk


@pytest.mark.skipif(not (ROOT / "data" / "river_clean.gpkg").exists(), reason="clean river not present")
def test_real_endpoint_extraction_matches_phase0():
    lines = R.read_lines(ROOT / "data" / "river_clean.gpkg", "river_clean")
    route, info = R.extract_route(lines, R.lonlat_to_metric(R.HADITHA_LONLAT), R.lonlat_to_metric(R.RAMADI_LONLAT))
    assert route.length / 1000 == pytest.approx(181.85, abs=0.05)
    assert info["start_snap_dist_m"] < 100 and info["end_snap_dist_m"] < 100
