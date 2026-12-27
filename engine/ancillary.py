"""Terrain and land-cover masks from open data on the Microsoft Planetary Computer.

Why: dark roofs, tanks, shadows and wet ground away from the river were being classed as water (and as "new
inundation"). Floodwater from a river lies close to river level, so pixels far above the local river surface, or on steep
slopes, cannot be river flood; and built-up pixels are not mapped as water by this method. Both layers are free:
  - Copernicus DEM GLO-30 (collection cop-dem-glo-30), 30 m surface elevation
  - ESA WorldCover (collection esa-worldcover), 10 m land cover, class 50 = built-up
Height above the river ("HAND-like") = elevation minus the river-surface elevation at the nearest point of the centerline.
This is an approximation (the DEM is a surface model, accuracy a few metres), so the default limit is generous (10 m).
A mask that cannot be built (no network, no data) is reported, never silently skipped.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
from osgeo import gdal
from scipy import ndimage
from scipy.spatial import cKDTree
import shapely

from . import guard, s2

gdal.UseExceptions()
DEM_COLLECTION, WC_COLLECTION = "cop-dem-glo-30", "esa-worldcover"
WC_BUILTUP = 50


class AncillaryError(RuntimeError):
    pass


@dataclass(frozen=True)
class MaskConfig:
    use_terrain: bool = True
    max_height_above_river_m: float = 10.0     # pixels higher than this above the local river surface are excluded
    max_slope_deg: float = 12.0                # pixels on slopes steeper than this are excluded
    use_builtup: bool = True                   # ESA WorldCover class 50
    sample_step_m: float = 100.0               # spacing of the river-level samples along the centerline
    level_window: int = 7                      # river level = rolling median over this many samples


def _search_hrefs(catalog, collection: str, asset: str, region, crs: str, retries: int = 3) -> list[str]:
    ll = gpd.GeoSeries([region], crs=crs).to_crs(4326).iloc[0]
    last = None
    for k in range(retries):
        try:
            items = list(catalog.search(collections=[collection], intersects=ll.__geo_interface__).items())
            break
        except Exception as e:
            last, items = e, None
            time.sleep(2 ** k)
    if items is None:
        raise AncillaryError(f"STAC search for {collection} failed: {last}")
    if collection == WC_COLLECTION and items:
        ytag = lambda i: (i.properties.get("start_datetime") or str(i.datetime))[:4]
        years = sorted({ytag(i) for i in items})
        keep = years[-1]
        items = [i for i in items if ytag(i) == keep]
    hrefs = [i.assets[asset].href for i in items if asset in i.assets]
    if not hrefs:
        raise AncillaryError(f"No {collection} data over this area.")
    return hrefs


def _warp_to_grid(hrefs: list[str], grid: s2.Grid, out: Path, resample: str, dtype, cfg: s2.S2Config) -> np.ndarray:
    if out.exists():
        ds = gdal.Open(str(out)); a = ds.GetRasterBand(1).ReadAsArray(); ds = None
        return a
    s2._gdal_opts(cfg)
    out.parent.mkdir(parents=True, exist_ok=True)
    vrt = f"/vsimem/anc_{os.getpid()}_{abs(hash(str(out)))}.vrt"
    tmp = out.with_suffix(".part.tif")
    err = None
    for k in range(cfg.retries):
        try:
            if tmp.exists():                         # left by a try that was cut off
                tmp.unlink()
            with guard.reading(out.name):
                gdal.BuildVRT(vrt, ["/vsicurl/" + h for h in hrefs])
            opts = gdal.WarpOptions(format="GTiff", outputBounds=grid.bounds, xRes=grid.res, yRes=grid.res, dstSRS=grid.crs,
                                    resampleAlg=resample, outputType=dtype, creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
            with guard.reading(out.name):
                gdal.Warp(str(tmp), vrt, options=opts)
            os.replace(tmp, out)
            gdal.Unlink(vrt)
            ds = gdal.Open(str(out)); a = ds.GetRasterBand(1).ReadAsArray(); ds = None
            return a
        except Exception as e:
            err = e
            if tmp.exists():
                tmp.unlink()
            time.sleep(2 ** k)
    raise AncillaryError(f"Could not read {out.name}: {err}")


def read_dem(grid: s2.Grid, region, crs: str, cache_dir: Path, catalog, cfg: s2.S2Config) -> np.ndarray:
    hrefs = _search_hrefs(catalog, DEM_COLLECTION, "data", region, crs)
    a = _warp_to_grid(hrefs, grid, Path(cache_dir) / "anc" / f"{grid.key()}_dem.tif", "bilinear", gdal.GDT_Float32, cfg)
    a = a.astype(np.float32)
    a[(a < -500) | (a > 9000)] = np.nan
    return a


def read_worldcover(grid: s2.Grid, region, crs: str, cache_dir: Path, catalog, cfg: s2.S2Config) -> np.ndarray:
    hrefs = _search_hrefs(catalog, WC_COLLECTION, "map", region, crs)
    return _warp_to_grid(hrefs, grid, Path(cache_dir) / "anc" / f"{grid.key()}_worldcover.tif", "near", gdal.GDT_Byte, cfg)


def height_above_river(dem: np.ndarray, grid: s2.Grid, route, cfg: MaskConfig):
    """Elevation minus the river-surface elevation at the nearest centerline sample. Returns (hand, distance_m) or None
    when no centerline sample falls inside the DEM window."""
    ds = np.arange(0.0, route.length, cfg.sample_step_m)
    if hasattr(shapely, "line_interpolate_point"):
        pts = shapely.get_coordinates(shapely.line_interpolate_point(route, ds))
    else:                                            # shapely older than 2.0
        pts = np.array([route.interpolate(d).coords[0] for d in ds])
    cols = np.floor((pts[:, 0] - grid.x0) / grid.res).astype(int)
    rows = np.floor((grid.y0 - pts[:, 1]) / grid.res).astype(int)
    ok = (cols >= 0) & (cols < grid.nx) & (rows >= 0) & (rows < grid.ny)
    if ok.sum() < 3:
        return None
    pts, cols, rows = pts[ok], cols[ok], rows[ok]
    z = dem[rows, cols]
    good = np.isfinite(z)
    if good.sum() < 3:
        return None
    pts, z = pts[good], z[good]
    w = max(int(cfg.level_window), 1) | 1
    pad = w // 2
    zp = np.pad(z, pad, mode="edge")
    level = np.array([np.median(zp[i:i + w]) for i in range(len(z))])       # smooth river-surface profile
    xs = grid.x0 + (np.arange(grid.nx) + 0.5) * grid.res
    ys = grid.y0 - (np.arange(grid.ny) + 0.5) * grid.res
    xx, yy = np.meshgrid(xs, ys)
    dist, idx = cKDTree(pts).query(np.c_[xx.ravel(), yy.ravel()])
    return (dem - level[idx].reshape(dem.shape)).astype(np.float32), dist.reshape(dem.shape).astype(np.float32)


def slope_degrees(dem: np.ndarray, res: float) -> np.ndarray:
    d = np.where(np.isfinite(dem), dem, np.nanmedian(dem) if np.isfinite(dem).any() else 0.0)
    gy, gx = np.gradient(d, res)
    return np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)


def exclusion_mask(grid: s2.Grid, region, crs: str, route, cache_dir: Path, catalog, cfg: MaskConfig,
                   s2cfg: s2.S2Config = s2.S2Config(), margin_m: float = 2000.0) -> tuple[np.ndarray, dict]:
    """Boolean raster (True = leave out of the analysis) on `grid`, and an info dict (what was applied, how much)."""
    excl = np.zeros((grid.ny, grid.nx), bool)
    info = {"terrain": "off", "builtup": "off", "terrain_px": 0, "builtup_px": 0, "warnings": []}
    if cfg.use_terrain:
        try:
            k = int(round(margin_m / grid.res))
            eg = s2.Grid(grid.crs, grid.x0 - k * grid.res, grid.y0 + k * grid.res, grid.res, grid.nx + 2 * k, grid.ny + 2 * k)
            dem = read_dem(eg, region.buffer(margin_m), crs, cache_dir, catalog, s2cfg)
            hh = height_above_river(dem, eg, route, cfg)
            if hh is None:
                raise AncillaryError("no river-level samples inside the DEM window")
            hand, _ = hh
            slope = slope_degrees(dem, grid.res)
            sl = (slice(k, k + grid.ny), slice(k, k + grid.nx))
            t = ((hand[sl] > cfg.max_height_above_river_m) | (slope[sl] > cfg.max_slope_deg)) & np.isfinite(dem[sl])
            excl |= t
            info["terrain"] = "applied"; info["terrain_px"] = int(t.sum())
        except AncillaryError as e:
            info["terrain"] = "unavailable"; info["warnings"].append(f"terrain mask not applied: {e}")
    if cfg.use_builtup:
        try:
            wc = read_worldcover(grid, region, crs, cache_dir, catalog, s2cfg)
            b = wc == WC_BUILTUP
            excl |= b
            info["landcover"] = wc
            info["builtup"] = "applied"; info["builtup_px"] = int(b.sum())
        except AncillaryError as e:
            info["builtup"] = "unavailable"; info["warnings"].append(f"built-up mask not applied: {e}")
    return excl, info
