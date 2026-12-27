"""A run over a long stretch (up to the whole river): split into parts of a few sections, run each part with the normal
analysis, then merge tables, polygons, rasters and the Arabic report into one run folder.

Why parts: one run keeps its rasters in memory for the bounding box of the whole stretch. A river that runs
diagonally over 1,000 km would need tens of gigabytes. Parts keep memory small, can be repeated or resumed (finished parts
are reused when the same run folder is used again), and failing parts never lose the others.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
from osgeo import gdal

from . import pipeline as P
from . import river as R
from . import monitor
from . import s2

gdal.UseExceptions()
CHUNK_SECTIONS = 4                         # 40 km per part
RASTERS = ("change_classes_filled.tif", "change_classes_best.tif", "change_classes_max.tif", "event_water_filled.tif",
           "event_water_best.tif", "event_water_max.tif", "event_source_date.tif", "baseline_valid_obs_count.tif",
           "baseline_water.tif", "truecolor_event.tif",
           "event_wet_count.tif", "event_valid_obs_count.tif", "landcover.tif")


def _sum_cols(tab):
    return [c for c in tab.columns if c.endswith(("_km2", "_m2", "_dunam", "_km2_max", "_dunam_max", "_km2_filled", "_dunam_filled"))
            and c not in ("actual_length_km",)]


def _wavg(df, col, w):
    d = df[[col, w]].dropna()
    return float((d[col] * d[w]).sum() / d[w].sum()) if len(d) and d[w].sum() > 0 else float("nan")


def lost_rows(segs: dict, ids: list, why: str) -> pd.DataFrame:
    """One "not observed" row per section of a part that gave no result."""
    return pd.DataFrame([{k: v for k, v in P._failed_row(segs[i], why).items() if k != "_px"} for i in ids])


def merge_tables(parts_tabs: list) -> pd.DataFrame:
    sec = pd.concat([t[t.segment_id != "CORRIDOR"] for t in parts_tabs], ignore_index=True)
    ok = sec[sec.status == "ok"]
    tot = {c: float(ok[c].sum()) for c in _sum_cols(sec)}
    w = "analysis_area_km2" if "analysis_area_km2" in ok else "section_area_km2"
    tot.update({"segment_id": "CORRIDOR", "start_chainage_km": float(sec.start_chainage_km.min()), "end_chainage_km": float(sec.end_chainage_km.max()),
                "actual_length_km": float(ok.actual_length_km.sum()),
                "valid_coverage_pct": round(_wavg(ok, "valid_coverage_pct", w), 2),
                "valid_coverage_pct_max": round(_wavg(ok, "valid_coverage_pct_max", w), 2),
                "valid_coverage_pct_filled": round(_wavg(ok, "valid_coverage_pct_filled", w), 2),
                "excluded_pct": round(_wavg(ok, "excluded_pct", "section_area_km2"), 1) if "excluded_pct" in ok else 0.0,
                "status": "ok", "flags": f"{int((sec.status != 'ok').sum())} section(s) without imagery" if (sec.status != "ok").any() else ""})
    tot["observation_quality"] = P.observation_quality(tot["valid_coverage_pct"])
    return pd.concat([sec, pd.DataFrame([tot])], ignore_index=True)


def merge_extras(parts: list, n_parts: int) -> dict:
    """parts: list of the extras dicts of the finished parts."""
    an_total = sum(e["study"]["analysed_km2"] for e in parts) or 1e-9
    dates = {}
    for e in parts:
        a = e["study"]["analysed_km2"]
        for r in e["by_date"]:
            d = dates.setdefault(r["date"], {"date": r["date"], "new_km2": 0.0, "recession_km2": 0.0, "event_water_km2": 0.0,
                                             "_obs": 0.0, "_comp": 0.0, "sections": 0})
            d["new_km2"] += r["new_km2"]; d["recession_km2"] += r["recession_km2"]; d["event_water_km2"] += r["event_water_km2"]
            d["_obs"] += r["observed_pct"] * a; d["_comp"] += r["comparable_pct"] * a; d["sections"] += r["sections"]
    by_date = []
    for k in sorted(dates):
        d = dates[k]
        by_date.append({"date": k, "new_km2": d["new_km2"], "recession_km2": d["recession_km2"], "event_water_km2": d["event_water_km2"],
                        "observed_pct": round(d["_obs"] / an_total, 1), "comparable_pct": round(d["_comp"] / an_total, 1), "sections": d["sections"]})
    acc = {"new_km2": sum(e["accuracy"]["new_km2"] for e in parts), "boundary_uncertainty_km2": sum(e["accuracy"]["boundary_uncertainty_km2"] for e in parts),
           "confident_km2": sum(e["accuracy"]["confident_km2"] for e in parts if e["accuracy"]["confident_km2"] == e["accuracy"]["confident_km2"]),
           "valid_coverage_pct": sum(e["accuracy"]["valid_coverage_pct"] * e["study"]["analysed_km2"] for e in parts) / an_total,
           "excluded_pct": sum(e["accuracy"]["excluded_pct"] * e["study"]["analysed_km2"] for e in parts) / an_total,
           "pixel_m": parts[0]["accuracy"]["pixel_m"], "min_patch_m2": parts[0]["accuracy"]["min_patch_m2"], "n_dates": len(by_date)}
    acc["low_km2"] = max(acc["new_km2"] - acc["boundary_uncertainty_km2"], 0.0)
    acc["high_km2"] = acc["new_km2"] + acc["boundary_uncertainty_km2"]
    vals = [e["validation"] for e in parts if e.get("validation") and "error" not in e["validation"]]
    validation = None
    if vals:
        tp, fp, fn = (sum(v[k] for v in vals) for k in ("tp_km2", "fp_km2", "fn_km2"))
        div = lambda a, b: round(a / b, 3) if b else None
        validation = {"precision": div(tp, tp + fp), "recall": div(tp, tp + fn), "f1": div(2 * tp, 2 * tp + fp + fn), "iou": div(tp, tp + fp + fn),
                      "overall_accuracy": None, "tp_km2": tp, "fp_km2": fp, "fn_km2": fn, "reference_km2": tp + fn}
    study = {"given": any(e["study"]["given"] for e in parts), "area_km2": None, "analysed_km2": an_total,
             "baseline_water_km2": sum(e["study"]["baseline_water_km2"] for e in parts),
             "sections": [s for e in parts for s in e["study"]["sections"]], "length_km": sum(e["study"]["length_km"] for e in parts)}
    src = sorted({s for e in parts for s in e.get("baseline_sources", [])})
    return {"by_date": by_date, "accuracy": acc, "validation": validation, "study": study, "baseline_sources": src, "parts": n_parts}


def _mosaic(files: list, out: Path, nodata, bands=1):
    vrt = out.with_suffix(".vrt")
    gdal.BuildVRT(str(vrt), [str(f) for f in files], srcNodata=nodata, VRTNodata=nodata)
    gdal.Translate(str(out), str(vrt), format="GTiff", creationOptions=["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"])
    ds = gdal.Open(str(out), gdal.GA_Update)
    ds.BuildOverviews("NEAREST", [2, 4, 8, 16, 32])
    ds = None
    vrt.unlink(missing_ok=True)


def run_long(cfg: P.AnalysisConfig, progress: Optional[Callable[[str, float], None]] = None, cancel=None,
             chunk_sections: int = CHUNK_SECTIONS, today=None) -> P.AnalysisResult:
    t0 = time.time()
    say = progress or (lambda m, f: None)
    from datetime import date as _d
    if any(s2.check_dates(_d.fromisoformat(x[0]), _d.fromisoformat(x[1]), today)["status"] == "future" for x in (cfg.baseline, cfg.event)):
        return P.run_analysis(cfg, progress, cancel, today=today)       # saves the settings to run later; nothing to split
    rcfg, route, all_sections, corridor, all_polys, sel = P._prepare(cfg)
    aoi, sel = P._apply_aoi(cfg, rcfg, all_polys, sel)
    length = float(sel["actual_length_km"].sum())
    if length <= cfg.max_stretch_km + 0.5:
        return P.run_analysis(cfg, progress, cancel, today=today)
    ids = list(sel.segment_id)
    chunks = [ids[i:i + chunk_sections] for i in range(0, len(ids), chunk_sections)]
    e0 = cfg.event[0].replace("-", ""), cfg.event[1].replace("-", "")
    name = cfg.run_name or f"long_{e0[0]}_{e0[1]}_{os.environ.get('EFM_STAMP') or time.strftime('%Y%m%d_%H%M%S')}"
    run_dir = Path(cfg.out_dir) / name
    parts_dir = run_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    cfg.save(run_dir / "config.json")
    catalog = s2.open_catalog(cfg.s2.http_timeout_s)
    monitor.total_sections(len(ids))
    say(f"Long stretch: {length:.0f} km, {len(ids)} sections, run in {len(chunks)} parts of up to {chunk_sections * cfg.section_km:g} km.", 0.0)
    tabs, extras, obs, msgs, done_dirs, failed = [], [], [], [], [], []
    lost = []                                       # sections of the parts that could not be analysed: listed, never dropped
    segs = {r["segment_id"]: r for r in sel.to_dict("records")}
    for i, ch in enumerate(chunks):
        if cancel and cancel():
            return P.AnalysisResult("cancelled", run_dir, messages=["Cancelled by the user."])
        pname = f"part_{i + 1:03d}"
        pdir = parts_dir / pname
        cache_ok = ((pdir / "part_extras.json").exists() and (pdir / "tables" / "section_statistics.csv").exists()
                    and (pdir / "rasters" / "change_classes_filled.tif").exists())   # gone once a finished run was tidied
        say(f"Part {i + 1} of {len(chunks)} ({ch[0]} to {ch[-1]})", i / len(chunks))
        if cache_ok:                                   # finished before: reuse (resume after an interruption)
            tab = pd.read_csv(pdir / "tables" / "section_statistics.csv")
            ex = json.loads((pdir / "part_extras.json").read_text(encoding="utf-8"))
            ob = pd.read_csv(pdir / "tables" / "observations.csv") if (pdir / "tables" / "observations.csv").exists() else pd.DataFrame()
            tabs.append(tab); extras.append(ex); obs.append(ob); done_dirs.append(pdir)
            continue
        c = P.AnalysisConfig.from_dict(cfg.to_dict())
        c.sections, c.first_section, c.last_section = ch, None, None
        c.out_dir, c.run_name, c.allow_long = str(parts_dir), pname, True
        c.priority = False                             # one list for the whole stretch, made after merging
        try:
            res = P.run_analysis(c, progress=lambda m, f, i=i: say(m, (i + f) / len(chunks)), cancel=cancel, catalog=catalog, today=today)
        except (R.RouteError, s2.ImageryError, s2.DateRangeError) as e:
            failed.append(f"{ch[0]} to {ch[-1]}: {e}"); msgs.append(f"Part {i + 1} ({ch[0]} to {ch[-1]}) failed: {e}")
            lost.append(lost_rows(segs, ch, str(e)))
            continue
        if res.status == "future":
            return res
        if res.status == "cancelled":
            return res
        if res.status != "ok":
            failed.append(f"{ch[0]} to {ch[-1]}"); msgs += [f"Part {i + 1}: {m}" for m in res.messages]
            lost.append(res.table if res.table is not None else lost_rows(segs, ch, " ".join(res.messages)))
            continue
        (pdir / "part_extras.json").write_text(json.dumps(res.extras, default=str), encoding="utf-8")
        tabs.append(res.table); extras.append(res.extras); obs.append(res.observations); done_dirs.append(pdir)
        msgs += [f"{ch[0]}: {m}" for m in res.messages if m]
    if not tabs:
        return P.AnalysisResult("no_imagery", run_dir, messages=msgs + ["No part could be analysed. Try different dates."])

    monitor.stage("report")
    say("Merging the parts", 0.96)
    tab = merge_tables(tabs + lost)
    ex = merge_extras(extras, len(done_dirs))
    obs_df = pd.concat([o for o in obs if len(o)], ignore_index=True) if any(len(o) for o in obs) else pd.DataFrame()
    # vectors: concatenate every layer of every part
    gpkg = run_dir / "vectors" / "flood_change.gpkg"
    gpkg.parent.mkdir(parents=True, exist_ok=True)
    if gpkg.exists():
        gpkg.unlink()
    layers = []
    names = []
    for d in done_dirs:
        names += json.loads((d / "metadata.json").read_text(encoding="utf-8")).get("vector_layers", [])
    for ln in dict.fromkeys(names):
        gs = []
        for d in done_dirs:
            try:
                gs.append(gpd.read_file(d / "vectors" / "flood_change.gpkg", layer=ln))
            except Exception:
                pass
        gs = [g for g in gs if len(g)]
        if gs:
            gpd.GeoDataFrame(pd.concat(gs, ignore_index=True), crs=gs[0].crs).to_file(gpkg, layer=ln, driver="GPKG")
            layers.append(ln)
    # rasters: one mosaic per product
    rdir = run_dir / "rasters"
    rdir.mkdir(exist_ok=True)
    for rn in RASTERS:
        fl = [d / "rasters" / rn for d in done_dirs if (d / "rasters" / rn).exists()]
        if fl:
            _mosaic(fl, rdir / rn, 0 if rn.startswith(("truecolor", "landcover", "event_valid", "baseline_valid")) else 255)
    from . import export
    first_styles = done_dirs[0] / "styles"
    if first_styles.exists():
        import shutil
        shutil.copytree(first_styles, run_dir / "styles", dirs_exist_ok=True)
    checks = {"all_ok": True, "parts": len(done_dirs), "failed_parts": failed}
    files = {"config": str(run_dir / "config.json"), "flood_change.gpkg": str(gpkg), "tables": str(run_dir / "tables")}
    export._write_tables(run_dir / "tables", tab, obs_df, checks, cfg, files)
    secs = round(time.time() - t0, 1)
    meta = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "runtime_seconds": secs, "config": cfg.to_dict(), "vector_layers": layers,
            "parts": [d.name for d in done_dirs], "failed_parts": failed, "messages": msgs,
            "note": "Merged from parts; every part has its own metadata.json with scene ids."}
    (run_dir / "metadata.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    from . import report_ar
    try:
        geoms = all_polys.set_index("segment_id").geometry
        missed = [geoms[s] for s in tab.loc[(tab.segment_id != "CORRIDOR") & (tab.status != "ok"), "segment_id"]]
        files.update(report_ar.write_report_long(cfg, run_dir, tab, ex, msgs, gpkg, secs, missed))
    except Exception as e:
        msgs.append(f"The Arabic summary report could not be written: {e}")
    files["report"] = files.get("report_ar", "")
    if failed:
        msgs.append(f"{len(failed)} part(s) could not be analysed: " + "; ".join(failed))
    say("Done", 1.0)
    return P.AnalysisResult("ok", run_dir, tab, obs_df, checks, msgs, files, ex)
