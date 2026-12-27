"""The image check used by the panel: which stretch it looks at and what it returns (no network)."""
import datetime as dt

from shapely.geometry import box

from engine import check, pipeline as P, river as R


def _cfg():
    cfg = P.AnalysisConfig()
    return cfg, R.CorridorConfig(buffer_m=cfg.buffer_m, section_km=cfg.section_km)


def _area_request(cfg, rcfg, at_m):
    import geopandas as gpd
    route = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
    p = route.interpolate(at_m)
    ll = gpd.GeoSeries([box(p.x - 500, p.y - 500, p.x + 500, p.y + 500)], crs=rcfg.crs).to_crs(4326).iloc[0]
    return {"scope": {"mode": "from_aoi", "aoi_wkt": ll.wkt}}


def test_area_is_widened_to_whole_sections():
    cfg, rcfg = _cfg()
    line = check.stretch_line(_area_request(cfg, rcfg, 55_000), cfg, rcfg)
    assert abs(line.length - 10_000) < 50


def test_run_lists_only_the_asked_windows(monkeypatch):
    cfg, rcfg = _cfg()
    asked = []

    def fake(region, crs, start, end, c):
        asked.append((start, end))
        return [{"date": start.isoformat(), "cloud_pct": 3.0, "cover_pct": 100.0}]

    monkeypatch.setattr(check, "dates_over", fake)
    req = _area_request(cfg, rcfg, 55_000)
    req["windows"] = {"event": ["2026-10-10", "2026-10-16"], "compare": None}
    out = check.run(req, cfg, rcfg)
    assert out["status"] == "check" and list(out["dates"]) == ["event"]
    assert asked == [(dt.date(2026, 10, 10), dt.date(2026, 10, 16))]
