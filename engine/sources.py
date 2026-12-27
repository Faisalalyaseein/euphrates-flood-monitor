"""What a result was made from, in words: the satellite, why it was used, the image dates, and where the stretch lies.

Read from what the run saved (config.json, tables/observations.csv, the vectors), so old results can be described too.
"""
from __future__ import annotations

import csv
from pathlib import Path

from .choose import CLEAR_PCT, COVER_PCT, SHOW_PCT, sentence
from .lang import T, english
from .paths import ROOT


def used_dates(run_dir) -> dict:
    """{"event": [iso dates], "baseline": [iso dates]} of the images that went into the figures."""
    out = {"event": set(), "baseline": set()}
    try:
        with open(Path(run_dir) / "tables" / "observations.csv", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("period") in out and str(r.get("used", "")).strip().lower() == "true" and r.get("date"):
                    out[r["period"]].add(r["date"][:10])
    except OSError:
        pass
    return {k: sorted(v) for k, v in out.items()}


def short_reason(note: dict | None) -> str:
    if not note:
        return ""
    if note.get("requested", "auto") != "auto" and not (note.get("chosen") == "s1" and note.get("code") == "older"):
        return T("اختاره المستخدم", "chosen by the user")
    code = note.get("code")
    if note.get("chosen") == "s2":
        return T("له صورة صافية", "it has a clear image") if code == "clear" else ""
    return (T("الصورة البصرية الصافية أقدم من صور الرادار", "the clear optical image is older than the radar passes") if code == "older"
            else T("صور Sentinel-2 غائمة", "Sentinel-2 images are cloudy"))


def describe(cfg: dict, used: dict) -> dict:
    """cfg: the saved settings (a dict). Returns ready text for the report and the dashboard."""
    note = cfg.get("sensor_note")
    radar = cfg.get("sensor") == "s1"
    name = T("رادار Sentinel-1", "Sentinel-1 radar") if radar else T("Sentinel-2 البصري", "Sentinel-2 optical")
    ltr = lambda d: f"‪{d}‬"
    sep = T("، ", ", ")
    def listed(dates):                                 # a long list is told by its count and its ends
        if len(dates) <= 4:
            return sep.join(ltr(d) for d in dates)
        return T(f"{len(dates)} تاريخاً من {ltr(dates[0])} إلى {ltr(dates[-1])}", f"{len(dates)} dates from {dates[0]} to {dates[-1]}")

    event = listed(used.get("event", [])) or "-"
    compare = listed(used.get("baseline", [])) or T("مرجع آب 2026 المخزّن", "the stored August 2026 reference")
    why = short_reason(note)
    return {"radar": radar, "satellite": name, "why": why, "full": sentence(note, english()) if note else "",
            "satellite_line": name + (f" ({why})" if why else ""), "event_dates": event, "compare_dates": compare,
            "optical": [r for r in (note or {}).get("optical", []) if r["cover_pct"] >= SHOW_PCT], "clear_pct": CLEAR_PCT, "cover_pct": COVER_PCT}


def river_offset_km(run_dir) -> float | None:
    """The result counts kilometres from its own start. This is where that start lies on the whole river, or None."""
    try:
        import geopandas as gpd
        gpkg = Path(run_dir) / "vectors" / "flood_change.gpkg"
        sections = gpd.read_file(gpkg, layer="sections").to_crs(32638)
        route = gpd.read_file(ROOT / "data" / "euphrates_iraq_route.gpkg", layer="river_route").to_crs(32638).union_all()
        if route.geom_type != "LineString":
            from shapely.ops import linemerge
            route = linemerge(route)
        with open(Path(run_dir) / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
            start = {r["segment_id"]: (float(r["start_chainage_km"]), float(r["end_chainage_km"]))
                     for r in csv.DictReader(f) if r.get("segment_id") != "CORRIDOR"}
        key = "segment_id"
        first = sections.sort_values(key).iloc[0]
        a, b = start[first[key]]
        offset = route.project(first.geometry.centroid) / 1000.0 - (a + b) / 2.0
        return offset if abs(offset) > 3.0 else None
    except Exception:
        return None
