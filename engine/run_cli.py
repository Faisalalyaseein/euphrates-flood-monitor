"""Command-line entry point used by the QGIS tool (and usable by anything else that wants process isolation).

    python -m engine.run_cli request.json

The engine uses PROJ/GDAL through pyproj and geopandas. Running that inside the QGIS process from a Processing
worker thread crashed QGIS (access violation in pyproj while the main thread was also using PROJ), so the QGIS
tool starts this module as a separate process and reads its output. Output is one JSON object per line on stdout:
  {"type": "progress", "message": str, "fraction": float}
  {"type": "result", "status": str, "run_dir": str|null, "messages": [...], "files": {...}, "corridor": {...}, "flags": [...]}
  {"type": "error", "message": str}
The request file holds: {"config": <AnalysisConfig dict>, "river": null | {"path", "layer", "start": [lon, lat],
"end": [lon, lat]}, "scope": {"mode": "whole" | "one" | "range", "from": int, "to": int}}.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from osgeo import gdal  # noqa: F401  must precede geopandas/pyproj (PROJ DLL binding)


def _emit(**obj):
    sys.stdout.write(json.dumps(obj, default=str) + "\n")
    sys.stdout.flush()


def _preview(req, rv, route, info, cfg, rcfg) -> int:
    """Stretch preview: snapped points and the river line between them, with length and the speed-limit verdict."""
    import geopandas as gpd
    from shapely.geometry import Point
    out = Path(cfg.out_dir) / "stretch_preview"   # cfg.out_dir is the _tmp folder when the QGIS tool asks
    out.mkdir(parents=True, exist_ok=True)
    f = out / "stretch.gpkg"
    if f.exists():
        f.unlink()
    km = route.length / 1000
    gpd.GeoDataFrame({"name": ["selected stretch"], "length_km": [round(km, 2)]}, geometry=[route], crs=rcfg.crs).to_file(
        f, layer="stretch_line", driver="GPKG")
    gpd.GeoDataFrame({"name": ["start (snapped)", "end (snapped)"], "snap_distance_m": [round(info["start_snap_dist_m"]), round(info["end_snap_dist_m"])]},
                     geometry=[Point(route.coords[0]), Point(route.coords[-1])], crs=rcfg.crs).to_file(f, layer="stretch_points", driver="GPKG")
    n_sec = int(-(-route.length // (cfg.section_km * 1000)))
    ok = km <= cfg.max_stretch_km + 0.5 or cfg.allow_long
    _emit(type="result", status="preview", run_dir=str(out), messages=list(info["warnings"]) + [
        f"Stretch length {km:.1f} km ({n_sec} sections of {cfg.section_km:g} km). Start moved {info['start_snap_dist_m']:.0f} m and end moved "
        f"{info['end_snap_dist_m']:.0f} m onto the river line." + ("" if ok else
        f" A stretch over {cfg.max_stretch_km:g} km is analysed in parts of {cfg.max_stretch_km:g} km, one after the other, and takes longer.")],
        files={"stretch": str(f)}, corridor=None, flags=[], length_km=km, within_limit=True)
    return 0


def _choose_satellite(cfg, rcfg, ids: list) -> None:
    """Note which images exist over the stretch and, when asked for «auto», pick the satellite (Sentinel-2 first)."""
    from shapely.ops import substring
    from . import choose, river as R
    requested = cfg.sensor
    try:
        line = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
        first = ids.index(cfg.first_section) if cfg.first_section in ids else 0
        last = ids.index(cfg.last_section) if cfg.last_section in ids else len(ids) - 1
        step = cfg.section_km * 1000.0
        line = substring(line, first * step, min((last + 1) * step, line.length))
        cfg.sensor_note = choose.build(line, cfg.buffer_m, rcfg.crs, tuple(cfg.event), requested, cfg.s2)
        cfg.sensor = cfg.sensor_note["chosen"]
        _emit(type="progress", fraction=0.0, message=choose.sentence(cfg.sensor_note) + " | " + choose.sentence(cfg.sensor_note, True))
    except Exception as e:                       # the run does not depend on the note
        cfg.sensor = "s2" if requested == "auto" else requested
        cfg.sensor_note = None
        _emit(type="progress", fraction=0.0, message=f"WARNING: the list of images could not be read ({e}).")


def _name_after_satellite(cfg) -> None:
    """A run asked for «auto» was named «..._auto»: give the folder the name of the satellite that was chosen."""
    if not cfg.run_name or "_auto" not in cfg.run_name:
        return
    from . import storage
    old = Path(cfg.out_dir) / cfg.run_name
    base = cfg.run_name.replace("_auto", "_radar" if cfg.sensor == "s1" else "_optical")
    name, n = base, 1
    while (Path(cfg.out_dir) / name).exists():
        n += 1
        name = f"{base}_{n}"
    cfg.run_name = name
    if not old.exists():
        return
    new = Path(cfg.out_dir) / name
    old.rename(new)                                  # inputs exported from QGIS are already inside it
    moved = lambda v: str(new) + v[len(str(old)):] if isinstance(v, str) and v.startswith(str(old)) else v
    for field_ in ("route_path", "validation_path", "baseline_polygon"):
        setattr(cfg, field_, moved(getattr(cfg, field_)))
    for item in cfg.assets or []:
        item["path"] = moved(item.get("path"))


def main(argv) -> int:
    from . import guard

    req = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    child = bool(os.environ.get("EFM_CHILD"))
    analysis = not any(req.get(k) for k in ("review", "priority", "check", "preview", "english", "export", "receive"))
    if analysis and not child and os.environ.get("EFM_GUARD") != "0":
        # the work runs in a child, which is started again if a download hangs
        env = dict(os.environ)
        root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return guard.supervise([sys.executable, "-m", "engine.run_cli", str(argv[1])], _emit, env)
    if child:
        guard.watch_parent(int(os.environ["EFM_PARENT"]))
        guard.start_watch(_emit)
    from . import monitor, pipeline as P, river as R, s2

    if req.get("export") or req.get("receive"):        # a result sent to, or received from, another computer
        from . import exchange, paths
        try:
            if req.get("export"):
                e = req["export"]
                _emit(type="result", status="exported", **exchange.export(e["run_dir"], e["target"], paths.cache_dir(), bool(e.get("images"))))
            else:
                r = req["receive"]
                _emit(type="result", status="received", **exchange.receive(r["package"], r["results_dir"], paths.cache_dir()))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0

    if req.get("review"):                              # review of a finished run: no search, no download
        from . import review
        try:
            _emit(**review.run(req))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0
    if req.get("english"):                             # the English copy of a finished run's report and dashboard
        from . import english
        try:
            _emit(**english.run(req))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0
    if req.get("priority"):                            # rank the places of a finished run again, for example with own layers
        from . import priority
        try:
            _emit(**priority.run(req))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0
    if req.get("confirm"):                             # compare a radar result with later optical pictures
        from . import confirm, priority
        monitor.connect(lambda event: _emit(type="state", **event))
        try:
            confirm.run(req["confirm"], progress=lambda m, f: _emit(type="progress", message=m, fraction=f))
            _emit(**priority.run({"priority": req["confirm"]}))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0
    cfg = P.AnalysisConfig.from_dict(req["config"])
    rcfg = R.CorridorConfig(buffer_m=cfg.buffer_m, section_km=cfg.section_km)
    if req.get("check"):                               # image dates only: nothing is downloaded or written
        from . import check
        try:
            _emit(**check.run(req, cfg, rcfg))
        except Exception as e:
            _emit(type="error", message=str(e))
            return 2
        return 0
    try:
        if req.get("river"):
            rv = req["river"]
            lines = R.read_lines(rv["path"], rv.get("layer"), rcfg.crs)
            fn = R.route_on_network if rv.get("network") else R.extract_route
            route, info = fn(lines, R.lonlat_to_metric(tuple(rv["start"]), rcfg.crs),
                             R.lonlat_to_metric(tuple(rv["end"]), rcfg.crs), rcfg)
            if req.get("preview"):
                return _preview(req, rv, route, info, cfg, rcfg)
            inp = Path(cfg.out_dir) / (cfg.run_name or "run") / "input"
            inp.mkdir(parents=True, exist_ok=True)
            import geopandas as gpd
            gpd.GeoDataFrame({"route_id": ["custom"]}, geometry=[route], crs=rcfg.crs).to_file(
                inp / "route.gpkg", layer="river_route", driver="GPKG")
            cfg.route_path, cfg.route_layer = str(inp / "route.gpkg"), "river_route"
            for w in info["warnings"]:
                _emit(type="progress", message="WARNING: " + w, fraction=0.0)
            _emit(type="progress", fraction=0.0, message=(
                f"Custom river: route length {info['route_length_km']:.1f} km (snap distances: start "
                f"{info['start_snap_dist_m']:.0f} m, end {info['end_snap_dist_m']:.0f} m)."))
        scope = req.get("scope") or {"mode": "whole"}
        ids = list(R.make_sections(R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs), rcfg).segment_id)
        if scope["mode"] == "from_aoi":                # the river stretch between the upper and the lower cut through the drawn area
            import geopandas as gpd
            from shapely import wkt as _wkt
            from shapely.geometry import Point
            route_ = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
            aoi_ = gpd.GeoSeries([_wkt.loads(scope["aoi_wkt"])], crs="EPSG:4326").to_crs(rcfg.crs).iloc[0]
            inter = route_.intersection(aoi_)
            if inter.is_empty:
                raise R.RouteError("The drawn area does not contain the river. Draw it over the Euphrates.")
            coords = []
            for g_ in (inter.geoms if hasattr(inter, "geoms") else [inter]):
                coords += list(g_.coords)
            ch = [route_.project(Point(c_)) for c_ in coords]
            ka = min(int(min(ch) // (cfg.section_km * 1000)), len(ids) - 1)
            kb = min(int(max(ch) // (cfg.section_km * 1000)), len(ids) - 1)
            cfg.first_section, cfg.last_section = ids[ka], ids[kb]
            if not scope.get("clip"):
                cfg.aoi_wkt = None
            _emit(type="progress", fraction=0.0, message=f"The river enters the drawn area at km {min(ch) / 1000:.0f} and leaves it at km {max(ch) / 1000:.0f}: sections {ids[ka]} to {ids[kb]}.")
        elif scope["mode"] == "from_point":              # from the clicked point to the downstream end of the route
            from shapely.geometry import Point
            route_ = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
            pt = R.lonlat_to_metric(tuple(scope["start"]), rcfg.crs)
            if route_.distance(pt) > 5000:
                raise R.RouteError(f"The start point is {route_.distance(pt) / 1000:.1f} km from the river. Click closer to the Euphrates.")
            k = min(int(route_.project(pt) // (cfg.section_km * 1000)), len(ids) - 1)
            cfg.first_section, cfg.last_section = ids[k], None
            _emit(type="progress", fraction=0.0, message=f"From the start point (km {route_.project(pt) / 1000:.0f} along the river) to the end of the river: sections {ids[k]} to {ids[-1]}.")
        elif scope["mode"] in ("one", "range"):
            a = int(scope.get("from", 1))
            b = a if scope["mode"] == "one" else int(scope.get("to", 0))
            if a > len(ids) or (b and b > len(ids)):
                raise R.RouteError(f"This route has only {len(ids)} sections (1 to {len(ids)}).")
            cfg.first_section, cfg.last_section = ids[a - 1], ids[(b or len(ids)) - 1]
        _emit(type="progress", fraction=0.0, message=(
            f"Sections {cfg.first_section or ids[0]} to {cfg.last_section or ids[-1]} of {len(ids)}. "
            f"Baseline {cfg.baseline[0]} to {cfg.baseline[1]}, event {cfg.event[0]} to {cfg.event[1]}."))
        prog = lambda m, f: _emit(type="progress", message=m, fraction=f)
        monitor.connect(lambda event: _emit(type="state", **event))
        monitor.stage("search")
        _choose_satellite(cfg, rcfg, ids)
        _name_after_satellite(cfg)
        if req.get("long", True):
            from . import long_run
            res = long_run.run_long(cfg, progress=prog)       # a short stretch is a normal run; a long one is run in parts
        else:
            res = P.run_analysis(cfg, progress=prog)
    except (R.RouteError, s2.DateRangeError, s2.ImageryError) as e:
        _emit(type="error", message=str(e))
        return 2
    if res.status == "ok" and res.run_dir:
        from . import flowlog
        try:
            log = flowlog.record(cfg.out_dir, res.run_dir, cfg, res.table)
            if log:
                res.files["discharge_log"] = str(log)
        except OSError as e:                      # for example the log is open in Excel
            res.messages.append(f"The discharge figures could not be added to the log (is it open?): {e}")
        if cfg.sensor == "s1":
            from . import confirm, priority
            try:                                   # pictures may not exist yet; the button does it again later
                confirm.run(res.run_dir, progress=lambda m, f: _emit(type="progress", message=m, fraction=0.95))
                priority.run({"priority": str(res.run_dir)})
            except Exception as e:
                res.messages.append(f"The optical comparison could not be made now: {e}")
        try:                                       # the images this run was made from, for an export that takes them along
            (Path(res.run_dir) / "cache_files.txt").write_text("\n".join(monitor.cache_files()), encoding="utf-8")
        except OSError:
            pass
        from . import dashboard
        try:
            res.files["dashboard"] = str(dashboard.build(res.run_dir))
        except Exception as e:                     # the results stand without the extra page
            res.messages.append(f"The dashboard page could not be built: {e}")
        if not (res.checks or {}).get("failed_parts"):     # a part that failed may be run again: keep the finished ones
            from . import storage
            storage.drop_duplicates(res.run_dir)
    out = {"type": "result", "status": res.status, "run_dir": str(res.run_dir) if res.run_dir else None,
           "messages": res.messages, "files": {k: v for k, v in res.files.items() if isinstance(v, str)},
           "corridor": None, "flags": [], "extras": {k: v for k, v in (res.extras or {}).items() if k in ("by_date", "accuracy", "validation")}}
    if res.table is not None and res.status == "ok":
        corr = res.table[res.table.segment_id == "CORRIDOR"].iloc[0]
        out["corridor"] = {k: (float(corr[k]) if k.endswith(("_km2", "_dunam", "_pct", "_filled")) else str(corr[k]))
                           for k in ("newly_inundated_area_km2", "newly_inundated_area_dunam",
                                     "newly_inundated_confident_area_km2", "valid_coverage_pct",
                                     "newly_inundated_area_km2_filled", "newly_inundated_area_dunam_filled",
                                     "newly_inundated_confident_area_km2_filled", "valid_coverage_pct_filled")}
        out["flags"] = [f"{r['segment_id']}: {str(r['flags']).replace(';', ', ')}" for _, r in res.table.iterrows()
                        if r["segment_id"] != "CORRIDOR" and isinstance(r["flags"], str) and r["flags"]]
    _emit(**out)
    return 0 if res.status in ("ok", "future") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
