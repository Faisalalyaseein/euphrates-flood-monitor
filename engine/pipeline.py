"""End-to-end analysis: sections -> Sentinel-2 -> water change -> per-section statistics -> exports.

This module is the single entry point used by every interface (command line now; QGIS and Streamlit later).
It never imports QGIS or Streamlit. A run is fully described by an AnalysisConfig (JSON-serialisable),
so the same analysis can be repeated, or saved for later, without touching Python code.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict, fields
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import geopandas as gpd
import numpy as np
import pandas as pd

from . import ancillary as A
from . import compat
from . import monitor
from . import paths as PATHS
from . import reference as REF
from . import river as R
from . import s1 as S1
from . import s2
from . import water as W

ROOT = Path(__file__).resolve().parents[1]

QUALITY_BANDS = ((90.0, "good"), (70.0, "fair"), (40.0, "poor"))   # valid comparison % thresholds


@dataclass
class AnalysisConfig:
    baseline: tuple = ("2026-08-01", "2026-08-31")
    event: tuple = ("2026-10-10", "2026-10-20")
    route_path: str = str(ROOT / "data" / "euphrates_iraq_route.gpkg")
    route_layer: str = "river_route"
    buffer_m: float = 1000.0                 # each side of the river (2,000 m was too wide: it picked up roofs and dark ground)
    section_km: float = 10.0
    sections: Optional[list] = None          # explicit ids
    first_section: Optional[str] = None      # or a continuous range
    last_section: Optional[str] = None
    min_valid_cover_pct: float = 10.0        # a date must cover this much of a section to be used
    max_dates_baseline: Optional[int] = 6    # download mode only; None = use every date
    max_dates_event: Optional[int] = 3       # at most this many flood dates are downloaded per section
    event_target_clear_pct: float = 90.0     # stop adding flood dates once this much of the section is clear
    max_event_days: int = 31                 # the flood window may not be longer than this
    max_stretch_km: float = 40.0             # longest stretch run without allow_long (speed)
    allow_long: bool = False
    baseline_source: str = "auto"            # auto: stored reference if it fits | reference | download
    reference_dir: str = str(ROOT / "reference")
    baseline_polygon: Optional[str] = None   # own baseline water polygons: used instead of any baseline images
    baseline_polygon_layer: Optional[str] = None
    aoi_wkt: Optional[str] = None            # study area (polygon or rectangle) as WKT in EPSG:4326; results are clipped to it
    validation_path: Optional[str] = None    # optional hand-mapped flood polygons used to measure accuracy
    validation_layer: Optional[str] = None
    export_truecolor: bool = True
    out_dir: str = field(default_factory=PATHS.runs_dir)
    run_name: Optional[str] = None
    cache_dir: str = field(default_factory=PATHS.cache_dir)
    water: W.WaterConfig = field(default_factory=W.WaterConfig)
    clean: W.CleanConfig = field(default_factory=W.CleanConfig)
    masks: A.MaskConfig = field(default_factory=A.MaskConfig)
    cloud: s2.CloudMaskConfig = field(default_factory=s2.CloudMaskConfig)
    s2: s2.S2Config = field(default_factory=s2.S2Config)
    sensor: str = "s2"                       # s2: Sentinel-2 (optical) | s1: Sentinel-1 (radar) | auto: decided before the run (engine/choose.py)
    sensor_note: Optional[dict] = None       # the images of the period and why this satellite, for the report and the dashboard
    s1: S1.S1Config = field(default_factory=S1.S1Config)
    assets: Optional[list] = None            # own layers for the priority levels: [{"path", "layer", "name"}]
    priority: bool = True                    # work out which places deserve attention first
    flow: Optional[dict] = None              # optional discharge figures typed by the user (see engine/flowlog.py)

    # ---- (de)serialisation so a run can be saved, repeated, or sent to another interface
    def to_dict(self) -> dict:
        return json.loads(json.dumps(asdict(self), default=list))

    @classmethod
    def from_dict(cls, d: dict) -> "AnalysisConfig":
        d = dict(d)
        sub = {"water": W.WaterConfig, "clean": W.CleanConfig, "masks": A.MaskConfig, "cloud": s2.CloudMaskConfig, "s2": s2.S2Config,
               "s1": S1.S1Config}
        for k, c in sub.items():
            if k in d and isinstance(d[k], dict):
                names = {f.name for f in fields(c)}
                kw = {a: (tuple(b) if isinstance(b, list) else b) for a, b in d[k].items() if a in names}
                d[k] = c(**kw)
        for k in ("baseline", "event"):
            if k in d:
                d[k] = tuple(d[k])
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def save(self, path: Path) -> Path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return Path(path)

    @classmethod
    def load(cls, path: Path) -> "AnalysisConfig":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class AnalysisResult:
    status: str                      # ok | future | no_imagery | cancelled
    run_dir: Optional[Path] = None
    table: Optional[pd.DataFrame] = None         # one row per section + a CORRIDOR row
    observations: Optional[pd.DataFrame] = None
    checks: dict = field(default_factory=dict)
    messages: list = field(default_factory=list)
    files: dict = field(default_factory=dict)
    extras: dict = field(default_factory=dict)   # per-date series, accuracy, study area (feeds the report)


def observation_quality(valid_comparison_pct: float, status: str = "ok") -> str:
    if status != "ok" or valid_comparison_pct is None or np.isnan(valid_comparison_pct):
        return "no_data"
    for lim, name in QUALITY_BANDS:
        if valid_comparison_pct >= lim:
            return name
    return "insufficient"


def _km2(d): return d["km2"]


def _section_row(seg, st_best, st_max, edge, unc, ev_obs, base_dates, best_date, best_cov, geom_quality, msgs):
    nb, nm = st_best, st_max
    flags = []
    if edge["possible_underestimation"]:
        flags.append("edge_underestimation_possible")
    if geom_quality != "ok":
        flags.append("coarse_centerline")
    if len(ev_obs) == 1:
        flags.append("single_event_date")
    if nb["event_water_on_unobserved_baseline"]["km2"] > 0.01:
        flags.append("event_water_on_unobserved_baseline")
    q = observation_quality(nb["valid_comparison_pct"])
    return {
        "segment_id": seg["segment_id"], "start_chainage_km": seg["start_chainage_km"],
        "end_chainage_km": seg["end_chainage_km"], "actual_length_km": seg["actual_length_km"],
        "section_area_km2": round(nb["region_px"] * 100 / 1e6, 4),
        "baseline_water_area_km2": _km2(nb["baseline_water"]),
        "event_water_area_km2": _km2(nb["event_water"]),
        "newly_inundated_area_km2": _km2(nb["new_inundation"]),
        "recession_area_km2": _km2(nb["recession"]),
        "net_water_area_change_km2": _km2(nb["net_change"]),
        "newly_inundated_area_m2": nb["new_inundation"]["m2"],
        "newly_inundated_area_dunam": nb["new_inundation"]["dunam"],
        "valid_coverage_pct": nb["valid_comparison_pct"],
        "observation_quality": q,
        "event_best_date": best_date, "event_best_valid_cover_pct": best_cov,
        "event_dates_used": ",".join(str(o.obs_date) for o in ev_obs),
        "baseline_dates_used": ",".join(str(d) for d in base_dates),
        "baseline_valid_pct": nb["baseline_valid_pct"], "event_valid_pct": nb["event_valid_pct"],
        "unobserved_area_km2": _km2(nb["unobserved_area"]),
        "event_water_on_unobserved_baseline_km2": _km2(nb["event_water_on_unobserved_baseline"]),
        "edge_water_pct": edge["edge_water_pct"], "edge_flag": edge["possible_underestimation"],
        "near_threshold_pct_of_event_water": unc["near_threshold_pct_of_water"],
        "geometry_quality": geom_quality,
        # maximum-observed event extent (composite across valid event dates)
        "event_water_area_km2_max": _km2(nm["event_water"]),
        "newly_inundated_area_km2_max": _km2(nm["new_inundation"]),
        "newly_inundated_area_dunam_max": nm["new_inundation"]["dunam"],
        "recession_area_km2_max": _km2(nm["recession"]),
        "net_water_area_change_km2_max": _km2(nm["net_change"]),
        "valid_coverage_pct_max": nm["valid_comparison_pct"],
        "status": "ok", "flags": ";".join(flags), "message": "; ".join(msgs),
        "_px": {"region": nb["region_px"], "comparable_best": nb["comparable_px"],
                "comparable_max": nm["comparable_px"], "excluded": 0},
    }


def _failed_row(seg, why):
    r = {k: np.nan for k in ("baseline_water_area_km2", "event_water_area_km2", "newly_inundated_area_km2",
                             "recession_area_km2", "net_water_area_change_km2", "newly_inundated_area_m2",
                             "newly_inundated_area_dunam", "valid_coverage_pct")}
    r.update({"segment_id": seg["segment_id"], "start_chainage_km": seg["start_chainage_km"],
              "end_chainage_km": seg["end_chainage_km"], "actual_length_km": seg["actual_length_km"],
              "observation_quality": "no_data", "status": "no_imagery", "message": why, "flags": "no_imagery",
              "geometry_quality": seg["geometry_quality"],
              "_px": {"region": 0, "comparable_best": 0, "comparable_max": 0, "excluded": 0}})
    return r


def _paste(dst: np.ndarray, dgrid: s2.Grid, src: np.ndarray, sgrid: s2.Grid, where: Optional[np.ndarray] = None):
    c0 = int(round((sgrid.x0 - dgrid.x0) / dgrid.res)); r0 = int(round((dgrid.y0 - sgrid.y0) / dgrid.res))
    h, w = src.shape[-2:]
    view = dst[..., r0:r0 + h, c0:c0 + w]
    if where is None:
        view[...] = src
    else:
        view[..., where] = src[..., where]


def _rgb8(comp: s2.Composite) -> np.ndarray:
    rgb = np.stack([comp.refl[b] for b in ("B04", "B03", "B02")])
    out = (np.clip(np.nan_to_num(rgb, nan=0.0) / 0.3, 0, 1) * 254 + 1).astype(np.uint8)
    out[:, np.isnan(rgb[0])] = 0
    return out


_PREP_CACHE: dict = {}


def _prepare(cfg: AnalysisConfig):
    """River, sections, corridor and the selected sections (shared by a run and by building the reference).
    The geometry of a route is cached (a long run is split in parts that all use the same route)."""
    rcfg = R.CorridorConfig(buffer_m=cfg.buffer_m, section_km=cfg.section_km)
    key = (str(cfg.route_path), cfg.route_layer, cfg.buffer_m, cfg.section_km, Path(cfg.route_path).stat().st_mtime)
    if key not in _PREP_CACHE:
        _PREP_CACHE.clear()
        route = R.load_route(cfg.route_path, cfg.route_layer, rcfg.crs)
        all_sections = R.make_sections(route, rcfg)
        corridor = R.make_corridor(route, rcfg)
        _PREP_CACHE[key] = (route, all_sections, corridor, R.partition_corridor(all_sections, corridor, rcfg))
    route, all_sections, corridor, all_polys = _PREP_CACHE[key]
    sel = R.select_sections(all_sections, cfg.sections, cfg.first_section, cfg.last_section)
    return rcfg, route, all_sections, corridor, all_polys, sel


def _apply_aoi(cfg: AnalysisConfig, rcfg, all_polys, sel):
    """(study-area geometry in the metric CRS or None, the selected sections that touch it)."""
    if not cfg.aoi_wkt:
        return None, sel
    from shapely import wkt as _wkt
    aoi = gpd.GeoSeries([_wkt.loads(cfg.aoi_wkt)], crs="EPSG:4326").to_crs(rcfg.crs).iloc[0]
    pol_all = all_polys.set_index("segment_id").geometry
    sel = sel[[bool(pol_all[x].intersects(aoi)) for x in sel.segment_id]].reset_index(drop=True)
    if sel.empty:
        raise R.RouteError("The study area does not touch the river corridor. Draw it over the river (the corridor is "
                           f"{cfg.buffer_m:g} m each side) or choose another river line.")
    return aoi, sel


def check_limits(cfg: AnalysisConfig, sel, e0: date, e1: date) -> None:
    """Rules that keep runs fast. Raise with a message that says what to change."""
    days = (e1 - e0).days + 1
    if days > cfg.max_event_days:
        raise s2.DateRangeError(f"The inundation period is {days} days; the limit is {cfg.max_event_days}. "
                                "Shorten it (one month is enough to find a clear image).")
    length = float(sel["actual_length_km"].sum())
    if length > cfg.max_stretch_km + 0.5 and not cfg.allow_long:
        raise R.RouteError(f"The selected stretch is {length:.0f} km; without the long-stretch option the limit is "
                           f"{cfg.max_stretch_km:.0f} km (to keep runs fast). Choose a shorter stretch, or enable the "
                           "long-stretch option (slower).")


def _river_seed(route, poly, grid, seed_m: float):
    """Pixels within seed_m of the river line (None if the line does not pass through the section): water there belongs to the river."""
    near = route.intersection(poly.buffer(300))
    if near.is_empty:
        return None
    return s2.polygon_mask(near.buffer(seed_m), grid)


def _use_reference(cfg: AnalysisConfig) -> tuple[Optional[REF.Reference], str]:
    """(reference or None, message). 'auto' falls back to downloading, and says why."""
    if cfg.baseline_polygon:
        return REF.PolygonBaseline(cfg.baseline_polygon, cfg.baseline_polygon_layer), ""
    if cfg.baseline_source == "download":
        return None, ""
    if not REF.Reference.exists(cfg.reference_dir):
        if cfg.baseline_source == "reference":
            raise R.RouteError(f"No stored baseline reference in {cfg.reference_dir}. Build it first (scripts/build_reference.py) "
                               "or choose to download your own baseline dates.")
        return None, "No stored baseline reference found; the baseline images will be downloaded."
    ref = REF.Reference(cfg.reference_dir)
    ok, why = ref.compatible(cfg, cfg.route_path)
    if ok:
        return ref, ""
    if cfg.baseline_source == "reference":
        raise R.RouteError(f"The stored baseline cannot be used: {why}.")
    return None, f"The stored baseline was not used ({why}); the baseline images will be downloaded."


def run_analysis(cfg: AnalysisConfig, progress: Optional[Callable[[str, float], None]] = None,
                 cancel: Optional[Callable[[], bool]] = None, catalog=None,
                 today: Optional[date] = None) -> AnalysisResult:
    t0 = time.time()
    say = progress or (lambda m, f: None)
    b0, b1 = (date.fromisoformat(x) for x in cfg.baseline)
    e0, e1 = (date.fromisoformat(x) for x in cfg.event)
    msgs: list[str] = []
    checks_dates = {"baseline": s2.check_dates(b0, b1, today), "event": s2.check_dates(e0, e1, today)}
    stamp = os.environ.get("EFM_STAMP") or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    name = cfg.run_name or f"run_{e0:%Y%m%d}_{e1:%Y%m%d}_{stamp}"
    run_dir = Path(cfg.out_dir) / name
    if (e1 - e0).days + 1 > cfg.max_event_days:
        raise s2.DateRangeError(f"The inundation period is {(e1 - e0).days + 1} days; the limit is {cfg.max_event_days}. "
                                "Shorten it (one month is enough to find a clear image).")
    if any(v["status"] == "future" for v in checks_dates.values()):
        run_dir.mkdir(parents=True, exist_ok=True)
        cfg.save(run_dir / "saved_config.json")
        text = " ".join(v["message"] for v in checks_dates.values() if v["message"])
        return AnalysisResult("future", run_dir, messages=[text + f" Configuration saved to {run_dir / 'saved_config.json'}."])
    msgs += [v["message"] for v in checks_dates.values() if v["message"]]

    # ---- river, sections, corridor, limits
    rcfg, route, all_sections, corridor, all_polys, sel = _prepare(cfg)
    aoi, sel = _apply_aoi(cfg, rcfg, all_polys, sel)
    check_limits(cfg, sel, e0, e1)
    polys = all_polys[all_polys.segment_id.isin(sel.segment_id)].set_index("segment_id")
    crs = rcfg.crs
    res_m = cfg.s2.res_m
    ref, ref_msg = _use_reference(cfg)
    if ref_msg:
        msgs.append(ref_msg)
    sel_region = compat.union_all(polys.geometry)
    ggrid = s2.Grid.from_geom(sel_region, crs, res_m)
    lateral_ring = corridor.difference(route.buffer(max(cfg.buffer_m - cfg.water.edge_ring_m, 1.0), cap_style="flat"))

    shape_g = (ggrid.ny, ggrid.nx)
    arr = {"cls_best": np.full(shape_g, 255, np.uint8), "cls_max": np.full(shape_g, 255, np.uint8),
           "baseline_water": np.full(shape_g, 255, np.uint8), "event_water_best": np.full(shape_g, 255, np.uint8),
           "event_water_max": np.full(shape_g, 255, np.uint8), "cls_filled": np.full(shape_g, 255, np.uint8),
           "event_water_filled": np.full(shape_g, 255, np.uint8), "event_source": np.full(shape_g, 255, np.uint8),
           "baseline_obs": np.zeros(shape_g, np.uint8), "event_obs": np.zeros(shape_g, np.uint8),
           "wet_count": np.full(shape_g, 255, np.uint8), "landcover": np.zeros(shape_g, np.uint8)}
    rgb = {}
    if cfg.export_truecolor:
        rgb["event"] = np.zeros((3,) + shape_g, np.uint8)
        if True:
            rgb["baseline"] = np.zeros((3,) + shape_g, np.uint8)
    date_acc: dict[str, dict] = {}
    totals_px = {"analysis": 0, "baseline_water": 0}
    vec: dict[str, list] = {k: [] for k in ("new_inundation_best", "new_inundation_max", "recession_best",
                                            "recession_max", "baseline_water", "event_water_best",
                                            "event_water_max", "unobserved_best", "new_inundation_filled",
                                            "recession_filled", "excluded_areas", "study_area")}
    if aoi is not None:
        vec["study_area"].append(gpd.GeoDataFrame({"segment_id": ["study_area"]}, geometry=[aoi], crs=crs))
    rows, obs_rows, prov = [], [], {}
    radar = cfg.sensor == "s1"
    timing = {"search_and_pick_s": 0.0, "read_event_s": 0.0, "read_baseline_s": 0.0, "masks_s": 0.0, "classify_s": 0.0}
    seg_list = list(sel.itertuples(index=False))
    catalog = catalog or s2.open_catalog(cfg.s2.http_timeout_s)
    cache = Path(cfg.cache_dir)
    pxa = res_m * res_m / 1e6

    for i, seg in enumerate(seg_list):
        if cancel and cancel():
            return AnalysisResult("cancelled", run_dir, messages=["Cancelled by the user. No outputs were written."])
        sid = seg.segment_id
        monitor.section(sid, len(seg_list))
        say(f"{sid}: starting ({i + 1} of {len(seg_list)})", i / max(len(seg_list), 1))
        segd = seg._asdict()
        poly = polys.geometry[sid]
        grid = s2.Grid.from_geom(poly, crs, res_m)
        rmask = s2.polygon_mask(poly, grid)
        if aoi is not None:
            rmask &= s2.polygon_mask(aoi, grid)           # the study area clips everything: figures, rasters and polygons
            if not rmask.any():
                msgs.append(f"{sid}: outside the study area, skipped.")
                continue
        ring = s2.polygon_mask(lateral_ring, grid) & rmask
        sub = lambda m, f, i=i: say(m, (i + f) / max(len(seg_list), 1))
        sec_ref = ref
        if ref is not None and not isinstance(ref, REF.PolygonBaseline):   # the stored reference must really cover this section (custom rivers may lie outside it)
            _, rv_ = ref.window(grid)
            if not REF.covers(rv_, s2.polygon_mask(route.buffer(REF.NEAR_RIVER_M), grid) & rmask):
                sec_ref = None
                msgs.append(f"{sid}: the stored water map does not cover this section." if radar else
                            f"{sid}: the stored baseline does not cover this section; its baseline images were downloaded.")
        rad = pe = pb = None
        try:
            if radar:
                # ---- radar: flood passes and the baseline passes of the same orbits
                t = time.time()
                rad = S1.load(poly, crs, grid, (b0, b1), (e0, e1), cache, cfg.s1, cfg.s2, catalog, cancel, sub, cfg.min_valid_cover_pct)
                timing["read_event_s"] += time.time() - t
            else:
                # ---- flood period: choose the cleanest dates from the cheap scene classification, then read only those
                t = time.time()
                scenes, info = s2.search_scenes(poly, crs, e0, e1, cfg.s2, catalog)
                chosen, pick_rows, pick_note = ([], [], "")
                if scenes:
                    chosen, pick_rows, pick_note = s2.pick_clear_scenes(scenes, poly, crs, cache, cfg.s2, cfg.cloud, cfg.event_target_clear_pct,
                                                                       cfg.max_dates_event or 3, cancel)
                timing["search_and_pick_s"] += time.time() - t
                t = time.time()
                pe = s2.build_period("event", poly, crs, e0, e1, cache, cfg.s2, cfg.cloud, cfg.min_valid_cover_pct, sub, cancel, catalog, grid,
                                     None, scenes_override=chosen, extra_msgs=list(info["messages"]) + ([pick_note] if pick_note else []))
                timing["read_event_s"] += time.time() - t
                if sec_ref is None:
                    t = time.time()
                    pb = s2.build_period("baseline", poly, crs, b0, b1, cache, cfg.s2, cfg.cloud, cfg.min_valid_cover_pct, sub, cancel, catalog,
                                         grid, cfg.max_dates_baseline)
                    timing["read_baseline_s"] += time.time() - t
        except s2.ImageryError as e:
            rows.append(_failed_row(segd, str(e))); msgs.append(f"{sid}: {e}")
            continue
        if radar:
            obs_rows += [{"segment_id": sid, **r} for r in rad.observations]
            if not rad.event:
                which = "baseline" if any(r["period"] == "event" and r["used"] for r in rad.observations) else "event"
                why = f"{which}: {' '.join(rad.messages) or 'no usable radar image'}"
                rows.append(_failed_row(segd, why)); msgs.append(f"{sid}: {why}")
                continue
        else:
            for r in pe.observations:
                obs_rows.append({"segment_id": sid, "period": "event", **r})
        if not radar and pb is not None:
            for r in pb.observations:
                obs_rows.append({"segment_id": sid, "period": "baseline", **r})
        elif not radar:
            obs_rows.append({"segment_id": sid, "period": "baseline", "date": ",".join(sec_ref.meta.get("dates", [])), "scene_ids": "stored reference",
                             "valid_cover_pct": float("nan"), "cloud_masked_pct": float("nan"), "used": True})
        if not radar and (not pe.obs or (pb is not None and not pb.obs)):
            why = "; ".join(f"{p.label}: {' '.join(p.messages) or 'no usable imagery'}" for p in (pb, pe) if p is not None and not p.obs)
            rows.append(_failed_row(segd, why)); msgs.append(f"{sid}: {why}")
            continue

        # ---- masks: ground the river cannot flood, and built-up pixels, leave the analysis
        t = time.time()
        try:
            excl, minfo = A.exclusion_mask(grid, poly, crs, route, cache, catalog, cfg.masks, cfg.s2)
        except Exception as e:  # a failed mask must not stop the run; it is reported on the section
            excl, minfo = np.zeros(rmask.shape, bool), {"terrain": "unavailable", "builtup": "unavailable", "terrain_px": 0,
                                                       "builtup_px": 0, "warnings": [f"masks not applied: {e}"]}
        timing["masks_s"] += time.time() - t
        analysis = rmask & ~excl

        # ---- water classification, exclusion and cleaning
        t = time.time()
        seed = _river_seed(route, poly, grid, cfg.clean.seed_m)
        if radar:
            known_w, known_v = sec_ref.window(grid) if sec_ref is not None else (None, None)
            oe, ob, bw, bv, bn = S1.classify(rad, cfg.s1, known_w, known_v)
            W.apply_exclusion(oe, excl); W.apply_exclusion(ob, excl)
            bv = bv & ~excl
            bw = bw & bv
            base_dates = sorted({str(d) for _, days, _ in rad.baseline.values() for d in days})
        else:
            oe = W.classify_period(pe.obs, cfg.water, clean=cfg.clean, res=res_m, seed=seed)
            W.apply_exclusion(oe, excl)
        if not radar and sec_ref is not None:
            bw, bv = sec_ref.window(grid)
            bv = bv & ~excl
            bw = bw & bv
            bn = bv.astype(np.uint8)
            ob = []
            base_dates = sec_ref.meta.get("dates", [])
        elif not radar:
            ob = W.classify_period(pb.obs, cfg.water, clean=cfg.clean, res=res_m, seed=seed)
            W.apply_exclusion(ob, excl)
            bw, bv, _, bn = W.baseline_water(ob, cfg.water)
            base_dates = [str(o.obs_date) for o in pb.obs]
        clean_stats = {"new_patches_rejected": 0, "new_px_rejected": 0, "recession_px_restored": 0}
        for o in oe:
            o.water, st = W.clean_event_water(bw, bv, o.water, o.valid, res_m, cfg.clean, seed)
            for k in clean_stats:
                clean_stats[k] += st[k]
        totals_px["analysis"] += int(analysis.sum())
        totals_px["baseline_water"] += int((bw & bv & analysis).sum())
        for o in oe:                                       # flooded area of every single date, for the date comparison
            c_o = W.change_classes(bw, bv, o.water, o.valid)
            d_ = date_acc.setdefault(str(o.obs_date), {"new": 0, "rec": 0, "water": 0, "valid": 0, "comp": 0, "sections": 0})
            d_["new"] += int(((c_o == W.NEW_INUNDATION) & analysis).sum())
            d_["rec"] += int(((c_o == W.RECESSION) & analysis).sum())
            d_["water"] += int((o.water & o.valid & analysis).sum())
            d_["valid"] += int((o.valid & analysis).sum())
            d_["comp"] += int((bv & o.valid & analysis).sum())
            d_["sections"] += 1
        best, best_cov = W.best_observed(oe, analysis)
        mw, mv, en = W.max_observed(oe)
        cls_b = W.change_classes(bw, bv, best.water, best.valid)
        cls_m = W.change_classes(bw, bv, mw, mv)
        st_b = W.change_stats(cls_b, bw, bv, best.water, best.valid, analysis, res_m)
        st_m = W.change_stats(cls_m, bw, bv, mw, mv, analysis, res_m)
        wf, vf, src_f, fill_dates = W.fill_gaps(oe, best)           # cloud reduction: gaps of the best date filled from other event dates
        cls_f = W.change_classes(bw, bv, wf, vf)
        st_f = W.change_stats(cls_f, bw, bv, wf, vf, analysis, res_m)
        edge = W.edge_flag(best.water, best.valid, ring & analysis, cfg.water)
        unc = W.uncertainty(oe, best.water, analysis, res_m)
        timing["classify_s"] += time.time() - t
        ev_obs = oe if radar else pe.obs
        msg_section = (list(rad.messages) if radar else list(pe.messages) + (list(pb.messages) if pb is not None else [])) + list(minfo["warnings"])
        row = _section_row(segd, st_b, st_m, edge, unc, ev_obs, base_dates, str(best.obs_date), best_cov, segd["geometry_quality"], msg_section)
        n_rm, n_ex = int(rmask.sum()), int((excl & rmask).sum())
        row["section_area_km2"] = round(n_rm * pxa, 4)
        row["analysis_area_km2"] = round(int(analysis.sum()) * pxa, 4)
        row["excluded_area_km2"] = round(n_ex * pxa, 4)
        row["excluded_pct"] = round(100.0 * n_ex / max(n_rm, 1), 1)
        row["_px"]["excluded"] = n_ex
        if minfo["terrain"] == "unavailable" or minfo["builtup"] == "unavailable":
            row["flags"] = ";".join(x for x in (row["flags"], "mask_unavailable") if x)
        # confidence split: change pixels whose water index lay near the threshold (baseline or event) are uncertain
        near_ev = np.any([o.near for o in oe], axis=0)
        near_b = np.any([o.near for o in ob], axis=0) if ob else np.zeros_like(near_ev)
        near_all = near_b | best.near
        for nm_, cl_ in (("newly_inundated", W.NEW_INUNDATION), ("recession", W.RECESSION)):
            m_ = (cls_b == cl_) & analysis
            n_all, n_near = int(m_.sum()), int((m_ & near_all).sum())
            row[f"{nm_}_confident_area_km2"] = (n_all - n_near) * pxa
            row[f"{nm_}_near_threshold_pct"] = round(100.0 * n_near / n_all, 1) if n_all else 0.0
        if row["recession_near_threshold_pct"] >= 30.0 and row["recession_area_km2"] > 0.05:
            row["flags"] = ";".join(x for x in (row["flags"], "recession_mostly_near_threshold") if x)
        if row["newly_inundated_near_threshold_pct"] >= 30.0 and row["newly_inundated_area_km2"] > 0.05:
            row["flags"] = ";".join(x for x in (row["flags"], "new_inundation_mostly_near_threshold") if x)
        near_any = near_b | near_ev
        n_new_f = int(((cls_f == W.NEW_INUNDATION) & analysis).sum())
        n_new_f_near = int(((cls_f == W.NEW_INUNDATION) & analysis & near_any).sum())
        n_ev = int((vf & analysis).sum())
        row.update({
            "event_water_area_km2_filled": st_f["event_water"]["km2"], "newly_inundated_area_km2_filled": st_f["new_inundation"]["km2"],
            "newly_inundated_area_dunam_filled": st_f["new_inundation"]["dunam"],
            "newly_inundated_confident_area_km2_filled": (n_new_f - n_new_f_near) * pxa,
            "recession_area_km2_filled": st_f["recession"]["km2"], "net_water_area_change_km2_filled": st_f["net_change"]["km2"],
            "valid_coverage_pct_filled": st_f["valid_comparison_pct"],
            "event_filled_from_other_dates_pct": round(100.0 * int(((src_f > 0) & (src_f < 255) & analysis).sum()) / max(n_ev, 1), 1),
            "event_fill_dates": ",".join(str(d) for k, d in enumerate(fill_dates) if k > 0 and bool(((src_f == k) & analysis).any()))})
        row["_px"]["comparable_filled"] = st_f["comparable_px"]
        rows.append(row)
        if radar:
            base_prov = {"source": "radar+reference" if sec_ref is not None else "radar", "dates": base_dates,
                         "scene_ids": [x for _, _, ids in rad.baseline.values() for x in ids], "orbits": sorted(rad.baseline)}
            pick_rows = []
        elif sec_ref is not None:
            base_prov = {"source": "stored reference", "dates": base_dates, "reference_dir": str(cfg.reference_dir)}
        else:
            base_prov = {"source": "downloaded", "dates": [str(o.obs_date) for o in pb.obs], "scene_ids": [x for o in pb.obs for x in o.scene_ids]}
        prov[sid] = {"baseline": base_prov,
                     "event": {"dates": [str(o.obs_date) for o in ev_obs], "scene_ids": [x for o in ev_obs for x in o.scene_ids],
                               "date_choice": pick_rows},
                     "event_best_date": str(best.obs_date), "event_fill_dates_priority": [str(d) for d in fill_dates],
                     "masks": {k: minfo[k] for k in ("terrain", "builtup", "terrain_px", "builtup_px")},
                     "cleaning": clean_stats}
        # rasters (only inside this section's polygon, so every pixel has one owner)
        for c_ in (cls_b, cls_m, cls_f):
            c_[excl & rmask] = W.EXCLUDED

        def enc(w_, v_):
            return np.where(v_, w_.astype(np.uint8), 255).astype(np.uint8)
        _paste(arr["cls_best"], ggrid, cls_b, grid, rmask)
        _paste(arr["cls_max"], ggrid, cls_m, grid, rmask)
        _paste(arr["cls_filled"], ggrid, cls_f, grid, rmask)
        _paste(arr["event_water_filled"], ggrid, enc(wf, vf), grid, rmask)
        _paste(arr["event_source"], ggrid, src_f, grid, rmask)
        _paste(arr["baseline_water"], ggrid, enc(bw, bv), grid, rmask)
        _paste(arr["event_water_best"], ggrid, enc(best.water, best.valid), grid, rmask)
        _paste(arr["event_water_max"], ggrid, enc(mw, mv), grid, rmask)
        _paste(arr["baseline_obs"], ggrid, bn, grid, rmask)
        _paste(arr["event_obs"], ggrid, en, grid, rmask)
        _paste(arr["wet_count"], ggrid, np.sum([o.water & o.valid for o in oe], axis=0).astype(np.uint8), grid, rmask)
        if minfo.get("landcover") is not None:           # kept beyond the corridor edge: buildings nearby matter
            _paste(arr["landcover"], ggrid, minfo["landcover"], grid)
        if cfg.export_truecolor and radar:
            pic = S1.picture(rad, best.obs_date)
            if pic is not None:
                _paste(rgb["event"], ggrid, pic, grid, rmask)
        elif cfg.export_truecolor:
            _paste(rgb["event"], ggrid, _rgb8(pe.composite), grid, rmask)
            if pb is not None and "baseline" in rgb:
                _paste(rgb["baseline"], ggrid, _rgb8(pb.composite), grid, rmask)
        masks = {"new_inundation_best": (cls_b == W.NEW_INUNDATION), "new_inundation_max": (cls_m == W.NEW_INUNDATION),
                 "recession_best": (cls_b == W.RECESSION), "recession_max": (cls_m == W.RECESSION),
                 "baseline_water": bw & bv, "event_water_best": best.water & best.valid,
                 "event_water_max": mw & mv, "unobserved_best": (cls_b == W.UNOBSERVED),
                 "new_inundation_filled": (cls_f == W.NEW_INUNDATION), "recession_filled": (cls_f == W.RECESSION),
                 "excluded_areas": excl}
        for k, m in masks.items():
            m = m & rmask
            if m.any():
                g = W.vectorize(m, grid)
                g["segment_id"] = sid
                vec[k].append(g)
        del pb, pe, ob, oe, rad

    if "baseline" in rgb and not rgb["baseline"].any():
        del rgb["baseline"]                      # stored reference used everywhere: no baseline picture was downloaded
    ok_rows = [r for r in rows if r["status"] == "ok"]
    if not ok_rows:
        return AnalysisResult("no_imagery", run_dir, table=pd.DataFrame([{k: v for k, v in r.items() if k != "_px"} for r in rows]),
                              observations=pd.DataFrame(obs_rows),
                              messages=msgs + ["No section could be analysed. See the per-section messages; try different dates."])

    # ---- corridor totals (sum of the non-overlapping sections) and conservation checks
    tab = pd.DataFrame([{k: v for k, v in r.items() if k != "_px"} for r in rows])
    px = {r["segment_id"]: r["_px"] for r in rows}
    okm = tab.status == "ok"
    sum_cols = [c for c in tab.columns if c.endswith(("_km2", "_m2", "_dunam", "_km2_max", "_dunam_max", "_km2_filled", "_dunam_filled"))
                and c not in ("actual_length_km",)]
    tot = {c: float(tab.loc[okm, c].sum()) for c in sum_cols}
    region_px = sum(p["region"] for p in px.values())
    excl_px = sum(p.get("excluded", 0) for p in px.values())
    tot.update({"segment_id": "CORRIDOR", "start_chainage_km": float(tab.start_chainage_km.min()),
                "end_chainage_km": float(tab.end_chainage_km.max()),
                "actual_length_km": float(tab.loc[okm, "actual_length_km"].sum()),
                "valid_coverage_pct": round(100.0 * sum(p["comparable_best"] for p in px.values()) / max(region_px, 1), 2),
                "valid_coverage_pct_max": round(100.0 * sum(p["comparable_max"] for p in px.values()) / max(region_px, 1), 2),
                "valid_coverage_pct_filled": round(100.0 * sum(p.get("comparable_filled", 0) for p in px.values()) / max(region_px, 1), 2),
                "excluded_pct": round(100.0 * excl_px / max(region_px + excl_px, 1), 1),
                "status": "ok", "flags": f"{int((~okm).sum())} section(s) without imagery" if (~okm).any() else ""})
    tot["observation_quality"] = observation_quality(tot["valid_coverage_pct"])
    tab = pd.concat([tab, pd.DataFrame([tot])], ignore_index=True)

    g_px_region = int((arr["cls_best"] != 255).sum())
    g_new_best = int((arr["cls_best"] == W.NEW_INUNDATION).sum())
    g_new_max = int((arr["cls_max"] == W.NEW_INUNDATION).sum())
    g_new_fill = int((arr["cls_filled"] == W.NEW_INUNDATION).sum())
    checks = {
        "sum_of_section_pixels_equals_global_raster_pixels": {"sections_analysed_plus_excluded": int(region_px + excl_px), "global": g_px_region,
                                                              "ok": int(region_px + excl_px) == g_px_region},
        "global_raster_new_inundation_best_km2_equals_table": {
            "raster": g_new_best * pxa, "table": tot["newly_inundated_area_km2"],
            "ok": abs(g_new_best * pxa - tot["newly_inundated_area_km2"]) < 1e-6},
        "global_raster_new_inundation_max_km2_equals_table": {
            "raster": g_new_max * pxa, "table": tot["newly_inundated_area_km2_max"],
            "ok": abs(g_new_max * pxa - tot["newly_inundated_area_km2_max"]) < 1e-6},
        "global_raster_new_inundation_filled_km2_equals_table": {
            "raster": g_new_fill * pxa, "table": tot["newly_inundated_area_km2_filled"],
            "ok": abs(g_new_fill * pxa - tot["newly_inundated_area_km2_filled"]) < 1e-6},
        "partition_no_overlap_full_cover": R.check_partition(all_polys, corridor),
    }
    for k in ("new_inundation_best", "new_inundation_max"):
        if vec[k]:
            a = sum(float(g.area.sum()) for g in vec[k]) / 1e6
            col = "newly_inundated_area_km2" + ("" if k.endswith("best") else "_max")
            checks[f"vector_{k}_km2_equals_table"] = {"vector": a, "table": tot[col], "ok": abs(a - tot[col]) < 1e-3}
    checks["all_ok"] = all(v["ok"] for v in checks.values() if isinstance(v, dict) and "ok" in v)
    if not checks["all_ok"]:
        msgs.append("One or more conservation checks failed; see metadata.json.")
    prov["_timings_seconds"] = {k: round(v, 1) for k, v in timing.items()}

    # ---- exports
    monitor.stage("report")
    say("Writing outputs", 0.97)
    from . import export
    extras = _extras(cfg, arr, ggrid, tab, date_acc, totals_px, aoi, crs, pxa, sel, prov)
    files = export.write_all(cfg, run_dir, route, sel, polys, corridor, tab, pd.DataFrame(obs_rows), arr, rgb, ggrid, vec,
                             checks, prov, msgs, round(time.time() - t0, 1), crs, extras)
    say("Done", 1.0)
    return AnalysisResult("ok", run_dir, tab, pd.DataFrame(obs_rows), checks, msgs, files, extras)


def _extras(cfg, arr, ggrid, tab, date_acc, totals_px, aoi, crs, pxa, sel, prov) -> dict:
    """Numbers for the report: flooded area per date, accuracy indicators, study-area facts, optional validation."""
    n_an = max(totals_px["analysis"], 1)
    by_date = []
    for d_, v in sorted(date_acc.items()):
        by_date.append({"date": d_, "new_km2": v["new"] * pxa, "recession_km2": v["rec"] * pxa, "event_water_km2": v["water"] * pxa,
                        "observed_pct": round(100.0 * v["valid"] / n_an, 1), "comparable_pct": round(100.0 * v["comp"] / n_an, 1),
                        "sections": v["sections"]})
    cf = arr["cls_filled"]
    new = cf == W.NEW_INUNDATION
    inside = cf != 255
    edges = int(((new[:, 1:] != new[:, :-1]) & inside[:, 1:] & inside[:, :-1]).sum() +
                ((new[1:, :] != new[:-1, :]) & inside[1:, :] & inside[:-1, :]).sum())
    area = float(new.sum()) * pxa
    band = edges * ggrid.res * (ggrid.res / 2.0) / 1e6          # half a pixel along every boundary
    c = tab[tab.segment_id == "CORRIDOR"].iloc[0]
    acc = {"new_km2": area, "boundary_uncertainty_km2": band, "low_km2": max(area - band, 0.0), "high_km2": area + band,
           "confident_km2": float(c.get("newly_inundated_confident_area_km2_filled", float("nan"))),
           "valid_coverage_pct": float(c["valid_coverage_pct_filled"]), "excluded_pct": float(c.get("excluded_pct", 0.0)),
           "pixel_m": ggrid.res, "min_patch_m2": cfg.clean.min_change_px * ggrid.res ** 2, "n_dates": len(by_date)}
    validation = None
    if cfg.validation_path:
        try:
            g = gpd.read_file(cfg.validation_path, layer=cfg.validation_layer).to_crs(crs)
            ref_m = s2.polygon_mask(compat.union_all(g.geometry.make_valid()), ggrid)
            comp = np.isin(cf, (W.NON_WATER, W.BASELINE_WATER, W.NEW_INUNDATION, W.RECESSION))
            truth = ref_m & comp & (cf != W.BASELINE_WATER)
            tp, fp, fn = int((new & truth).sum()), int((new & ~truth & comp).sum()), int((~new & truth).sum())
            tn = int((~new & ~truth & comp).sum())
            div = lambda a, b: round(a / b, 3) if b else None
            validation = {"precision": div(tp, tp + fp), "recall": div(tp, tp + fn), "f1": div(2 * tp, 2 * tp + fp + fn),
                          "iou": div(tp, tp + fp + fn), "overall_accuracy": div(tp + tn, tp + tn + fp + fn),
                          "tp_km2": tp * pxa, "fp_km2": fp * pxa, "fn_km2": fn * pxa, "reference_km2": float(truth.sum()) * pxa}
        except Exception as e:
            validation = {"error": str(e)}
    study = {"given": aoi is not None, "area_km2": (aoi.area / 1e6) if aoi is not None else None,
             "analysed_km2": float(totals_px["analysis"]) * pxa, "baseline_water_km2": float(totals_px["baseline_water"]) * pxa,
             "sections": list(sel.segment_id), "length_km": float(sel["actual_length_km"].sum())}
    src = sorted({v["baseline"]["source"] for v in prov.values() if isinstance(v, dict) and "baseline" in v})
    return {"by_date": by_date, "accuracy": acc, "validation": validation, "study": study, "baseline_sources": src}


def build_reference_baseline(cfg: AnalysisConfig, progress: Optional[Callable[[str, float], None]] = None,
                             cancel: Optional[Callable[[], bool]] = None, catalog=None,
                             out_dir: Optional[Path] = None) -> Path:
    """Compute the baseline water mask for ALL sections of the route once, with the cleaning and masks of `cfg`, and store it
    as the reference (baseline_water.tif + reference.json). Uses the corridor buffer of cfg, so build it with the widest
    buffer you will ever run (2000 m)."""
    from osgeo import gdal
    say = progress or (lambda m, f: None)
    b0, b1 = (date.fromisoformat(x) for x in cfg.baseline)
    cfg.sections = cfg.first_section = cfg.last_section = None
    rcfg, route, all_sections, corridor, all_polys, sel = _prepare(cfg)
    polys = all_polys.set_index("segment_id")
    crs, res_m = rcfg.crs, cfg.s2.res_m
    ggrid = s2.Grid.from_geom(compat.union_all(polys.geometry), crs, res_m)
    arr = np.full((ggrid.ny, ggrid.nx), 255, np.uint8)
    catalog = catalog or s2.open_catalog(cfg.s2.http_timeout_s)
    cache = Path(cfg.cache_dir)
    secinfo, all_dates = {}, set()
    out_dir = Path(out_dir or cfg.reference_dir)
    ckdir = out_dir / "_checkpoints"                  # one file per finished section: an interrupted build resumes where it stopped
    ckdir.mkdir(parents=True, exist_ok=True)
    for i, seg in enumerate(sel.itertuples(index=False)):
        if cancel and cancel():
            raise s2.Cancelled()
        sid = seg.segment_id
        say(f"reference {sid} ({i + 1} of {len(sel)})", i / len(sel))
        poly = polys.geometry[sid]
        grid = s2.Grid.from_geom(poly, crs, res_m)
        rmask = s2.polygon_mask(poly, grid)
        ck = ckdir / f"{sid}.npz"
        if ck.exists():
            z = np.load(ck, allow_pickle=True)
            _paste(arr, ggrid, z["out"], grid, rmask)
            secinfo[sid] = json.loads(str(z["info"]))
            all_dates.update(secinfo[sid].get("dates", []))
            continue
        pb = s2.build_period("baseline", poly, crs, b0, b1, cache, cfg.s2, cfg.cloud, cfg.min_valid_cover_pct,
                             lambda m, f, i=i: say(m, (i + f) / len(sel)), cancel, catalog, grid, cfg.max_dates_baseline)
        if not pb.obs:
            secinfo[sid] = {"status": "no_imagery", "messages": pb.messages}
            continue
        try:
            excl, minfo = A.exclusion_mask(grid, poly, crs, route, cache, catalog, cfg.masks, cfg.s2)
        except Exception as e:
            excl, minfo = np.zeros(rmask.shape, bool), {"warnings": [f"masks not applied: {e}"]}
        ob = W.classify_period(pb.obs, cfg.water, clean=cfg.clean, res=res_m, seed=_river_seed(route, poly, grid, cfg.clean.seed_m))
        W.apply_exclusion(ob, excl)
        bw, bv, _, _ = W.baseline_water(ob, cfg.water)
        union = np.any([o.water for o in ob], axis=0) & rmask             # water on any date: the stored water should be close to it
        n_w, n_u = int((bw & rmask).sum()), int(union.sum())
        qa_warn = ([f"the stored water ({n_w * res_m * res_m / 1e6:.2f} km2) is much smaller than the water seen on any date "
                    f"({n_u * res_m * res_m / 1e6:.2f} km2): the dates disagree here"] if n_u and n_w < 0.6 * n_u else [])
        out = np.where(bv, bw.astype(np.uint8), 255).astype(np.uint8)
        _paste(arr, ggrid, out, grid, rmask)
        dates = [str(o.obs_date) for o in pb.obs]
        all_dates.update(dates)
        secinfo[sid] = {"status": "ok", "dates": dates, "scene_ids": [x for o in pb.obs for x in o.scene_ids],
                        "valid_pct": round(100.0 * int((bv & rmask).sum()) / max(int(rmask.sum()), 1), 1),
                        "water_km2": round(n_w * res_m * res_m / 1e6, 3), "water_any_date_km2": round(n_u * res_m * res_m / 1e6, 3),
                        "warnings": list(minfo.get("warnings", [])) + qa_warn}
        np.savez_compressed(ck, out=out, info=json.dumps(secinfo[sid]))
        del pb, ob
    out_dir.mkdir(parents=True, exist_ok=True)
    tif = s2.write_geotiff(out_dir / REF.FILE_TIF, arr, ggrid, nodata=255, overviews="NEAREST",
                           descriptions=["1 water, 0 non-water, 255 no data (dry-season reference)"])
    meta = {"created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "baseline_range": list(cfg.baseline),
            "dates": sorted(all_dates), "buffer_m": cfg.buffer_m, "route_sha": REF.file_hash(cfg.route_path),
            "route_file": Path(cfg.route_path).name, "settings": REF.settings_fingerprint(cfg), "sections": secinfo,
            "note": "Dry-season water mask of the river. Rebuild when the river bed or the season changes (at least yearly)."}
    (out_dir / REF.FILE_JSON).write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    say("reference written", 1.0)
    return tif
