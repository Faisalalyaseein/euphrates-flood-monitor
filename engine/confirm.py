"""Compare a radar result with the first clear optical pictures taken on or after the radar date.

Why after and never before: an optical picture taken before the water arrived shows dry ground and says nothing about
the radar. (10 to 16 December 2026 below Haditha: dry on 11 December, under water on 21 and 23 December.)

Writes rasters/optical_confirm.tif on the grid of the result (0 not seen, 1 seen and dry, 2 seen and water) and
report/confirm.json with the totals over the radar's new inundation. Water that had already drained before the optical
picture shows as dry, so "not seen as water" is a doubt to check, not a proof of a radar mistake.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from osgeo import gdal

from . import pipeline as P, s2, water as W
from .lang import T
from . import monitor

AFTER_DAYS = 14          # later pictures say more about what stayed than about what the radar saw
DATES = 2                # the earliest clear dates of each section
MAX_CLOUD = 50.0         # mean cloud of the tiles of a date
SEEN_OK = 30.0           # a place or result is judged only when at least this share of it was clear
WET = 50.0               # water on this share of the seen part: the optical picture agrees
DRY = 20.0               # below this share: the optical picture does not show it
RASTER = "optical_confirm.tif"


def load(run_dir) -> Optional[dict]:
    try:
        return json.loads((Path(run_dir) / "report" / "confirm.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verdict(seen_pct: Optional[float], water_pct: Optional[float]) -> str:
    """'confirmed', 'partly', 'not_shown' or 'unseen'."""
    if seen_pct is None or water_pct is None or seen_pct < SEEN_OK:
        return "unseen"
    return "confirmed" if water_pct >= WET else "not_shown" if water_pct < DRY else "partly"


def sentence(data: Optional[dict]) -> str:
    """One line for the pages and messages of a radar result."""
    if data is None:
        return T("نتيجة رادار لم تُقارن بعد بصورة بصرية. اضغط «أكّد بالبصري» بعد توفر صورة صافية.",
                 "Radar result not yet compared with an optical image. Use Confirm with optical once a clear image is available.")
    if not data.get("dates"):
        return T(f"نتيجة رادار: لا صورة بصرية صافية بعد تاريخها حتى {data.get('checked', '')}. أعد التأكيد لاحقاً.",
                 f"Radar result: no clear optical image after its date as of {data.get('checked', '')}. Confirm again later.")
    when = T("، ", ", ").join(data["dates"])
    if data.get("seen_pct", 0) < SEEN_OK:
        return T(f"نتيجة رادار: صور {when} لم تكشف إلا {data.get('seen_pct', 0):.0f}٪ من مساحتها، فلا تكفي للتأكيد.",
                 f"Radar result: the images of {when} show only {data.get('seen_pct', 0):.0f}% of its area, not enough to confirm it.")
    return T(f"قورنت نتيجة الرادار بالصور البصرية ({when}): ظهر منها {data['seen_pct']:.0f}٪ بلا غيوم، "
             f"و{data['water_pct']:.0f}٪ من الظاهر ماء.",
             f"Radar compared with optical images ({when}): {data['seen_pct']:.0f}% of it seen without cloud, "
             f"{data['water_pct']:.0f}% of that is water.")


def needs_warning(data: Optional[dict]) -> bool:
    return data is None or not data.get("dates") or data.get("seen_pct", 0) < SEEN_OK or data.get("water_pct", 0) < WET


def clear_dates(scenes: list, start: date, n: int = DATES, max_cloud: float = MAX_CLOUD) -> list:
    """The earliest `n` dates from `start` whose tiles are mostly clear."""
    by: dict = {}
    for s in scenes:
        by.setdefault(s.obs_date, []).append(s.cloud_pct)
    return [d for d in sorted(by) if d >= start and float(np.mean(by[d])) < max_cloud][:n]


def _window(band, gt, grid) -> tuple:
    """Where a section grid lies on the result raster: (col, row, width, height, col in grid, row in grid)."""
    col, row = int(round((grid.x0 - gt[0]) / gt[1])), int(round((grid.y0 - gt[3]) / gt[5]))
    c0, r0 = max(col, 0), max(row, 0)
    c1, r1 = min(col + grid.nx, band.XSize), min(row + grid.ny, band.YSize)
    return c0, r0, max(c1 - c0, 0), max(r1 - r0, 0), c0 - col, r0 - row


def run(run_dir, progress: Optional[Callable] = None, catalog=None, today: Optional[date] = None) -> dict:
    say = progress or (lambda m, f: None)
    run_dir = Path(run_dir)
    cfg = P.AnalysisConfig.from_dict(json.loads((run_dir / "config.json").read_text(encoding="utf-8")))
    if cfg.sensor != "s1":
        raise ValueError("التأكيد بالبصري لنتائج الرادار فقط.")
    today = today or date.today()
    classes = gdal.Open(str(run_dir / "rasters" / "change_classes_filled.tif"))
    gt, band = classes.GetGeoTransform(), classes.GetRasterBand(1)
    state = np.zeros((classes.RasterYSize, classes.RasterXSize), np.uint8)

    import csv
    with open(run_dir / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
        best = {r["segment_id"]: r.get("event_best_date", "") for r in csv.DictReader(f) if r["segment_id"] != "CORRIDOR"}
    rcfg, route, _all, _corridor, all_polys, sel = P._prepare(cfg)
    polys = all_polys[all_polys.segment_id.isin(sel.segment_id)]
    catalog = catalog or s2.open_catalog(cfg.s2.http_timeout_s)
    cache = Path(cfg.cache_dir)
    used, total_new, failed = set(), 0, []
    todo = list(zip(polys.segment_id, polys.geometry))
    monitor.stage("confirm")
    for i, (sid, poly) in enumerate(todo):
        grid = s2.Grid.from_geom(poly, rcfg.crs, cfg.s2.res_m)
        c0, r0, w, h, gc, gr = _window(band, gt, grid)
        if not w or not h or not best.get(sid):
            continue
        new = int((band.ReadAsArray(c0, r0, w, h) == W.NEW_INUNDATION).sum())
        if not new:
            continue                                        # nothing to confirm here, nothing to download
        say(f"أقارن بالصور البصرية: القطاع {i + 1} من {len(todo)} · optical check", i / max(len(todo), 1))
        total_new += new
        start = date.fromisoformat(best[sid])
        end = min(start + timedelta(days=AFTER_DAYS), today)
        try:
            scenes, _info = s2.search_scenes(poly, rcfg.crs, start, end, cfg.s2, catalog)
            days = clear_dates(scenes, start)
            if not days:
                continue
            pe = s2.build_period("event", poly, rcfg.crs, start, end, cache, cfg.s2, cfg.cloud, 1.0, None, None, catalog, grid,
                                 None, scenes_override=[s for s in scenes if s.obs_date in days], extra_msgs=[])
            obs = W.classify_period(pe.obs, cfg.water, clean=cfg.clean, res=cfg.s2.res_m,
                                    seed=P._river_seed(route, poly, grid, cfg.clean.seed_m))
        except s2.ImageryError as e:
            failed.append(f"{sid}: {e}")
            continue
        if not obs:
            continue
        seen = np.any([o.valid for o in obs], axis=0)
        wet = np.any([o.water & o.valid for o in obs], axis=0)
        inside = s2.polygon_mask(poly, grid) & seen
        part = np.where(inside, np.where(wet, 2, 1), 0).astype(np.uint8)
        dst = state[r0:r0 + h, c0:c0 + w]
        np.maximum(dst, part[gr:gr + h, gc:gc + w], out=dst)
        used.update(str(o.obs_date) for o in obs)

    out = run_dir / "rasters" / RASTER
    ds = gdal.GetDriverByName("GTiff").Create(str(out), classes.RasterXSize, classes.RasterYSize, 1, gdal.GDT_Byte,
                                             ["COMPRESS=DEFLATE", "TILED=YES"])
    ds.SetGeoTransform(gt)
    ds.SetProjection(classes.GetProjection())
    ds.GetRasterBand(1).WriteArray(state)
    ds = None
    new_mask = band.ReadAsArray() == W.NEW_INUNDATION
    classes = None
    n_new = int(new_mask.sum())
    n_seen, n_wet = int((new_mask & (state > 0)).sum()), int((new_mask & (state == 2)).sum())
    res_km2 = gt[1] * gt[1] / 1e6
    data = {"dates": sorted(used), "checked": today.isoformat(), "radar_km2": round(n_new * res_km2, 4),
            "seen_pct": round(100.0 * n_seen / n_new, 1) if n_new else 0.0,
            "water_pct": round(100.0 * n_wet / n_seen, 1) if n_seen else 0.0,
            "confirmed_km2": round(n_wet * res_km2, 4), "failed": failed}
    data["text"] = sentence(data)                 # the panel shows it without importing the engine
    (run_dir / "report").mkdir(exist_ok=True)
    (run_dir / "report" / "confirm.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data
