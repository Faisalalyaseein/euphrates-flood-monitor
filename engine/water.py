"""Surface-water detection and change classification from preprocessed Sentinel-2 observations.

Principles
- Unobserved pixels (cloud, shadow, no data) are never treated as dry land. They get their own class.
- New inundation = non-water in the baseline AND water in the event, both pixels validly observed.
- "Best-observed" event extent comes from ONE date. "Maximum observed" event extent is a composite
  over all valid dates; it is not an instantaneous observation and not necessarily the flood peak.
- Measures surface-water extent only (no depth, no discharge).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import geopandas as gpd
import numpy as np
from osgeo import gdal, ogr, osr
from scipy import ndimage

from .s2 import DateObservation, Grid

DUNAM_M2 = 2500.0
METHODS = ("turbid", "ndwi", "mndwi", "awei_nsh", "awei_sh", "majority")

# change classes
UNOBSERVED, NON_WATER, BASELINE_WATER, NEW_INUNDATION, RECESSION, EXCLUDED = 0, 1, 2, 3, 4, 5
CLASS_NAMES = {0: "unobserved or uncertain", 1: "non-water", 2: "baseline (permanent) water",
               3: "new inundation", 4: "water recession", 5: "excluded (high ground, steep slope, built-up)"}


@dataclass(frozen=True)
class WaterConfig:
    method: str = "turbid"          # turbid | ndwi | mndwi | awei_nsh | awei_sh | majority (2 of ndwi, mndwi, awei_nsh)
    ndwi_thr: float = 0.0
    mndwi_thr: float = 0.0
    awei_thr: float = 0.0
    # "turbid" method: NDWI > ndwi_thr, OR (NDWI > turbid_ndwi_lower AND dark in NIR and both SWIR bands).
    # Sediment-laden water has NIR about equal to green (NDWI slightly negative) but stays dark in NIR and SWIR,
    # while sand, soil and vegetation are bright in at least one of them. The limits come from the 17 Oct 2026
    # Euphrates channel (NIR p95 0.057, SWIR1 0.076, SWIR2 0.063) with a margin; see docs/Phase6_Turbid_Report.md.
    turbid_ndwi_lower: float = -0.10
    dark_nir_max: float = 0.10
    dark_swir1_max: float = 0.10
    dark_swir2_max: float = 0.09
    uncertain_band: float = 0.05    # |index - threshold| below this counts as near-threshold (uncertain)
    baseline_freq_min: float = 0.5  # baseline water = water in at least this share of valid baseline dates
    min_patch_px: int = 0           # remove water patches smaller than this; 0 = off (no silent filtering)
    dark_floor_water: bool = True   # B03 and B08 both <= dark_floor_refl (reflectance floor) -> water candidate
    dark_floor_refl: float = 0.0    # see classify_obs: clear deep water can reach the floor in both bands
    edge_ring_m: float = 30.0       # width of the corridor-edge ring used for the underestimation flag
    edge_flag_pct: float = 1.0      # flag when event water covers at least this % of the ring


@dataclass(frozen=True)
class CleanConfig:
    """Removal of false water that is not river flood (roofs, tanks, shadows, wet bank pixels). Used by the pipeline;
    the plain classification functions do not apply it, so their unit behaviour stays simple."""
    min_water_px: int = 20            # water patches under this size (0.2 ha at 10 m) are dropped
    min_change_px: int = 15           # new-inundation patches under this size (0.15 ha), and tiny recession patches, are dropped
    river_water_px: int = 500         # water patches at least this big (5 ha) count as 'river water'
    connect_m: float = 100.0          # a new-inundation patch must lie within this distance of the river's water ...
    isolated_keep_px: int = 0         # ... unless it is at least this big (0 = no exception: a far patch is never kept)
    require_river_link: bool = True   # 'river water' = water connected to the river line, not any big pond, canal or lake
    seed_m: float = 150.0             # water within this distance of the river line belongs to the river
    relaxed_max_dist_m: float = 100.0 # relaxed (turbid) and dark-floor water must lie within this distance of ordinary water


# ---------------------------------------------------------------- indices

def _nd(a, b):
    # Reflectance below a 0.0001 floor (the product offset can make dark water slightly negative) would make the
    # ratio flip sign or blow up, so inputs are floored first. NaN stays NaN.
    a, b = np.maximum(a, 1e-4), np.maximum(b, 1e-4)
    with np.errstate(divide="ignore", invalid="ignore"):
        return ((a - b) / (a + b)).astype(np.float32)


def ndwi(r):  return _nd(r["B03"], r["B08"])            # McFeeters
def mndwi(r): return _nd(r["B03"], r["B11"])            # Xu (SWIR1 is 20 m resampled to 10 m)
def awei_nsh(r): return (4 * (r["B03"] - r["B11"]) - (0.25 * r["B08"] + 2.75 * r["B12"])).astype(np.float32)
def awei_sh(r):  return (r["B02"] + 2.5 * r["B03"] - 1.5 * (r["B08"] + r["B11"]) - 0.25 * r["B12"]).astype(np.float32)


def required_bands(method: str) -> set:
    return {"turbid": {"B03", "B08", "B11", "B12"}, "ndwi": {"B03", "B08"}, "mndwi": {"B03", "B11"}, "awei_nsh": {"B03", "B08", "B11", "B12"},
            "awei_sh": {"B02", "B03", "B08", "B11", "B12"},
            "majority": {"B03", "B08", "B11", "B12"}}[method]


def classify_parts(refl: dict, cfg: WaterConfig = WaterConfig(), method: Optional[str] = None):
    """Return (strict, extra, near) boolean arrays. `strict` is ordinary water; `extra` is water accepted only by a
    relaxed rule (turbid water with slightly negative NDWI, or the dark-floor rule); `near` marks uncertain pixels.
    NaN reflectance gives False everywhere; use the observation's `valid` mask to tell 'dry' from 'unobserved'."""
    m = method or cfg.method
    if m not in METHODS:
        raise ValueError(f"Unknown method {m}; choose from {METHODS}")
    missing = required_bands(m) - set(refl)
    if missing:
        raise ValueError(f"Method {m} needs bands {sorted(missing)} that were not loaded.")
    shape = next(iter(refl.values())).shape
    if m == "turbid":
        nd = ndwi(refl)
        with np.errstate(invalid="ignore"):
            strict = nd > cfg.ndwi_thr
            dark = (refl["B08"] < cfg.dark_nir_max) & (refl["B11"] < cfg.dark_swir1_max) & (refl["B12"] < cfg.dark_swir2_max)
            extra = (~strict) & (nd > cfg.turbid_ndwi_lower) & dark
            near = (np.abs(nd - cfg.ndwi_thr) < cfg.uncertain_band) | extra     # relaxed-only pixels are the uncertain part
    else:
        parts = {"ndwi": (ndwi, cfg.ndwi_thr), "mndwi": (mndwi, cfg.mndwi_thr),
                 "awei_nsh": (awei_nsh, cfg.awei_thr), "awei_sh": (awei_sh, cfg.awei_thr)}
        names = ["ndwi", "mndwi", "awei_nsh"] if m == "majority" else [m]
        votes, near = [], np.zeros(shape, bool)
        for n in names:
            f, t = parts[n]
            idx = f(refl)
            with np.errstate(invalid="ignore"):
                votes.append(idx > t)
                near |= np.abs(idx - t) < cfg.uncertain_band
        strict = np.sum(votes, axis=0) >= (2 if m == "majority" else 1)
        extra = np.zeros(shape, bool)
    # Clear deep water (August Euphrates) can have surface reflectance at or below zero after the product offset in
    # BOTH green and NIR (DN at the floor). Ratio indices are then 0 or unstable and would call it land. Such pixels are
    # treated as water candidates and flagged near-threshold. This is a judgement (very dark in green and NIR), not a
    # validated rule; set dark_floor_water False to switch it off. Cloud shadow is already masked by SCL before this
    # point. Dark roofs and shadows also pass it, which is why the pipeline only keeps these pixels near ordinary water.
    if cfg.dark_floor_water and "B03" in refl and "B08" in refl:
        with np.errstate(invalid="ignore"):
            floor = (refl["B03"] <= cfg.dark_floor_refl) & (refl["B08"] <= cfg.dark_floor_refl)
        extra = extra | (floor & ~strict)
        near = near | floor
    return strict, extra, near


def classify_obs(refl: dict, cfg: WaterConfig = WaterConfig(), method: Optional[str] = None):
    """Return (water, near_threshold) boolean arrays (ordinary plus relaxed water, no spatial cleaning)."""
    strict, extra, near = classify_parts(refl, cfg, method)
    return strict | extra, near


def remove_small_patches(mask: np.ndarray, min_px: int) -> np.ndarray:
    if min_px <= 1:
        return mask
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if n == 0:
        return mask
    sizes = ndimage.sum(mask, lab, index=np.arange(1, n + 1))
    keep = np.concatenate([[False], sizes >= min_px])
    return keep[lab]


# ---------------------------------------------------------------- per-period products

@dataclass
class ObsWater:
    obs_date: object
    water: np.ndarray
    valid: np.ndarray
    near: np.ndarray


def classify_period(obs: list[DateObservation], cfg: WaterConfig = WaterConfig(),
                    method: Optional[str] = None, clean: Optional[CleanConfig] = None, res: float = 10.0, seed=None) -> list[ObsWater]:
    """`seed`: pixels near the river line. Relaxed (turbid or very dark) water that is connected to the river is the river itself and is kept
    even where no ordinary water lies within relaxed_max_dist_m (deep clear water is darker than the floor of both bands, so its water
    index is 0 and it only passes the relaxed rule)."""
    out = []
    for o in obs:
        strict, extra, near = classify_parts(o.refl, cfg, method)
        strict &= o.valid
        extra &= o.valid
        if clean is not None and clean.relaxed_max_dist_m > 0 and extra.any():
            keep = np.zeros_like(extra)
            if strict.any():
                d = ndimage.distance_transform_edt(~strict) * res
                keep = extra & (d <= clean.relaxed_max_dist_m)        # relaxed water next to ordinary water
            if seed is not None and clean.require_river_link:
                both = strict | extra
                lab, n_ = ndimage.label(both, structure=np.ones((3, 3), bool))
                touch = np.unique(lab[seed & both])
                touch = touch[touch > 0]
                if len(touch):
                    keep |= extra & np.isin(lab, touch)                # relaxed water connected to the river line
            extra = keep
        w = strict | extra
        near &= o.valid
        min_px = max(cfg.min_patch_px, clean.min_water_px if clean is not None else 0)
        out.append(ObsWater(o.obs_date, remove_small_patches(w, min_px), o.valid, near))
    return out


def apply_exclusion(ow: list[ObsWater], excl: np.ndarray) -> None:
    """Pixels in `excl` (high ground, steep slope, built-up) leave the analysis: not water, not observed."""
    for o in ow:
        o.valid = o.valid & ~excl
        o.water = o.water & o.valid
        o.near = o.near & o.valid


def clean_event_water(bw, bv, ew, ev, res: float, clean: CleanConfig, seed=None):
    """Remove event water that would show up as false 'new inundation' or false 'recession'.
    New-inundation patches (water now, non-water in the baseline, both observed) are kept only if they are
    at least min_change_px big, contain a full 3x3 block (so thin bank slivers go), and either lie within connect_m
    of river water or are at least isolated_keep_px big (when that is above 0). River water is the water, of either
    period, that is connected to the river line (`seed`: pixels near the centre line); where no water touches the line
    it falls back to the big water patches. Tiny recession patches are treated as still water.
    Returns (cleaned event water, stats)."""
    S = np.ones((3, 3), bool)
    ew = ew.copy()
    anyw = (bw & bv) | (ew & ev)
    lab, n = ndimage.label(anyw, structure=S)
    big = np.zeros_like(anyw)
    if n:
        sizes = np.bincount(lab.ravel(), minlength=n + 1)
        big = (sizes >= clean.river_water_px)[lab] & (lab > 0)
        if clean.require_river_link and seed is not None:
            touch = np.unique(lab[seed & anyw])
            touch = touch[touch > 0]
            if len(touch):
                big = np.isin(lab, touch)                 # the river body: water connected to the river line
    dist = ndimage.distance_transform_edt(~big) * res if big.any() else np.full(anyw.shape, np.inf, np.float32)
    stats = {"new_patches_rejected": 0, "new_px_rejected": 0, "recession_px_restored": 0}
    cand = ew & ev & bv & ~bw
    lab, n = ndimage.label(cand, structure=S)
    if n:
        idx = np.arange(1, n + 1)
        area = np.bincount(lab.ravel(), minlength=n + 1)[1:]
        mind = ndimage.minimum(dist, lab, index=idx)
        core = ndimage.binary_erosion(cand, structure=S)
        has_core = ndimage.maximum(core.astype(np.uint8), lab, index=idx) > 0
        far_ok = (area >= clean.isolated_keep_px) if clean.isolated_keep_px > 0 else np.zeros_like(area, bool)
        keep = (area >= clean.min_change_px) & has_core & ((mind <= clean.connect_m) | far_ok)
        rej = cand & ~np.concatenate([[True], keep])[lab]
        ew[rej] = False
        stats["new_patches_rejected"] = int((~keep).sum()); stats["new_px_rejected"] = int(rej.sum())
    rec = bw & bv & ev & ~ew
    lab, n = ndimage.label(rec, structure=S)
    if n:
        area = np.bincount(lab.ravel(), minlength=n + 1)[1:]
        small = np.concatenate([[False], area < clean.min_change_px])[lab]
        px = rec & small
        ew[px] = True
        stats["recession_px_restored"] = int(px.sum())
    return ew, stats


def baseline_water(ow: list[ObsWater], cfg: WaterConfig = WaterConfig()):
    """Water present in >= baseline_freq_min of the valid baseline dates. Returns (water, valid, frequency, n_valid)."""
    nvalid = np.sum([o.valid for o in ow], axis=0).astype(np.uint8)
    nwater = np.sum([o.water for o in ow], axis=0).astype(np.uint8)
    with np.errstate(divide="ignore", invalid="ignore"):
        freq = np.where(nvalid > 0, nwater / np.maximum(nvalid, 1), np.nan).astype(np.float32)
    water = (nvalid > 0) & (nwater >= cfg.baseline_freq_min * nvalid)
    return water, nvalid > 0, freq, nvalid


def best_observed(ow: list[ObsWater], region_mask: np.ndarray):
    """Single date with the highest valid coverage of the region (ties: the later date).
    Returns (ObsWater, coverage_pct). This is one real acquisition date."""
    n = max(int(region_mask.sum()), 1)
    scored = [(100.0 * float((o.valid & region_mask).sum()) / n, str(o.obs_date), o) for o in ow]
    cov, _, best = max(scored, key=lambda t: (t[0], t[1]))
    return best, round(cov, 2)


def max_observed(ow: list[ObsWater]):
    """Water in ANY valid date. A composite across dates (not one instant, not necessarily the peak).
    Returns (water, valid, n_valid_dates)."""
    water = np.any([o.water for o in ow], axis=0)
    valid = np.any([o.valid for o in ow], axis=0)
    return water, valid, np.sum([o.valid for o in ow], axis=0).astype(np.uint8)


def fill_gaps(ow: list[ObsWater], best: ObsWater):
    """Cloud reduction: start from the best-observed date and fill its unobserved pixels (cloud, shadow, no data)
    from the other event dates that saw them, nearest in time to the best date first.

    Returns (water, valid, source, dates). `source` is uint8: 0 = the best date itself, 1.. = index into
    dates[1:], 255 = still unobserved. The extent is therefore a mix of dates (flood water can change between
    them); the share filled and the source of every pixel are kept so this can be judged.
    """
    water, valid = best.water.copy(), best.valid.copy()
    source = np.where(valid, 0, 255).astype(np.uint8)
    others = sorted([o for o in ow if o is not best], key=lambda o: (abs((o.obs_date - best.obs_date).days), str(o.obs_date)))
    for k, o in enumerate(others, 1):
        take = o.valid & ~valid
        water[take] = o.water[take]
        valid |= take
        source[take] = k
    return water, valid, source, [best.obs_date] + [o.obs_date for o in others]


def change_classes(base_water, base_valid, ev_water, ev_valid) -> np.ndarray:
    """uint8 raster: 0 unobserved, 1 non-water, 2 baseline water, 3 new inundation, 4 recession."""
    both = base_valid & ev_valid
    c = np.zeros(base_water.shape, np.uint8)
    c[both & ~base_water & ~ev_water] = NON_WATER
    c[both & base_water & ev_water] = BASELINE_WATER
    c[both & ~base_water & ev_water] = NEW_INUNDATION
    c[both & base_water & ~ev_water] = RECESSION
    return c


# ---------------------------------------------------------------- statistics

def _areas(px: int, res: float) -> dict:
    m2 = float(px) * res * res
    return {"m2": m2, "km2": m2 / 1e6, "dunam": m2 / DUNAM_M2}


def change_stats(classes: np.ndarray, base_water, base_valid, ev_water, ev_valid, mask: np.ndarray, res: float) -> dict:
    """Areas inside `mask` (boolean region). Areas are pixel counts times res^2 in the grid CRS
    (EPSG:32638; scale error across this corridor is well under 0.1%)."""
    n_region = int(mask.sum())
    both = base_valid & ev_valid & mask
    s = {
        "region_px": n_region,
        "baseline_water": _areas(int((base_water & base_valid & mask).sum()), res),
        "event_water": _areas(int((ev_water & ev_valid & mask).sum()), res),
        "new_inundation": _areas(int((classes == NEW_INUNDATION)[mask].sum()), res),
        "recession": _areas(int((classes == RECESSION)[mask].sum()), res),
        "baseline_water_on_comparable_px": _areas(int((base_water & both).sum()), res),
        "event_water_on_comparable_px": _areas(int((ev_water & both).sum()), res),
        "comparable_area": _areas(int(both.sum()), res),
        "unobserved_area": _areas(int((classes == UNOBSERVED)[mask].sum()), res),
        "event_water_on_unobserved_baseline": _areas(int((ev_water & ev_valid & ~base_valid & mask).sum()), res),
    }
    s["comparable_px"] = int(both.sum())
    s["net_change"] = {k: s["event_water_on_comparable_px"][k] - s["baseline_water_on_comparable_px"][k]
                       for k in ("m2", "km2", "dunam")}
    s["valid_comparison_pct"] = round(100.0 * int(both.sum()) / n_region, 2) if n_region else float("nan")
    s["baseline_valid_pct"] = round(100.0 * int((base_valid & mask).sum()) / n_region, 2) if n_region else float("nan")
    s["event_valid_pct"] = round(100.0 * int((ev_valid & mask).sum()) / n_region, 2) if n_region else float("nan")
    return s


def edge_ring(corridor_mask: np.ndarray, grid: Grid, ring_m: float) -> np.ndarray:
    """Pixels of the corridor within ring_m of its OUTER boundary (grid-edge pixels excluded from erosion
    as 'outside' so a corridor clipped by the grid still has a ring)."""
    k = max(int(round(ring_m / grid.res)), 1)
    inner = ndimage.binary_erosion(corridor_mask, structure=np.ones((3, 3)), iterations=k, border_value=0)
    return corridor_mask & ~inner


def edge_flag(ev_water: np.ndarray, ev_valid: np.ndarray, ring: np.ndarray, cfg: WaterConfig = WaterConfig(),
              section_mask: Optional[np.ndarray] = None) -> dict:
    """Flag possible underestimation: event water reaches the corridor boundary, so water beyond it is not counted."""
    r = ring if section_mask is None else ring & section_mask
    n = int(r.sum())
    w = int((ev_water & ev_valid & r).sum())
    pct = 100.0 * w / n if n else 0.0
    return {"edge_ring_px": n, "edge_water_px": w, "edge_water_pct": round(pct, 2),
            "possible_underestimation": bool(pct >= cfg.edge_flag_pct)}


def uncertainty(ow_list: list[ObsWater], water: np.ndarray, mask: np.ndarray, res: float) -> dict:
    """Near-threshold share: water pixels whose index lay within the uncertain band in any valid date."""
    near = np.any([o.near for o in ow_list], axis=0)
    n_w = int((water & mask).sum())
    n_near = int((water & near & mask).sum())
    return {"water_px": n_w, "near_threshold_px": n_near,
            "near_threshold_pct_of_water": round(100.0 * n_near / n_w, 2) if n_w else 0.0,
            "near_threshold_area_km2": n_near * res * res / 1e6}


# ---------------------------------------------------------------- method comparison

def compare_methods(obs: list[DateObservation], mask: np.ndarray, res: float, cfg: WaterConfig = WaterConfig(),
                    methods=("turbid", "ndwi", "mndwi", "awei_nsh", "awei_sh", "majority")) -> dict:
    """Water area per method on the best-observed date and pairwise agreement (IoU)."""
    out, masks = {}, {}
    for m in methods:
        try:
            ow = classify_period(obs, cfg, m)
        except ValueError as e:
            out[m] = {"error": str(e)}
            continue
        best, cov = best_observed(ow, mask)
        w = best.water & mask
        masks[m] = w
        out[m] = {"date": str(best.obs_date), "valid_cover_pct": cov, "water_km2": float(w.sum()) * res * res / 1e6}
    names = list(masks)
    out["iou"] = {f"{a}|{b}": round(float((masks[a] & masks[b]).sum()) / max(float((masks[a] | masks[b]).sum()), 1), 3)
                  for i, a in enumerate(names) for b in names[i + 1:]}
    return out


# ---------------------------------------------------------------- vectors

def vectorize(mask: np.ndarray, grid: Grid, value_name: str = "value") -> gpd.GeoDataFrame:
    """Polygonise a boolean mask (True = polygon)."""
    ds = gdal.GetDriverByName("MEM").Create("", grid.nx, grid.ny, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(grid.transform)
    srs = osr.SpatialReference(); srs.SetFromUserInput(grid.crs); ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(mask.astype(np.uint8))
    src = ds.GetRasterBand(1)
    drv = ogr.GetDriverByName("Memory"); out = drv.CreateDataSource("v")
    lyr = out.CreateLayer("p", srs, ogr.wkbPolygon); lyr.CreateField(ogr.FieldDefn(value_name, ogr.OFTInteger))
    gdal.Polygonize(src, src, lyr, 0, [], callback=None)
    from shapely import wkb
    geoms = [wkb.loads(bytes(f.GetGeometryRef().ExportToWkb())) for f in lyr if f.GetField(value_name) == 1]
    return gpd.GeoDataFrame({value_name: [1] * len(geoms)}, geometry=geoms, crs=grid.crs)
