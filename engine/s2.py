"""Sentinel-2 L2A: STAC search, windowed reading, cache, preprocessing, per-date mosaics
and temporal composites on one common 10 m grid.

Raster I/O uses osgeo.gdal (the same GDAL that QGIS uses) so the engine can also run
inside QGIS without a second, conflicting GDAL. Data come from the Microsoft Planetary
Computer; nothing is read that is not requested, and nothing is invented: a failed read
raises or is reported, it is never replaced by fill values.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import geopandas as gpd
import numpy as np
from osgeo import gdal, ogr, osr
from scipy import ndimage

from . import compat, guard
from shapely.geometry import shape
from . import monitor

gdal.UseExceptions()

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-2-l2a"
# band_id order used in the product metadata offset list (L2A has B10 in the list but not in the data)
_BAND_IDS = ["B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B09", "B10", "B11", "B12"]
NATIVE_20M = {"B05", "B06", "B07", "B8A", "B11", "B12", "SCL"}

SCL_NAMES = {0: "no data", 1: "saturated/defective", 2: "dark area", 3: "cloud shadow", 4: "vegetation",
             5: "not vegetated", 6: "water", 7: "unclassified", 8: "cloud medium prob.",
             9: "cloud high prob.", 10: "thin cirrus", 11: "snow/ice"}


class Cancelled(Exception):
    """Raised when the caller's cancel callback returns True."""


class DateRangeError(ValueError):
    pass


class ImageryError(RuntimeError):
    """Imagery could not be found or read. The message says why."""


# ---------------------------------------------------------------- configuration

@dataclass(frozen=True)
class S2Config:
    bands: tuple = ("B02", "B03", "B04", "B08", "B11", "B12")
    res_m: float = 10.0
    max_scene_cloud_pct: float = 100.0     # item-level filter; corridor cloud is measured separately
    swir_resample: str = "bilinear"        # 20 m -> 10 m grid. This does NOT add real detail.
    retries: int = 3
    http_timeout_s: int = 60
    workers: int = 6                       # parallel band reads per scene


@dataclass(frozen=True)
class CloudMaskConfig:
    invalid_scl: tuple = (0, 1, 3, 8, 9, 10)   # no data, saturated, shadow, cloud med/high, thin cirrus
    improved: bool = False                      # grow cloud/shadow/cirrus mask by dilate_px
    dilate_px: int = 3                          # 3 px = 30 m at 10 m; used only when improved
    snow_invalid: bool = False                  # class 11


# ---------------------------------------------------------------- grid

@dataclass(frozen=True)
class Grid:
    crs: str
    x0: float          # left
    y0: float          # top
    res: float
    nx: int
    ny: int

    @classmethod
    def from_geom(cls, geom, crs: str, res: float = 10.0) -> "Grid":
        minx, miny, maxx, maxy = geom.bounds
        x0, y0 = np.floor(minx / res) * res, np.ceil(maxy / res) * res
        x1, y1 = np.ceil(maxx / res) * res, np.floor(miny / res) * res
        return cls(crs, float(x0), float(y0), float(res), int(round((x1 - x0) / res)), int(round((y0 - y1) / res)))

    @property
    def bounds(self):                 # minx, miny, maxx, maxy
        return (self.x0, self.y0 - self.ny * self.res, self.x0 + self.nx * self.res, self.y0)

    @property
    def transform(self):
        return (self.x0, self.res, 0.0, self.y0, 0.0, -self.res)

    def key(self) -> str:
        return hashlib.sha1(repr((self.crs, self.x0, self.y0, self.res, self.nx, self.ny)).encode()).hexdigest()[:12]


def write_geotiff(path: Path, arrays: np.ndarray | list, grid: Grid, nodata=None, dtype=None,
                  descriptions: list[str] | None = None, overviews: str | None = None) -> Path:
    arr = np.asarray(arrays)
    if arr.ndim == 2:
        arr = arr[None]
    gdt = {np.dtype("uint8"): gdal.GDT_Byte, np.dtype("uint16"): gdal.GDT_UInt16,
           np.dtype("float32"): gdal.GDT_Float32, np.dtype("int16"): gdal.GDT_Int16}[np.dtype(dtype or arr.dtype)]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.tif")
    ds = gdal.GetDriverByName("GTiff").Create(str(tmp), grid.nx, grid.ny, arr.shape[0], gdt,
                                              ["COMPRESS=DEFLATE", "TILED=YES"])
    ds.SetGeoTransform(grid.transform)
    srs = osr.SpatialReference(); srs.SetFromUserInput(grid.crs)
    ds.SetProjection(srs.ExportToWkt())
    for i in range(arr.shape[0]):
        b = ds.GetRasterBand(i + 1)
        b.WriteArray(arr[i])
        if nodata is not None:
            b.SetNoDataValue(nodata)
        if descriptions:
            b.SetDescription(descriptions[i])
    ds.FlushCache()
    if overviews:                       # "NEAREST" for class rasters, "AVERAGE" for imagery
        ds.BuildOverviews(overviews, [2, 4, 8, 16, 32])
    ds = None
    os.replace(tmp, path)
    return path


def polygon_mask(geom, grid: Grid) -> np.ndarray:
    """Boolean raster of pixels whose centre lies inside geom."""
    drv = ogr.GetDriverByName("Memory")
    src = drv.CreateDataSource("m")
    srs = osr.SpatialReference(); srs.SetFromUserInput(grid.crs)
    lyr = src.CreateLayer("p", srs, ogr.wkbMultiPolygon)
    f = ogr.Feature(lyr.GetLayerDefn()); f.SetGeometry(ogr.CreateGeometryFromWkb(geom.wkb)); lyr.CreateFeature(f)
    ds = gdal.GetDriverByName("MEM").Create("", grid.nx, grid.ny, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(grid.transform); ds.SetProjection(srs.ExportToWkt())
    gdal.RasterizeLayer(ds, [1], lyr, burn_values=[1])
    return ds.GetRasterBand(1).ReadAsArray().astype(bool)


# ---------------------------------------------------------------- dates / search

def check_dates(start: date, end: date, today: Optional[date] = None) -> dict:
    """Validate a date range. Any historical range is allowed; future ranges are flagged.

    status: 'ok' | 'partly_future' (end after today: later dates have no imagery yet)
            | 'future' (nothing can be retrieved yet; save the configuration and run later).
    """
    today = today or datetime.now(timezone.utc).date()
    if start > end:
        raise DateRangeError(f"Start date {start} is after end date {end}.")
    if start > today:
        return {"status": "future", "message":
                f"{start} to {end} is in the future (today is {today}). Imagery is not available yet. "
                "Save the configuration and run it after the dates have passed."}
    if end > today:
        return {"status": "partly_future", "message":
                f"The range ends on {end}, after today ({today}). Only imagery up to today can be found, "
                "and the newest scenes may not be published yet."}
    return {"status": "ok", "message": ""}


def save_run_config(path: Path, config: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    config = dict(config, saved_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  status="saved_for_later_execution")
    path.write_text(json.dumps(config, indent=2, default=str), encoding="utf-8")
    return path


@dataclass
class Scene:
    item: object                    # stac.Item (addresses signed)
    id: str
    obs_date: date
    datetime_utc: str
    tile: str
    platform: str
    cloud_pct: float                # item-level, whole tile
    baseline: str
    footprint_cover_pct: float      # share of the region inside the item footprint (not valid pixels)


def open_catalog(timeout: int = 60):
    from . import stac
    return stac.Catalog(STAC_URL, timeout=timeout)


def search_scenes(region, crs: str, start: date, end: date, cfg: S2Config = S2Config(),
                  catalog=None, today: Optional[date] = None) -> tuple[list[Scene], dict]:
    """Find Sentinel-2 L2A scenes intersecting `region` (a shapely geometry in `crs`).

    Returns (scenes sorted newest first, info). info['status'] comes from check_dates and
    info['messages'] lists anything the user should know (e.g. nothing found).
    """
    info = check_dates(start, end, today)
    info["messages"] = [info["message"]] if info["message"] else []
    if info["status"] == "future":
        return [], info
    region_ll = gpd.GeoSeries([region], crs=crs).to_crs(4326).iloc[0]
    catalog = catalog or open_catalog(cfg.http_timeout_s)
    last = None
    for attempt in range(cfg.retries):
        try:
            items = list(catalog.search(collections=[COLLECTION], intersects=region_ll.__geo_interface__,
                                        datetime=f"{start.isoformat()}/{end.isoformat()}").items())
            last = None
            break
        except Exception as e:  # network / service errors: retry with back-off
            last = e
            time.sleep(2 ** attempt)
    if last is not None:
        raise ImageryError(f"STAC search failed after {cfg.retries} attempts: {last}")
    scenes = []
    for it in items:
        cloud = float(it.properties.get("eo:cloud_cover", np.nan))
        if cloud > cfg.max_scene_cloud_pct:
            continue
        fp = gpd.GeoSeries([shape(it.geometry)], crs=4326).to_crs(crs).iloc[0]
        cover = 100.0 * fp.intersection(region).area / region.area
        dt = it.properties["datetime"]
        scenes.append(Scene(it, it.id, datetime.fromisoformat(dt.replace("Z", "+00:00")).date(), dt[:19],
                            str(it.properties.get("s2:mgrs_tile", "")), str(it.properties.get("platform", "")),
                            cloud, str(it.properties.get("s2:processing_baseline", "")), round(cover, 1)))
    scenes = [s for s in scenes if s.footprint_cover_pct > 0]
    scenes.sort(key=lambda s: (s.obs_date, s.tile), reverse=True)
    if not scenes:
        info["messages"].append(f"No Sentinel-2 L2A scenes found for {start} to {end} over this area. "
                                "Try a different date range.")
    return scenes, info


def scenes_table(scenes: list[Scene], region=None, crs: str | None = None):
    """One row per acquisition date: tiles, platforms, mean tile cloud %, combined footprint cover %."""
    import pandas as pd
    rows = []
    for d in sorted({s.obs_date for s in scenes}, reverse=True):
        g = [s for s in scenes if s.obs_date == d]
        row = {"date": d, "scenes": len(g), "tiles": ",".join(sorted(s.tile for s in g)),
               "platforms": ",".join(sorted({s.platform for s in g})),
               "tile_cloud_mean_pct": round(float(np.mean([s.cloud_pct for s in g])), 1),
               "tile_cloud_max_pct": round(float(np.max([s.cloud_pct for s in g])), 1)}
        if region is not None:
            fp = gpd.GeoSeries([shape(s.item.geometry) for s in g], crs=4326).to_crs(crs).pipe(compat.union_all)
            row["footprint_cover_pct"] = round(100.0 * fp.intersection(region).area / region.area, 1)
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- reading + cache

def _gdal_opts(cfg: S2Config):
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")
    gdal.SetConfigOption("GDAL_HTTP_TIMEOUT", str(cfg.http_timeout_s))
    gdal.SetConfigOption("GDAL_HTTP_CONNECTTIMEOUT", "20")
    gdal.SetConfigOption("GDAL_HTTP_LOW_SPEED_TIME", "45")        # a stalled read is dropped and retried
    gdal.SetConfigOption("GDAL_HTTP_LOW_SPEED_LIMIT", "500")
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF,.tiff")          # Sentinel-1 files end in .tiff


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise Cancelled()


def read_band(scene: Scene, band: str, grid: Grid, cache_dir: Path, cfg: S2Config = S2Config(),
              cancel: Optional[Callable[[], bool]] = None) -> np.ndarray:
    """Return the raw DN array of one band, warped to `grid`. Cached on disk (uint16, SCL uint8)."""
    cache = Path(cache_dir) / "s2" / grid.key() / f"{scene.id}_{band}.tif"
    if cache.exists():
        monitor.used(cache)
        ds = gdal.Open(str(cache)); arr = ds.GetRasterBand(1).ReadAsArray(); ds = None
        return arr
    if band not in scene.item.assets:
        raise ImageryError(f"Scene {scene.id} has no asset {band}.")
    _gdal_opts(cfg)
    href = scene.item.assets[band].href
    resample = "near" if band == "SCL" else (cfg.swir_resample if band in NATIVE_20M else "near")
    gdt = gdal.GDT_Byte if band == "SCL" else gdal.GDT_UInt16
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".part.tif")
    err = None
    for attempt in range(cfg.retries):
        _check_cancel(cancel)
        try:
            opts = gdal.WarpOptions(format="GTiff", outputBounds=grid.bounds, xRes=grid.res, yRes=grid.res,
                                    dstSRS=grid.crs, resampleAlg=resample, srcNodata=0, dstNodata=0,
                                    outputType=gdt, creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
            if tmp.exists():                     # left by a try that was cut off
                tmp.unlink()
            with guard.reading(f"{band} {scene.obs_date}"):
                out = gdal.Warp(str(tmp), "/vsicurl/" + href, options=opts)
                out = None
            os.replace(tmp, cache)
            monitor.downloaded(cache)
            ds = gdal.Open(str(cache)); arr = ds.GetRasterBand(1).ReadAsArray(); ds = None
            return arr
        except Exception as e:
            err = e
            if tmp.exists():
                tmp.unlink()
            time.sleep(2 ** attempt)
    raise ImageryError(f"Could not read {band} of {scene.id} after {cfg.retries} attempts: {err}")


def reflectance_params(scene: Scene, cache_dir: Path, cfg: S2Config = S2Config()) -> dict:
    """Quantification value and per-band additive offset (DN) from the product's own metadata XML."""
    p = Path(cache_dir) / "s2" / "meta" / f"{scene.id}.json"
    if p.exists():
        return json.loads(p.read_text())
    from . import stac
    href = scene.item.assets["product-metadata"].href
    out = parse_radiometry(stac.get_text(href, cfg.http_timeout_s), scene.id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out))
    return out


def parse_radiometry(xml: str, scene_id: str = "") -> dict:
    q = re.search(r"<BOA_QUANTIFICATION_VALUE[^>]*>\s*([\d.]+)", xml)
    if not q:
        raise ImageryError(f"No BOA quantification value in metadata of {scene_id}; refusing to guess a scale.")
    offs = {int(m.group(1)): float(m.group(2)) for m in
            re.finditer(r'<BOA_ADD_OFFSET band_id="(\d+)">\s*(-?[\d.]+)', xml)}
    out = {"quantification": float(q.group(1)), "offset_dn": {_BAND_IDS[i]: v for i, v in offs.items() if i < len(_BAND_IDS)}}
    if not out["offset_dn"]:
        out["offset_dn"] = {b: 0.0 for b in _BAND_IDS}   # older products carry no offset list
    return out


# ---------------------------------------------------------------- preprocessing

@dataclass
class SceneData:
    scene: Scene
    refl: dict                 # band -> float32 (NaN where the pixel is unusable)
    scl: np.ndarray            # uint8
    valid: np.ndarray          # bool: usable for water analysis
    masked: np.ndarray         # bool: cloud / shadow / cirrus (after optional dilation)
    nodata: np.ndarray         # bool: outside the scene or defective


def scl_masks(scl: np.ndarray, cm: CloudMaskConfig = CloudMaskConfig()):
    bad = np.isin(scl, cm.invalid_scl)
    if cm.snow_invalid:
        bad |= scl == 11
    cloudy = np.isin(scl, (3, 8, 9, 10))
    if cm.improved and cm.dilate_px > 0:
        cloudy = ndimage.binary_dilation(cloudy, structure=ndimage.generate_binary_structure(2, 2),
                                         iterations=cm.dilate_px)
        bad |= cloudy
    nodata = scl == 0
    return bad, cloudy, nodata


def load_scene(scene: Scene, grid: Grid, cache_dir: Path, cfg: S2Config = S2Config(),
               cm: CloudMaskConfig = CloudMaskConfig(), cancel=None) -> SceneData:
    from concurrent.futures import ThreadPoolExecutor
    names = ["SCL"] + list(cfg.bands)
    with ThreadPoolExecutor(max_workers=max(1, cfg.workers)) as ex:
        futs = {b: ex.submit(read_band, scene, b, grid, cache_dir, cfg, cancel) for b in names}
        arrays = {b: f.result() for b, f in futs.items()}
    scl = arrays["SCL"]
    params = reflectance_params(scene, cache_dir, cfg)
    bad, cloudy, nodata = scl_masks(scl, cm)
    refl, dn_zero = {}, np.zeros(scl.shape, bool)
    for b in cfg.bands:
        dn = arrays[b]
        z = dn == 0
        dn_zero |= z
        r = (dn.astype(np.float32) + params["offset_dn"].get(b, 0.0)) / params["quantification"]
        r[z] = np.nan
        refl[b] = r
    nodata = nodata | dn_zero
    valid = ~bad & ~dn_zero
    for b in refl:
        refl[b][~valid] = np.nan
    return SceneData(scene, refl, scl, valid, cloudy & ~nodata, nodata)


@dataclass
class DateObservation:
    obs_date: date
    scene_ids: list
    refl: dict
    valid: np.ndarray
    masked: np.ndarray


def mosaic_by_date(scenes: list[SceneData]) -> list[DateObservation]:
    """Merge tiles of the same acquisition date into one observation (lowest-cloud tile fills first).

    A pixel is valid if any same-day tile has a valid value there. Several tiles on one
    day are the same satellite pass, so they count as ONE observation.
    """
    out = []
    for d in sorted({s.scene.obs_date for s in scenes}):
        grp = sorted([s for s in scenes if s.scene.obs_date == d], key=lambda s: s.scene.cloud_pct)
        shape_ = grp[0].valid.shape
        refl = {b: np.full(shape_, np.nan, np.float32) for b in grp[0].refl}
        valid = np.zeros(shape_, bool)
        masked = np.zeros(shape_, bool)
        for s in grp:
            take = s.valid & ~valid
            for b in refl:
                refl[b][take] = s.refl[b][take]
            valid |= s.valid
        for s in grp:
            masked |= s.masked
        masked &= ~valid
        out.append(DateObservation(d, [s.scene.id for s in grp], refl, valid, masked))
    return out


@dataclass
class Composite:
    refl: dict                 # band -> median over valid observations (NaN where none)
    count: np.ndarray          # uint8: number of valid observation dates per pixel
    dates: list
    scene_ids: list


def composite(obs: list[DateObservation], bands) -> Composite:
    if not obs:
        raise ImageryError("No observations to composite.")
    shape_ = obs[0].valid.shape
    count = np.sum([o.valid for o in obs], axis=0).astype(np.uint8)
    refl = {}
    for b in bands:
        stack = np.stack([o.refl[b] for o in obs])
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                refl[b] = np.nanmedian(stack, axis=0).astype(np.float32)
    return Composite(refl, count, [o.obs_date for o in obs], [i for o in obs for i in o.scene_ids])


def valid_coverage_pct(valid: np.ndarray, region_mask: np.ndarray) -> float:
    n = int(region_mask.sum())
    return float("nan") if n == 0 else round(100.0 * float((valid & region_mask).sum()) / n, 2)


# ---------------------------------------------------------------- period pipeline

def limit_dates(scenes: list[Scene], region, crs: str, max_dates: int):
    """Keep the max_dates most promising acquisition dates (highest footprint cover of the region, then
    lowest mean tile cloud). Returns (scenes, note). A speed/size control; the note records what was dropped."""
    dates = sorted({s.obs_date for s in scenes})
    if len(dates) <= max_dates:
        return scenes, ""

    def score(d):
        g = [s for s in scenes if s.obs_date == d]
        fp = gpd.GeoSeries([shape(s.item.geometry) for s in g], crs=4326).to_crs(crs).pipe(compat.union_all)
        return (-fp.intersection(region).area / region.area, float(np.mean([s.cloud_pct for s in g])))

    keep = set(sorted(dates, key=score)[:max_dates])
    return ([s for s in scenes if s.obs_date in keep],
            f"Limited to {max_dates} of {len(dates)} dates (best footprint cover, then lowest cloud); "
            f"dropped: {', '.join(str(d) for d in dates if d not in keep)}.")


def pick_clear_scenes(scenes: list[Scene], region, crs: str, cache_dir: Path, cfg: S2Config = S2Config(),
                      cm: CloudMaskConfig = CloudMaskConfig(), target_clear_pct: float = 90.0, max_dates: int = 3,
                      cancel=None, scl_res_m: float = 20.0):
    """Fast event-date choice: read only the small scene-classification (SCL) band of every candidate date, measure how
    much of the region is clear on each (no cloud, shadow, cirrus; data present), then keep the cleanest date and, only
    while the clear area is still below target_clear_pct, add the date that fills most of the remaining gap (up to
    max_dates). Ties go to the most recent date. Only the chosen dates' bands are downloaded afterwards.
    Returns (chosen scenes, table rows [{date, clear_pct, chosen, adds_pct}], note)."""
    if not scenes:
        return [], [], ""
    g = Grid.from_geom(region, crs, scl_res_m)
    rm = polygon_mask(region, g)
    n = max(int(rm.sum()), 1)
    by_date: dict = {}
    for sc in scenes:
        by_date.setdefault(sc.obs_date, []).append(sc)
    cand = []
    for d, grp in by_date.items():
        _check_cancel(cancel)
        clear = np.zeros(rm.shape, bool)
        for sc in grp:
            try:
                scl = read_band(sc, "SCL", g, cache_dir, cfg, cancel)
            except ImageryError:
                continue
            bad, _, nodata = scl_masks(scl, cm)
            clear |= ~bad & ~nodata
        clear &= rm
        cand.append({"date": d, "scenes": grp, "clear": clear, "clear_pct": 100.0 * float(clear.sum()) / n})
    cand.sort(key=lambda c: (round(c["clear_pct"], 1), c["date"]), reverse=True)      # cleanest first, ties: most recent
    chosen, cum = [], np.zeros(rm.shape, bool)
    remaining = list(cand)
    while remaining and len(chosen) < max_dates:
        if chosen:
            gains = [(float((c["clear"] & ~cum).sum()) * 100.0 / n, i) for i, c in enumerate(remaining)]
            gain, i = max(gains)
            if gain < 1.0:
                break
            pick = remaining.pop(i)
        else:
            pick = remaining.pop(0)
        chosen.append(pick)
        cum |= pick["clear"]
        if 100.0 * float(cum.sum()) / n >= target_clear_pct:
            break
    ids = {id(c) for c in chosen}
    rows = [{"date": str(c["date"]), "clear_pct": round(c["clear_pct"], 1), "chosen": id(c) in ids} for c in cand]
    note = (f"Checked {len(cand)} acquisition dates by their scene classification; using "
            f"{', '.join(str(c['date']) for c in chosen)} (together {100.0 * float(cum.sum()) / n:.0f}% clear).")
    return [sc for c in chosen for sc in c["scenes"]], rows, note


@dataclass
class PeriodResult:
    label: str
    start: date
    end: date
    grid: Grid
    composite: Optional[Composite]
    observations: list           # list of dict rows (per date)
    messages: list = field(default_factory=list)
    obs: list = field(default_factory=list)      # DateObservation objects that were used


def build_period(label: str, region, crs: str, start: date, end: date, cache_dir: Path,
                 cfg: S2Config = S2Config(), cm: CloudMaskConfig = CloudMaskConfig(),
                 min_valid_cover_pct: float = 0.0, progress: Optional[Callable[[str, float], None]] = None,
                 cancel=None, catalog=None, grid: Optional[Grid] = None,
                 max_dates: Optional[int] = None, scenes_override: Optional[list] = None,
                 extra_msgs: Optional[list] = None) -> PeriodResult:
    """Search, read, mask, mosaic by date and composite one period over `region`.

    Dates whose valid coverage of the region is below min_valid_cover_pct are skipped and listed.
    scenes_override: use exactly these scenes (already searched and chosen, see pick_clear_scenes) instead of searching.
    """
    grid = grid or Grid.from_geom(region, crs, cfg.res_m)
    say = progress or (lambda m, f: None)
    if scenes_override is None:
        scenes, info = search_scenes(region, crs, start, end, cfg, catalog)
        msgs = list(info["messages"])
    else:
        scenes, msgs = list(scenes_override), []
    msgs += list(extra_msgs or [])
    if not scenes:
        return PeriodResult(label, start, end, grid, None, [], msgs)
    rmask = polygon_mask(region, grid)
    if max_dates and scenes_override is None:
        scenes, note = limit_dates(scenes, region, crs, max_dates)
        if note:
            msgs.append(note)
    loaded: list[SceneData] = []
    for i, sc in enumerate(scenes):
        _check_cancel(cancel)
        say(f"{label}: reading {sc.id}", i / len(scenes))
        try:
            with monitor.image(i + 1, len(scenes), sc.obs_date, "s2"):
                loaded.append(load_scene(sc, grid, cache_dir, cfg, cm, cancel))
        except Cancelled:
            raise
        except ImageryError as e:
            msgs.append(str(e))
    if not loaded:
        msgs.append("All scenes failed to read.")
        return PeriodResult(label, start, end, grid, None, [], msgs)
    obs = mosaic_by_date(loaded)
    rows, keep = [], []
    for o in obs:
        cov = valid_coverage_pct(o.valid, rmask)
        cloud = valid_coverage_pct(o.masked, rmask)
        usable = cov >= min_valid_cover_pct and cov > 0
        rows.append({"date": o.obs_date.isoformat(), "scene_ids": ";".join(o.scene_ids),
                     "valid_cover_pct": cov, "cloud_masked_pct": cloud,
                     "used": usable})
        if usable:
            keep.append(o)
        else:
            msgs.append(f"{o.obs_date}: skipped, valid coverage {cov}% < {min_valid_cover_pct}%.")
    if not keep:
        msgs.append("No observation date reached the minimum valid coverage.")
        return PeriodResult(label, start, end, grid, None, rows, msgs)
    comp = composite(keep, cfg.bands)
    say(f"{label}: done", 1.0)
    return PeriodResult(label, start, end, grid, comp, rows, msgs, obs=keep)


def save_period(res: PeriodResult, out_dir: Path) -> dict:
    """Write composite bands, true-colour preview, count raster and observation table."""
    import pandas as pd
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(res.observations).to_csv(out_dir / f"{res.label}_observations.csv", index=False)
    files = {"observations": str(out_dir / f"{res.label}_observations.csv")}
    if res.composite is None:
        return files
    c = res.composite
    bands = list(c.refl)
    files["bands"] = str(write_geotiff(out_dir / f"{res.label}_reflectance.tif",
                                       np.stack([c.refl[b] for b in bands]), res.grid, nodata=float("nan"),
                                       descriptions=bands))
    files["count"] = str(write_geotiff(out_dir / f"{res.label}_valid_obs_count.tif", c.count, res.grid, nodata=0))
    if all(b in c.refl for b in ("B04", "B03", "B02")):
        rgb = np.stack([c.refl[b] for b in ("B04", "B03", "B02")])
        rgb8 = np.clip(np.nan_to_num(rgb, nan=0.0) / 0.3, 0, 1) * 254 + 1
        rgb8[:, np.isnan(rgb[0])] = 0
        files["truecolor"] = str(write_geotiff(out_dir / f"{res.label}_truecolor.tif", rgb8.astype(np.uint8),
                                               res.grid, nodata=0, descriptions=["R", "G", "B"]))
    return files
