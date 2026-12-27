"""Stored reference baseline: the dry-season (August) water mask of the river, computed once and kept with the tool,
so a flood run only has to download the flood-period images.

The raster is a single-band GeoTIFF on the 10 m lattice of the corridor CRS: 1 water, 0 non-water, 255 no data.
reference.json records what it is (dates, scene ids, settings) so a run can say exactly which baseline it used and
whether the reference still fits the settings (same route, same classification and cleaning settings).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()
FILE_TIF, FILE_JSON = "baseline_water.tif", "reference.json"


NEAR_RIVER_M = 100.0      # the stored map is judged here: far from the river it holds «no data» on the excluded high ground


def covers(valid, near) -> bool:
    """Whether a stored map covers a section: most of the strip along the river has data in it."""
    n = int(near.sum())
    return n > 0 and int((valid & near).sum()) >= 0.5 * n


def file_hash(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def settings_fingerprint(cfg) -> dict:
    """Settings that change the baseline mask. Compared (not hashed) so a mismatch can be explained."""
    d = cfg.to_dict()
    # Only the cleaning settings that act on the baseline count; the rules for new flood patches do not change it.
    clean = {k: d["clean"][k] for k in ("min_water_px", "relaxed_max_dist_m", "require_river_link", "seed_m") if k in d["clean"]}
    return {"section_km": d["section_km"], "water": d["water"], "clean": clean, "masks": d["masks"],
            "cloud": d["cloud"], "res_m": d["s2"]["res_m"]}


class Reference:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.meta = json.loads((self.folder / FILE_JSON).read_text(encoding="utf-8"))
        self.ds = gdal.Open(str(self.folder / FILE_TIF))
        self.gt = self.ds.GetGeoTransform()
        self.band = self.ds.GetRasterBand(1)

    @staticmethod
    def exists(folder) -> bool:
        f = Path(folder)
        return (f / FILE_TIF).exists() and (f / FILE_JSON).exists()

    def compatible(self, cfg, route_path) -> tuple[bool, str]:
        m = self.meta
        if cfg.buffer_m > m.get("buffer_m", 0) + 1e-6:
            return False, f"the corridor buffer ({cfg.buffer_m:g} m) is wider than the reference ({m.get('buffer_m'):g} m)"
        mine, ref = settings_fingerprint(cfg), m.get("settings", {})
        for k, v in mine.items():
            r = ref.get(k)
            if isinstance(v, dict) and isinstance(r, dict):
                r = {kk: r.get(kk) for kk in v}           # an older reference stored more keys: compare the ones that matter
            if r != v:
                return False, f"the reference was made with different '{k}' settings"
        return True, ""

    def window(self, grid):
        """(water, valid) boolean arrays on `grid`. Outside the reference (or no data) is invalid."""
        out = np.full((grid.ny, grid.nx), 255, np.uint8)
        gx0, gy0, res = self.gt[0], self.gt[3], self.gt[1]
        c0 = int(round((grid.x0 - gx0) / res)); r0 = int(round((gy0 - grid.y0) / res))
        c1, r1 = c0 + grid.nx, r0 + grid.ny
        cc0, rr0 = max(c0, 0), max(r0, 0)
        cc1, rr1 = min(c1, self.ds.RasterXSize), min(r1, self.ds.RasterYSize)
        if cc1 > cc0 and rr1 > rr0:
            a = self.band.ReadAsArray(cc0, rr0, cc1 - cc0, rr1 - rr0)
            out[rr0 - r0:rr1 - r0, cc0 - c0:cc1 - c0] = a
        return out == 1, out != 255

    def section_info(self, sid: str) -> dict:
        return self.meta.get("sections", {}).get(sid, {})


class PolygonBaseline:
    """A baseline given as water polygons (your own, or the stored one exported as polygons). Everything inside the
    corridor counts as observed: water where the polygons are, non-water elsewhere. No baseline images are downloaded."""

    def __init__(self, path, layer=None, crs="EPSG:32638"):
        import geopandas as gpd
        g = gpd.read_file(path, layer=layer)
        if g.empty:
            raise ValueError(f"No polygons in the baseline layer {path}")
        if g.crs is None:
            raise ValueError("The baseline polygon layer has no coordinate system.")
        g = g.to_crs(crs)
        if not g.geometry.geom_type.isin(["Polygon", "MultiPolygon"]).all():
            raise ValueError("The baseline layer must contain polygons.")
        from . import compat
        self.geom = compat.union_all(g.geometry.make_valid())
        self.meta = {"dates": ["user polygon"], "source": str(path)}
        self.crs = crs

    def window(self, grid):
        from . import s2
        w = s2.polygon_mask(self.geom, grid)
        return w, np.ones_like(w, bool)
