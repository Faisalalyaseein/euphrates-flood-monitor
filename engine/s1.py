"""Sentinel-1 (radar) water, for the days when clouds hide the river from Sentinel-2.

Source: Planetary Computer collection sentinel-1-rtc (terrain-corrected backscatter, VV, 10 m).

Radar passes through clouds. Calm water reflects the pulse away from the satellite, so it looks dark.
Limits that the report has to say: smooth bare ground, tarmac and radar shadow can look like water; wind roughens
water so it can be missed; water under palms or reeds is often not seen.

Because the brightness of a surface depends on the viewing angle, change is measured only between images of the
SAME orbit: every flood pass is compared with baseline passes of its own relative orbit. Ground that looks like water
in both is "baseline water", never new inundation. A pixel counts as new only if it also became clearly darker, and
as receded only if it became clearly brighter (drop_db), so speckle around the threshold changes nothing.

The threshold was tuned on the Euphrates below Haditha (four 10 km sections) against Sentinel-2 water one day apart
(23 and 24 November 2026). That is agreement with an optical classification, not a field validation.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import geopandas as gpd
import numpy as np
from osgeo import gdal
from scipy import ndimage
from shapely.geometry import mapping, shape

from . import compat, guard, s2, water as W
from . import monitor

COLLECTION = "sentinel-1-rtc"
NODATA = -32768.0


@dataclass(frozen=True)
class S1Config:
    band: str = "vv"
    threshold_db: float = -16.0      # darker than this is water
    near_db: float = 1.0             # within this of the threshold the pixel is "uncertain"
    drop_db: float = 3.0             # new water must also be this much darker than in the baseline
    speckle_px: int = 5              # median filter window against radar speckle
    max_dates_event: int = 6         # passes per section in the flood period
    max_dates_baseline: int = 4      # passes per orbit in a baseline range
    single_date_passes: int = 3         # one comparison date: the median of the last passes of each orbit up to it,
    single_date_window_days: int = 36   # looking back this far (one pass alone made more wrong patches, see confirm.py)


@dataclass
class Scene:
    item: object                     # stac.Item (addresses signed)
    id: str
    obs_date: date
    datetime_utc: str
    orbit: int                       # relative orbit: same number = same viewing geometry
    direction: str                   # ascending | descending
    platform: str


@dataclass
class Pass:
    """One overpass over the section grid (all its frames mosaicked), filtered, in dB."""
    obs_date: date
    orbit: int
    direction: str
    scene_ids: list
    db: np.ndarray


@dataclass
class Result:
    event: list = field(default_factory=list)          # [Pass]
    baseline: dict = field(default_factory=dict)       # orbit -> (median dB, [dates], [ids])
    observations: list = field(default_factory=list)   # rows for the observations table
    messages: list = field(default_factory=list)


def search(region, crs: str, start: date, end: date, catalog=None, today: Optional[date] = None) -> list[Scene]:
    """Scenes touching `region` (shapely geometry in `crs`) between the two dates, newest first."""
    info = s2.check_dates(start, end, today)
    if info["status"] == "future":
        return []
    catalog = catalog or s2.open_catalog()
    geo = mapping(gpd.GeoSeries([region], crs=crs).to_crs(4326).iloc[0])
    out = []
    try:
        items = list(catalog.search(collections=[COLLECTION], intersects=geo, datetime=f"{start}/{end}").items())
    except Exception as e:
        raise s2.ImageryError(f"Sentinel-1 search failed: {e}")
    for it in items:
        p = it.properties
        when = str(p.get("datetime", ""))
        out.append(Scene(it, it.id, datetime.fromisoformat(when[:10]).date(), when, int(p.get("sat:relative_orbit", -1)),
                         str(p.get("sat:orbit_state", "")), str(p.get("platform", ""))))
    out.sort(key=lambda s: s.datetime_utc, reverse=True)
    return out


def dates_table(scenes: list[Scene], region, crs: str) -> list[dict]:
    """One row per (date, orbit): share of the region inside the image footprints."""
    rows = []
    for d, o in sorted({(s.obs_date, s.orbit) for s in scenes}, reverse=True):
        g = [s for s in scenes if s.obs_date == d and s.orbit == o]
        fp = compat.union_all(gpd.GeoSeries([shape(s.item.geometry) for s in g], crs=4326).to_crs(crs))
        rows.append({"date": d, "orbit": o, "direction": g[0].direction,
                     "cover_pct": round(100.0 * fp.intersection(region).area / max(region.area, 1e-9), 1)})
    return rows


def read_vv(scene: Scene, grid: s2.Grid, cache_dir: Path, cfg: S1Config, s2cfg: s2.S2Config, cancel=None) -> np.ndarray:
    """Linear backscatter of one scene on `grid` (float32, NaN where there is no data). Cached on disk."""
    cache = Path(cache_dir) / "s1" / grid.key() / f"{scene.id}_{cfg.band}.tif"
    if cache.exists():
        monitor.used(cache)
    else:
        if cfg.band not in scene.item.assets:
            raise s2.ImageryError(f"Scene {scene.id} has no {cfg.band} band.")
        s2._gdal_opts(s2cfg)
        href = scene.item.assets[cfg.band].href
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".part.tif")
        err = None
        for attempt in range(s2cfg.retries):
            s2._check_cancel(cancel)
            try:
                opts = gdal.WarpOptions(format="GTiff", outputBounds=grid.bounds, xRes=grid.res, yRes=grid.res,
                                        dstSRS=grid.crs, resampleAlg="near", srcNodata=NODATA, dstNodata=NODATA,
                                        outputType=gdal.GDT_Float32, creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
                if tmp.exists():                     # left by a try that was cut off
                    tmp.unlink()
                with guard.reading(f"radar {scene.obs_date}"):
                    out = gdal.Warp(str(tmp), "/vsicurl/" + href, options=opts)
                    out = None
                os.replace(tmp, cache)
                monitor.downloaded(cache)
                break
            except Exception as e:
                err = e
                if tmp.exists():
                    tmp.unlink()
                time.sleep(2 ** attempt)
        else:
            raise s2.ImageryError(f"Could not read {scene.id} after {s2cfg.retries} attempts: {err}")
    ds = gdal.Open(str(cache))
    a = ds.GetRasterBand(1).ReadAsArray().astype(np.float32)
    ds = None
    a[~(a > 0)] = np.nan
    return a


def to_db(linear: np.ndarray, speckle_px: int) -> np.ndarray:
    """Median filter against speckle, then decibels. NaN stays NaN."""
    ok = np.isfinite(linear)
    if not ok.any():
        return np.full(linear.shape, np.nan, np.float32)
    filled = np.where(ok, linear, np.median(linear[ok]))
    if speckle_px > 1:
        filled = ndimage.median_filter(filled, speckle_px)
    out = 10.0 * np.log10(np.maximum(filled, 1e-6)).astype(np.float32)
    out[~ok] = np.nan
    return out


def make_passes(scenes: list[Scene], grid, cache_dir, cfg: S1Config, s2cfg, cancel=None, messages: Optional[list] = None) -> list[Pass]:
    """Mosaic the frames of each overpass (date and orbit) and filter. Empty passes are dropped."""
    out, done = [], 0
    for d, o in sorted({(s.obs_date, s.orbit) for s in scenes}):
        a, ids, direction = None, [], ""
        for sc in [s for s in scenes if s.obs_date == d and s.orbit == o]:
            done += 1
            try:
                with monitor.image(done, len(scenes), d, "s1"):
                    b = read_vv(sc, grid, cache_dir, cfg, s2cfg, cancel)
            except s2.ImageryError as e:
                if messages is not None:
                    messages.append(str(e))
                continue
            a = b if a is None else np.where(np.isfinite(a), a, b)
            ids.append(sc.id)
            direction = sc.direction
        if a is not None and np.isfinite(a).any():
            out.append(Pass(d, o, direction, ids, to_db(a, cfg.speckle_px)))
    return out


def baseline_dates(scenes: list[Scene], b0: date, b1: date, cfg: S1Config) -> list[date]:
    """Which dates of one orbit make the baseline. One comparison date: the last few passes up to it. A range: spread evenly."""
    days = sorted({s.obs_date for s in scenes if s.obs_date <= b1})
    if not days:
        return []
    if b0 == b1:
        return days[-max(cfg.single_date_passes, 1):]
    days = [d for d in days if d >= b0]
    n = cfg.max_dates_baseline
    if n and len(days) > n:
        days = [days[int(round(i * (len(days) - 1) / (n - 1)))] for i in range(n)] if n > 1 else days[-1:]
    return days


def load(region, crs: str, grid, baseline: tuple, event: tuple, cache_dir: Path, cfg: S1Config = S1Config(),
         s2cfg: s2.S2Config = s2.S2Config(), catalog=None, cancel=None, progress: Optional[Callable] = None,
         min_valid_cover_pct: float = 10.0) -> Result:
    """Flood passes and, for each of their orbits, the baseline of the same orbit."""
    say = progress or (lambda m, f: None)
    res = Result()
    catalog = catalog or s2.open_catalog(s2cfg.http_timeout_s)
    e0, e1 = event
    b0, b1 = baseline
    scenes = search(region, crs, e0, e1, catalog)
    if not scenes:
        res.messages.append(f"No Sentinel-1 scenes found {e0} to {e1}.")
        return res
    keys = sorted({(s.obs_date, s.orbit) for s in scenes}, reverse=True)[:cfg.max_dates_event]
    scenes = [s for s in scenes if (s.obs_date, s.orbit) in set(keys)]
    rmask = s2.polygon_mask(region, grid)
    n_region = max(int(rmask.sum()), 1)
    say("event: reading radar images", 0.1)
    for p in make_passes(scenes, grid, cache_dir, cfg, s2cfg, cancel, res.messages):
        cov = round(100.0 * float((np.isfinite(p.db) & rmask).sum()) / n_region, 2)
        usable = cov >= min_valid_cover_pct and cov > 0
        res.observations.append({"period": "event", "date": p.obs_date.isoformat(), "orbit": p.orbit,
                                 "scene_ids": ";".join(p.scene_ids), "valid_cover_pct": cov,
                                 "cloud_masked_pct": 0.0, "used": usable})
        if usable:
            res.event.append(p)
        else:
            res.messages.append(f"{p.obs_date}: skipped, valid coverage {cov}% < {min_valid_cover_pct}%.")
    if not res.event:
        res.messages.append("No Sentinel-1 pass of the flood period covers enough of the section.")
        return res

    first = b0 - timedelta(days=cfg.single_date_window_days) if b0 == b1 else b0
    last = b1
    base = [s for s in search(region, crs, first, last, catalog) if not (e0 <= s.obs_date <= e1)]   # never a flood day
    say("baseline: reading radar images", 0.5)
    for orbit in sorted({p.orbit for p in res.event}):
        mine = [s for s in base if s.orbit == orbit]
        days = baseline_dates(mine, b0, b1, cfg)
        ps = make_passes([s for s in mine if s.obs_date in set(days)], grid, cache_dir, cfg, s2cfg, cancel, res.messages)
        if not ps:
            res.messages.append(f"No baseline Sentinel-1 image of orbit {orbit} between {first} and {last}; "
                                "the flood images of that orbit are not used.")
            continue
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                med = np.nanmedian(np.stack([p.db for p in ps]), axis=0).astype(np.float32)
        res.baseline[orbit] = (med, [p.obs_date for p in ps], [i for p in ps for i in p.scene_ids])
        for p in ps:
            res.observations.append({"period": "baseline", "date": p.obs_date.isoformat(), "orbit": p.orbit,
                                     "scene_ids": ";".join(p.scene_ids),
                                     "valid_cover_pct": round(100.0 * float((np.isfinite(p.db) & rmask).sum()) / n_region, 2),
                                     "cloud_masked_pct": 0.0, "used": True})
    res.event = [p for p in res.event if p.orbit in res.baseline]
    say("radar: done", 1.0)
    return res


def classify(res: Result, cfg: S1Config = S1Config(), known_water: Optional[np.ndarray] = None,
             known_valid: Optional[np.ndarray] = None):
    """(flood observations by date, baseline observations by orbit, baseline water, baseline valid, baseline count).

    `known_water`: water already known from the stored optical reference. Where radar does not see it in the baseline
    (wind on the surface, reeds) it counts as water in both periods, so it can never turn into new inundation."""
    thr = cfg.threshold_db
    base_obs, waters, valids = [], [], []
    for orbit, (db, days, _ids) in sorted(res.baseline.items()):
        ok = np.isfinite(db)
        w = ok & (db < thr)
        o = W.ObsWater(days[-1], w, ok, ok & (np.abs(db - thr) <= cfg.near_db))
        base_obs.append(o); waters.append(w); valids.append(ok)
    bw = np.any(waters, axis=0)
    bv = np.any(valids, axis=0)
    bn = np.sum(valids, axis=0).astype(np.uint8)
    extra = np.zeros_like(bw)
    if known_water is not None:
        extra = known_water & (known_valid if known_valid is not None else known_water) & bv & ~bw
        bw = bw | extra

    by_date: dict = {}
    for p in res.event:
        base_db = res.baseline[p.orbit][0]
        ok = np.isfinite(p.db) & np.isfinite(base_db)
        water = ok & (p.db < thr)
        with np.errstate(invalid="ignore"):
            water &= bw | ((base_db - p.db) >= cfg.drop_db)                  # new water must have become clearly darker
            water |= ok & (base_db < thr) & ((p.db - base_db) < cfg.drop_db)  # and water only leaves if it became clearly brighter
        water |= extra & ok
        near = ok & (np.abs(p.db - thr) <= cfg.near_db)
        cur = by_date.get(p.obs_date)
        if cur is None:
            o = W.ObsWater(p.obs_date, water, ok, near)
            o.scene_ids = list(p.scene_ids)
            by_date[p.obs_date] = o
        else:                                   # two orbits on the same day count as one observation
            cur.water |= water; cur.valid |= ok; cur.near |= near; cur.scene_ids += p.scene_ids
    return [by_date[d] for d in sorted(by_date)], base_obs, bw, bv, bn


def picture(res: Result, obs_date) -> Optional[np.ndarray]:
    """Grey radar picture (3 bands, 0 = no data) of the given flood date, for the report map and the project."""
    ps = [p for p in res.event if p.obs_date == obs_date] or res.event[-1:]
    if not ps:
        return None
    db = ps[0].db
    for p in ps[1:]:
        db = np.where(np.isfinite(db), db, p.db)
    g = (np.clip((np.nan_to_num(db, nan=-25.0) + 25.0) / 25.0, 0, 1) * 254 + 1).astype(np.uint8)
    g[~np.isfinite(db)] = 0
    return np.stack([g, g, g])
