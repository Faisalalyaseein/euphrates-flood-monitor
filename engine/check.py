"""Which Sentinel-2 (or Sentinel-1) dates exist over the chosen stretch, before any run (a search only: no image is downloaded).

Request: the same "config", "river" and "scope" as an analysis, plus
    "check": true, "windows": {"event": [start, end], "compare": [start, end] | null}
Cloud is the whole-scene figure published with each image, so it is only a guide for the stretch itself.
With cfg.sensor "s1" the rows are radar passes: no cloud figure, and the orbit number instead.
"""
from __future__ import annotations

from datetime import date

from . import choose, river as R, s1, s2


def stretch_line(req: dict, cfg, rcfg):
    """The river line that the analysis would cover."""
    if req.get("river"):
        rv = req["river"]
        lines = R.read_lines(rv["path"], rv.get("layer"), rcfg.crs)
        fn = R.route_on_network if rv.get("network") else R.extract_route
        route, _ = fn(lines, R.lonlat_to_metric(tuple(rv["start"]), rcfg.crs),
                      R.lonlat_to_metric(tuple(rv["end"]), rcfg.crs), rcfg)
        return route
    import geopandas as gpd
    from shapely import wkt
    from shapely.geometry import Point
    from shapely.ops import substring
    route = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
    aoi = gpd.GeoSeries([wkt.loads(req["scope"]["aoi_wkt"])], crs="EPSG:4326").to_crs(rcfg.crs).iloc[0]
    inter = route.intersection(aoi)
    if inter.is_empty:
        raise R.RouteError("The drawn area does not contain the river. Draw it over the Euphrates.")
    chain = []
    for part in (inter.geoms if hasattr(inter, "geoms") else [inter]):
        chain += [route.project(Point(c)) for c in part.coords]
    step = cfg.section_km * 1000.0               # the analysis works in whole sections
    return substring(route, (min(chain) // step) * step, min((max(chain) // step + 1) * step, route.length))


def dates_over(region, crs: str, start: date, end: date, cfg) -> list:
    """One row per image date, newest first."""
    if cfg.sensor == "s1":
        found = s1.search(region, crs, start, end)
        return [{"date": r["date"].isoformat(), "cloud_pct": None, "cover_pct": float(r["cover_pct"]), "orbit": int(r["orbit"])}
                for r in s1.dates_table(found, region, crs)]
    scenes, _ = s2.search_scenes(region, crs, start, end, cfg.s2)
    if not scenes:
        return []
    table = s2.scenes_table(scenes, region, crs)
    return [{"date": r["date"].isoformat(), "cloud_pct": float(r["tile_cloud_mean_pct"]), "cover_pct": float(r["footprint_cover_pct"])}
            for _, r in table.iterrows()]


def run(req: dict, cfg, rcfg) -> dict:
    line = stretch_line(req, cfg, rcfg)
    region = line.buffer(cfg.buffer_m)
    out, note = {}, None
    windows = req.get("windows") or {}
    if cfg.sensor == "auto" and windows.get("event"):              # both satellites are listed, with the one that would be used
        note = choose.build(line, cfg.buffer_m, rcfg.crs, tuple(windows["event"]), "auto", cfg.s2)
        cfg.sensor = note["chosen"]
        sensor = cfg.sensor
        for cfg.sensor in ("s2", "s1"):
            out.setdefault("event", [])
            out["event"] += dates_over(region, rcfg.crs, *(date.fromisoformat(x) for x in windows["event"]), cfg)
        cfg.sensor = sensor
    for name, window in windows.items():
        if window and name not in out:
            out[name] = dates_over(region, rcfg.crs, date.fromisoformat(window[0]), date.fromisoformat(window[1]), cfg)
    result = {"type": "result", "status": "check", "length_km": line.length / 1000.0, "dates": out}
    if note:
        result["chosen"], result["why"] = note["chosen"], [choose.sentence(note), choose.sentence(note, True)]
    return result
