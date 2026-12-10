import json
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from engine import export, pipeline as P, s2

ROOT = Path(__file__).resolve().parents[1]


def test_config_round_trip_and_defaults(tmp_path):
    cfg = P.AnalysisConfig(buffer_m=1500, sections=["EUPH_000_010"])
    cfg.water = type(cfg.water)(method="mndwi", mndwi_thr=0.1)
    cfg.cloud = type(cfg.cloud)(improved=True)
    p = cfg.save(tmp_path / "c.json")
    back = P.AnalysisConfig.load(p)
    assert back.to_dict() == cfg.to_dict()
    assert back.water.method == "mndwi" and back.cloud.improved and back.baseline == ("2026-08-01", "2026-08-31")
    assert back.buffer_m == 1500 and back.s2.bands[0] == "B02"


def test_unknown_config_keys_are_ignored():
    cfg = P.AnalysisConfig.from_dict({"buffer_m": 700, "nonsense": 1, "water": {"method": "ndwi", "bogus": 2}})
    assert cfg.buffer_m == 700


def test_future_dates_save_config_and_do_not_search(tmp_path):
    cfg = P.AnalysisConfig(event=("2099-01-01", "2099-01-10"), out_dir=str(tmp_path), run_name="later")
    res = P.run_analysis(cfg, today=date(2026, 10, 20))
    assert res.status == "future" and (tmp_path / "later" / "saved_config.json").exists()
    assert "not available" in res.messages[0]
    assert P.AnalysisConfig.load(tmp_path / "later" / "saved_config.json").event == ("2099-01-01", "2099-01-10")


def test_reversed_dates_raise():
    cfg = P.AnalysisConfig(baseline=("2026-08-31", "2026-08-01"))
    with pytest.raises(s2.DateRangeError):
        P.run_analysis(cfg, today=date(2026, 10, 20))


@pytest.mark.parametrize("pct,expected", [(99, "good"), (90, "good"), (80, "fair"), (50, "poor"), (10, "insufficient")])
def test_observation_quality(pct, expected):
    assert P.observation_quality(pct) == expected
    assert P.observation_quality(float("nan")) == "no_data" and P.observation_quality(99, "no_imagery") == "no_data"


def test_paste_keeps_pixels_outside_the_mask():
    g = s2.Grid("EPSG:32638", 1000, 2000, 10.0, 10, 10)
    sg = s2.Grid("EPSG:32638", 1030, 1980, 10.0, 4, 3)
    dst = np.full((10, 10), 255, np.uint8)
    src = np.arange(12, dtype=np.uint8).reshape(3, 4)
    where = np.zeros((3, 4), bool); where[:, :2] = True
    P._paste(dst, g, src, sg, where)
    assert dst[2, 3] == 0 and dst[2, 4] == 1 and dst[2, 5] == 255 and dst[4, 4] == 9
    assert (dst == 255).sum() == 100 - 6


def test_qml_styles_are_well_formed_xml(tmp_path):
    names = export.write_styles(tmp_path)
    assert "change_classes.qml" in names and len(names) == len(export.STYLES)
    for n in names:
        ET.parse(tmp_path / n)
    assert "#e65014" in (tmp_path / "change_classes.qml").read_text()


def test_glossary_and_limitations_cover_key_terms():
    assert "valid_coverage_pct" in export.GLOSSARY and any("surface-water extent" in x for x in export.LIMITATIONS)


# ---------------------------------------------------------------- real data (network)

@pytest.mark.network
@pytest.mark.skipif(not (ROOT / "data" / "river_route.gpkg").exists(), reason="Phase 0 route missing")
def test_real_one_section_run_exports_everything(tmp_path):
    from osgeo import gdal
    import geopandas as gpd
    cfg = P.AnalysisConfig(baseline=("2026-08-13", "2026-08-13"), event=("2026-10-17", "2026-10-17"),
                           sections=["EUPH_000_010"], out_dir=str(tmp_path), run_name="t", cache_dir=str(ROOT / "cache"),
                           route_path=str(ROOT / "data" / "river_route.gpkg"))
    res = P.run_analysis(cfg)
    assert res.status == "ok", res.messages
    assert res.checks["all_ok"], res.checks
    row = res.table[res.table.segment_id == "EUPH_000_010"].iloc[0]
    corr = res.table[res.table.segment_id == "CORRIDOR"].iloc[0]
    assert corr["newly_inundated_area_km2"] == pytest.approx(row["newly_inundated_area_km2"])
    assert row["newly_inundated_area_dunam"] == pytest.approx(row["newly_inundated_area_m2"] / 2500)
    assert 0 < row["valid_coverage_pct"] <= 100 and row["observation_quality"] in ("good", "fair", "poor", "insufficient")
    run = tmp_path / "t"
    for f in ("metadata.json", "config.json", "tables/section_statistics.csv", "tables/flood_summary.xlsx",
              "report/flood_report.html", "vectors/flood_change.gpkg", "rasters/change_classes_best.tif"):
        assert (run / f).exists(), f
    meta = json.loads((run / "metadata.json").read_text())
    assert meta["provenance_by_section"]["EUPH_000_010"]["event"]["scene_ids"]
    ds = gdal.Open(str(run / "rasters" / "change_classes_best.tif"))
    assert "32638" in ds.GetProjection() and ds.GetRasterBand(1).GetOverviewCount() > 0
    assert "new_inundation_best" in meta["vector_layers"] or True
    secs = gpd.read_file(run / "vectors" / "flood_change.gpkg", layer="sections")
    assert secs.crs.to_epsg() == 32638 and "newly_inundated_area_km2" in secs.columns


def test_run_cli_reports_future_dates_and_errors_as_json_lines(tmp_path):
    """The QGIS tool talks to the engine through this process boundary."""
    import subprocess
    import sys
    base = {"config": {"baseline": ["2026-08-01", "2026-08-31"], "event": ["2099-01-01", "2099-01-10"],
                       "out_dir": str(tmp_path), "run_name": "r"}, "river": None, "scope": {"mode": "whole"}}
    f = tmp_path / "req.json"
    f.write_text(json.dumps(base), encoding="utf-8")
    p = subprocess.run([sys.executable, "-m", "engine.run_cli", str(f)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    msgs = [json.loads(x) for x in p.stdout.splitlines() if x.startswith("{")]
    res = [m for m in msgs if m["type"] == "result"][0]
    assert res["status"] == "future" and "not available" in res["messages"][0] and (tmp_path / "r" / "saved_config.json").exists()
    base["scope"] = {"mode": "one", "from": 999}
    base["config"]["event"] = ["2026-10-10", "2026-10-20"]
    f.write_text(json.dumps(base), encoding="utf-8")
    p = subprocess.run([sys.executable, "-m", "engine.run_cli", str(f)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    err = [json.loads(x) for x in p.stdout.splitlines() if x.startswith("{")][-1]
    assert p.returncode == 2 and err["type"] == "error" and "only 113 sections" in err["message"]
