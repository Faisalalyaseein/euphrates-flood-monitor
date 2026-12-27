"""Human review of a finished run: list the new-inundation patches, keep the decisions, and approve the corrected result.

The run's own files are never changed. Everything goes into <run>/review:
  review.gpkg    one row per patch (status kept / removed, plus hand-drawn areas); the QGIS dock edits this file
  approved.gpkg  the approved polygons
  summary.json   the report with the approved numbers (the dock turns it into a PDF)
  review.json    who approved, when, and the numbers
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from osgeo import gdal, ogr, osr  # must precede geopandas/pyproj (PROJ DLL binding)

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy import ndimage
from shapely.ops import unary_union

from . import __version__, report_ar, s2
from .lang import T
from . import water as W

gdal.UseExceptions()

FAR_M = 300.0            # a patch farther than this from the river is flagged for review, never removed by itself
SEED_M = 150.0           # water within this distance of the river line belongs to the river
LAYER = "patches"
S8 = np.ones((3, 3), bool)


class ReviewError(RuntimeError):
    pass


def _raster(path: Path, bands=1):
    ds = gdal.Open(str(path))
    a = ds.ReadAsArray()
    return (a if bands > 1 else np.asarray(a)), ds.GetGeoTransform(), ds.GetProjection()


def _run_files(run_dir: Path):
    cls = run_dir / "rasters" / "change_classes_filled.tif"
    if not cls.exists():
        raise ReviewError("هذا المجلد لا يحوي نتيجة تحليل (rasters/change_classes_filled.tif).")
    cfg = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    return cls, cfg


def _route(run_dir: Path, cfg: dict):
    """The river line saved with the run's results (the folder may have been moved), else the one named in its settings.
    A run made of parts stores the line once per part, so repeats are dropped. The lines are not merged (slow and needless)."""
    try:
        g = gpd.read_file(run_dir / "vectors" / "flood_change.gpkg", layer="river_route")
    except Exception:
        g = gpd.read_file(cfg["route_path"], layer=cfg.get("route_layer") or None)
    g = g.to_crs("EPSG:32638") if g.crs else g.set_crs("EPSG:32638")
    lines = {shapely.to_wkb(x): x for x in shapely.get_parts(np.asarray(g.geometry.values))}
    return shapely.multilinestrings(list(lines.values()))


def _line_mask(route, gt, shape) -> np.ndarray:
    """Pixels the river line passes through."""
    out = np.zeros(shape, bool)
    pts = shapely.get_coordinates(shapely.segmentize(route, gt[1] / 2))       # a vertex every half pixel
    c = np.floor((pts[:, 0] - gt[0]) / gt[1]).astype(int)
    r = np.floor((pts[:, 1] - gt[3]) / gt[5]).astype(int)
    ok = (r >= 0) & (r < shape[0]) & (c >= 0) & (c < shape[1])
    out[r[ok], c[ok]] = True
    return out


def river_distance(base_water: np.ndarray, line: np.ndarray, res: float) -> np.ndarray:
    """Metres from the edge of the river. The river is the reference water on the line, after thin links (canals, ditches up to
    about 20 m) are cut, so a patch that only hangs on a canal chain still counts as far. The line itself fills any gap."""
    body = ndimage.binary_opening(base_water, structure=S8)
    lab, n = ndimage.label(body, structure=S8)
    keep = np.zeros_like(body)
    if n and line.any():
        near = ndimage.distance_transform_edt(~line) * res <= SEED_M
        touch = np.unique(lab[near & body])
        keep = np.isin(lab, touch[touch > 0])
    river = keep | line
    if not river.any():
        return np.full(base_water.shape, np.inf, np.float32)
    return ndimage.distance_transform_edt(~river) * res


def _labels(cls: np.ndarray):
    return ndimage.label(cls == W.NEW_INUNDATION, structure=S8)


def _polygons(lab: np.ndarray, gt, wkt) -> dict:
    """{patch id: geometry} of the labelled raster."""
    h, w = lab.shape
    src = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Int32)
    src.SetGeoTransform(gt)
    src.SetProjection(wkt)
    src.GetRasterBand(1).WriteArray(lab.astype(np.int32))
    vds = ogr.GetDriverByName("Memory").CreateDataSource("p")
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    layer = vds.CreateLayer("p", srs)
    layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    gdal.Polygonize(src.GetRasterBand(1), src.GetRasterBand(1), layer, 0)       # the label itself is the mask (0 = none)
    parts = {}
    for f in layer:
        parts.setdefault(f.GetField("id"), []).append(shapely.from_wkb(bytes(f.GetGeometryRef().ExportToWkb())))
    return {i: unary_union(g) for i, g in parts.items()}


def _multi(g):
    return g if g.geom_type == "MultiPolygon" else shapely.multipolygons(shapely.get_parts(g))


def prepare(run_dir) -> dict:
    """Make the review file once; a later call keeps the decisions already taken."""
    run_dir = Path(run_dir)
    out = run_dir / "review" / "review.gpkg"
    if out.exists():
        g = gpd.read_file(out, layer=LAYER)
        return {"review": str(out), "patches": int((g.source == "auto").sum()), "new": False}
    cls_path, cfg = _run_files(run_dir)
    cls, gt, wkt = _raster(cls_path)
    base = _raster(run_dir / "rasters" / "baseline_water.tif")[0] == 1
    res = float(gt[1])
    lab, n = _labels(cls)
    if n == 0:
        raise ReviewError("ما توجد بقع غمر جديدة بهذه النتيجة حتى تراجعها.")
    idx = np.arange(1, n + 1)
    dist = river_distance(base, _line_mask(_route(run_dir, cfg), gt, cls.shape), res)
    far = ndimage.median(np.minimum(dist, 1e7), lab, index=idx)
    area = np.bincount(lab.ravel(), minlength=n + 1)[1:] * res * res
    polys = _polygons(lab, gt, wkt)
    g = gpd.GeoDataFrame({
        "patch_id": idx.astype("int32"), "source": "auto", "area_m2": area.astype(float), "dist_m": np.round(far).astype(float),
        "status": "kept", "reason": "", "reviewer": "", "changed": ""},
        geometry=[_multi(polys[i]) for i in idx], crs="EPSG:32638")
    out.parent.mkdir(exist_ok=True)
    g.to_file(out, layer=LAYER, driver="GPKG", geometry_type="MultiPolygon")
    return {"review": str(out), "patches": n, "new": True}


def _rasterize(geoms, gt, wkt, shape) -> np.ndarray:
    h, w = shape
    mem = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(gt)
    mem.SetProjection(wkt)
    vds = ogr.GetDriverByName("Memory").CreateDataSource("a")
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt)
    layer = vds.CreateLayer("a", srs)
    for g in geoms:
        f = ogr.Feature(layer.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkb(shapely.to_wkb(g)))
        layer.CreateFeature(f)
    gdal.RasterizeLayer(mem, [1], layer, burn_values=[1])
    return mem.ReadAsArray() == 1


def numbers(g: gpd.GeoDataFrame, far_m: float = FAR_M) -> dict:
    """Areas in m2 from the review rows. Automatic patches keep their pixel area; a drawn area counts only where no kept
    patch already covers it."""
    auto = g[g.source == "auto"]
    kept = auto[auto.status != "removed"]
    removed = auto[auto.status == "removed"]
    drawn = g[(g.source == "manual") & (g.status != "removed")]
    added = 0.0
    if len(drawn):
        u = unary_union([shapely.make_valid(x) for x in drawn.geometry])
        if len(kept):
            u = u.difference(unary_union(list(kept.geometry)))
        added = float(u.area)
    reasons = {}
    for r in removed.itertuples():
        k = r.reason or "بلا سبب"
        reasons[k] = reasons.get(k, 0) + 1
    return {"auto_m2": float(auto.area_m2.sum()), "removed_m2": float(removed.area_m2.sum()), "added_m2": added,
            "approved_m2": float(kept.area_m2.sum()) + added, "removed_n": len(removed), "added_n": len(drawn), "reasons": reasons,
            "far_m": float(far_m), "far_kept_n": int((kept.dist_m > far_m).sum())}


REASONS_EN = {"رمل أو أرض ملساء": "Sand or smooth ground", "ظل غيم أو تضاريس": "Cloud or terrain shadow", "بناية أو سقف": "Building or roof",
              "حقل مسقي أو حوض": "Irrigated field or basin", "قناة أو بحيرة دائمة": "Canal or permanent lake", "سبب آخر": "Other reason"}


def approved_summary(s: dict, n: dict, reviewer: str, when: str) -> dict:
    """The automatic report's summary with the approved numbers on top. The automatic ones stay visible."""
    f = report_ar._f
    km = {k: n[k] / 1e6 for k in ("auto_m2", "removed_m2", "added_m2", "approved_m2")}
    dunam = n["approved_m2"] / W.DUNAM_M2
    s = json.loads(json.dumps(s))
    s["title"] = T("تقرير المساحات المغمورة (معتمد بعد المراجعة)", "Inundated areas (approved after review)")
    removed, added = f(km['removed_m2'], 3), f(km['added_m2'], 3)
    change = T(f"المحذوف {removed} كم² (عدد البقع: {n['removed_n']})، المضاف {added} كم² (عدد المساحات: {n['added_n']})",
               f"removed {removed} km² ({n['removed_n']} patches), added {added} km² ({n['added_n']} areas)")
    ok, auto = f(km['approved_m2'], 3), f(km['auto_m2'], 3)
    s["meta"] = s["meta"] + [[T("المراجعة", "Review"), T(f"{reviewer}، {report_ar.L(when[:10])}: {change}", f"{reviewer}, {when[:10]}: {change}")]]
    s["kpis"] = [[T("المعتمد بعد المراجعة", "Approved after review"), T(f"{ok} كم²", f"{ok} km²")], [T("بالدونم", "In dunam"), f"{dunam:,.0f}"],
                 [T("الآلي قبل المراجعة", "Automatic, before review"), T(f"{auto} كم²", f"{auto} km²")], s["kpis"][3]]
    s["read"] = [T(f"المساحة المعتمدة بعد المراجعة نحو {ok} كم² ({dunam:,.0f} دونماً). النتيجة الآلية كانت {auto} كم²؛ {change}.",
                   f"The approved area after review is about {ok} km² ({dunam:,.0f} dunam). The automatic result was {auto} km²; {change}.")] + s["read"][1:]
    s["date_table"] = s["date_table"] + [[T("المعتمد بعد المراجعة", "Approved after review"), f(km["approved_m2"], 3), "-", "-"]]
    s["chart_flag"] = T(" (النتيجة الآلية قبل المراجعة)", " (automatic result, before review)")
    s["generated"], s["engine_version"] = when, __version__
    notes = [T("الخريطة تعرض النتيجة المعتمدة. الرسوم والأرقام حسب التاريخ تعرض النتيجة الآلية قبل المراجعة.",
               "The map shows the approved result. The charts and the figures by date show the automatic result, before review.")]
    if n["far_kept_n"]:
        notes.append(T(f"بقع أبعد من {n['far_m']:.0f} م عن النهر أبقاها المراجع واعتُبرت غمراً: {n['far_kept_n']}.",
                       f"Patches farther than {n['far_m']:.0f} m from the river that the reviewer kept as inundation: {n['far_kept_n']}."))
    if n["reasons"]:
        notes.append(T("أسباب الحذف: ", "Reasons for removing: ")
                     + T("، ", ", ").join(f"{T(k, REASONS_EN.get(k, k))} ({v})" for k, v in n["reasons"].items()) + ".")
    s["notes"] = notes + s["notes"]
    s["accuracy_note"] = T("مؤشرات الدقة أعلاه للنتيجة الآلية. المراجعة تمت على الصور وليست تحققاً ميدانياً.",
                           "The accuracy indicators above are for the automatic result. The review was made on the images and is not a field check.")
    return s


def _missed_geoms(vectors: Path) -> list:
    try:
        sec = gpd.read_file(vectors, layer="sections")
        return list(sec[sec.status != "ok"].geometry)
    except Exception:
        return []


def approve(run_dir, reviewer: str, now=None, far_m: float = FAR_M) -> dict:
    run_dir = Path(run_dir)
    folder = run_dir / "review"
    cls_path, cfg = _run_files(run_dir)
    if not (folder / "review.gpkg").exists():
        raise ReviewError("لا توجد مراجعة محفوظة لهذه النتيجة.")
    if not (run_dir / "report" / "summary.json").exists():
        raise ReviewError("هذه النتيجة بلا تقرير (report/summary.json)، لذلك لا يمكن إصدار تقرير معتمد.")
    g = gpd.read_file(folder / "review.gpkg", layer=LAYER)
    n = numbers(g, far_m)
    when = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")

    # ---- the approved polygons
    keep = g[g.status != "removed"]
    parts = [shapely.make_valid(x) for x in keep.geometry]
    merged = unary_union(parts) if parts else None
    approved = folder / "approved.gpkg"
    approved.unlink(missing_ok=True)
    vectors = run_dir / "vectors" / "flood_change.gpkg"
    if merged is not None and not merged.is_empty:
        a = gpd.GeoDataFrame(geometry=list(shapely.get_parts(merged)), crs="EPSG:32638")
        a["value"] = 1
        a["area_m2"] = a.area.round(1)
        a.to_file(approved, layer="approved_inundation", driver="GPKG")

    # ---- the map picture
    cls, gt, wkt = _raster(cls_path)
    lab, _ = _labels(cls)
    removed = g[(g.source == "auto") & (g.status == "removed")].patch_id.to_numpy()
    cls2 = cls.copy()
    cls2[np.isin(lab, removed)] = W.NON_WATER
    drawn = g[(g.source == "manual") & (g.status != "removed")]
    if len(drawn):
        cls2[_rasterize(list(drawn.geometry), gt, wkt, cls.shape)] = W.NEW_INUNDATION
    ggrid = s2.Grid("EPSG:32638", gt[0], gt[3], gt[1], cls.shape[1], cls.shape[0])
    rgb = {}
    tc = run_dir / "rasters" / "truecolor_event.tif"
    if tc.exists():
        rgb["event"] = _raster(tc, bands=3)[0]
    aoi = None
    try:
        aoi = unary_union(list(gpd.read_file(vectors, layer="study_area").geometry))
    except Exception:
        pass
    images = report_ar.make_figures(folder, {"by_date": []}, {"cls_filled": cls2}, rgb, ggrid, aoi, _route(run_dir, cfg),
                                    _missed_geoms(vectors))

    # ---- the report summary
    s = json.loads((run_dir / "report" / "summary.json").read_text(encoding="utf-8"))
    s = approved_summary(s, n, reviewer, when)
    s["images"] = {**s.get("images", {}), **images}
    (folder / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    report_ar.write_html(folder / "تقرير_الغمر_المعتمد.html", s)
    record = {"reviewer": reviewer, "approved_at": when, **n}
    from . import flowlog
    try:                                        # the discharge log (if this run is in it) gets the reviewed area too
        flowlog.approve(run_dir.parent, run_dir, n["approved_m2"] / 1e6, reviewer)
    except OSError:
        pass                                    # the log is open in another program: the approval itself still stands
    (folder / "review.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    try:                                        # the places are ranked again from the approved polygons
        from . import priority
        s["priority"] = priority.for_report(priority.compute(run_dir))
    except Exception:
        s.pop("priority", None)                 # never show the automatic list under an approved figure
    (folder / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    from . import dashboard
    try:                                        # the dashboard then leads with the approved figure
        dashboard.build(run_dir)
    except (OSError, ValueError, KeyError):
        pass
    return {**record, "summary": str(folder / "summary.json"), "approved": str(approved) if approved.exists() else ""}


def run(req: dict) -> dict:
    if req["review"] == "prepare":
        return {"type": "result", "status": "review_ready", **prepare(req["run_dir"])}
    return {"type": "result", "status": "approved",
            **approve(req["run_dir"], req.get("reviewer") or "-", far_m=float(req.get("far_m") or FAR_M))}
