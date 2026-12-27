"""The interactive map that sits inside the dashboard.

Everything goes into the one HTML file (the Leaflet library, the polygons, the places and the satellite picture of the
run), so it opens from a folder or a USB stick without internet. Esri imagery is only asked for when the reader
switches it on. Returns "" when a result has nothing to draw; the dashboard then keeps the still picture.
"""
from __future__ import annotations

import base64
import csv
import json
import math
import uuid
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
import geopandas as gpd
import shapely
from shapely.geometry import mapping
from shapely.ops import linemerge, substring, unary_union

from .lang import T, english

gdal.UseExceptions()
WEB = Path(__file__).resolve().parent / "web"
UTM, LL, MERC = "EPSG:32638", "EPSG:4326", "EPSG:3857"
BLOCK = 1024                       # the picture is cut in blocks of this many pixels
MAX_IMAGE_BYTES = 12_000_000       # a longer stretch is stored coarser, so the page still opens quickly


def _layers(path: Path) -> list:
    ds = ogr.Open(str(path))
    return [] if ds is None else [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]


def _polygons(path: Path, layer: str, simplify: float = 0.0) -> dict:
    """GeoJSON in latitude/longitude; each patch keeps the area measured in metres."""
    out = {"type": "FeatureCollection", "features": []}
    if not path.exists() or layer not in _layers(path):
        return out
    g = gpd.read_file(path, layer=layer)
    if not len(g):
        return out
    parts = [p for p in shapely.get_parts(np.asarray(g.to_crs(UTM).geometry.values)) if not p.is_empty]
    areas = [float(p.area) for p in parts]
    if simplify:
        parts = [p.simplify(simplify) for p in parts]
    for p, a in zip(gpd.GeoSeries(parts, crs=UTM).to_crs(LL), areas):
        if p.is_empty:
            continue
        geo = mapping(p)
        geo["coordinates"] = _round(geo["coordinates"])
        out["features"].append({"type": "Feature", "properties": {"m2": round(a)}, "geometry": geo})
    return out


def _round(c):
    return [round(c[0], 6), round(c[1], 6)] if isinstance(c[0], float) else [_round(x) for x in c]


def _lines(geoms) -> list:
    """Shapely lines in UTM to lists of [lat, lon] for Leaflet."""
    out = []
    if not geoms:
        return out
    for g in gpd.GeoSeries(geoms, crs=UTM).to_crs(LL):
        for part in getattr(g, "geoms", [g]):
            out.append([[round(y, 5), round(x, 5)] for x, y, *_ in part.coords])
    return out


def _river(run_dir: Path, cfg: dict):
    """(the analysed river as a list of [lat, lon], the pieces no picture covered)."""
    from . import priority
    try:
        route = priority._route_line(run_dir, cfg)
        with open(run_dir / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r.get("segment_id") != "CORRIDOR"]
        km = lambda r, k: float(r[k]) * 1000
        a, b = min(km(r, "start_chainage_km") for r in rows), max(km(r, "end_chainage_km") for r in rows)
    except (OSError, ValueError, KeyError):
        return [], []
    line = _lines([substring(route, a, b).simplify(20)])
    missed = [substring(route, km(r, "start_chainage_km"), km(r, "end_chainage_km")).simplify(20)
              for r in rows if r.get("status") != "ok"]
    return (line[0] if line else []), _lines(missed)


def picture_tiles(path: Path, res: float = None) -> list:
    """The run's satellite picture as transparent WEBP blocks in web-map coordinates: [{"url", "bounds"}]."""
    if not path.exists():
        return []
    src = gdal.Open(str(path))
    used = np.zeros((src.RasterYSize, src.RasterXSize), bool)
    for i in range(src.RasterCount):
        used |= src.GetRasterBand(i + 1).ReadAsArray() > 0
    if not used.any():
        return []
    pixel = src.GetGeoTransform()[1]
    if res is None:                                     # about 0.6 bytes a pixel once compressed and encoded
        need = used.sum() * 0.6
        res = pixel * max(1.0, math.sqrt(need / MAX_IMAGE_BYTES))
    alpha = gdal.GetDriverByName("MEM").Create("", src.RasterXSize, src.RasterYSize, 4, gdal.GDT_Byte)
    alpha.SetGeoTransform(src.GetGeoTransform())
    alpha.SetProjection(src.GetProjection())
    for i in range(3):
        alpha.GetRasterBand(i + 1).WriteArray(src.GetRasterBand(min(i + 1, src.RasterCount)).ReadAsArray())
    alpha.GetRasterBand(4).WriteArray(used.astype(np.uint8) * 255)
    alpha.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
    mid = gpd.GeoSeries([shapely.Point(src.GetGeoTransform()[0] + src.RasterXSize * pixel / 2,
                                       src.GetGeoTransform()[3] - src.RasterYSize * pixel / 2)], crs=UTM).to_crs(LL).iloc[0]
    step = res / math.cos(math.radians(mid.y))           # web-map metres for this many metres on the ground
    warped = gdal.Warp("", alpha, format="MEM", dstSRS=MERC, xRes=step, yRes=step,
                       resampleAlg="near" if res == pixel else "average", srcAlpha=True, dstAlpha=False)
    gt = warped.GetGeoTransform()
    out = []
    for r in range(0, warped.RasterYSize, BLOCK):
        for c in range(0, warped.RasterXSize, BLOCK):
            w, h = min(BLOCK, warped.RasterXSize - c), min(BLOCK, warped.RasterYSize - r)
            a = warped.GetRasterBand(4).ReadAsArray(c, r, w, h)
            if not a.any():
                continue
            ys, xs = np.nonzero(a)                       # keep only the part of the block that has a picture
            c0, r0, w, h = c + int(xs.min()), r + int(ys.min()), int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1
            name = f"/vsimem/efm_{uuid.uuid4().hex}.webp"
            cut = gdal.Translate("", warped, format="MEM", srcWin=[c0, r0, w, h])
            gdal.GetDriverByName("WEBP").CreateCopy(name, cut, options=["QUALITY=72"])
            size = gdal.VSIStatL(name).size
            f = gdal.VSIFOpenL(name, "rb")
            data = gdal.VSIFReadL(1, size, f)
            gdal.VSIFCloseL(f)
            gdal.Unlink(name)
            corners = gpd.GeoSeries([shapely.Point(gt[0] + c0 * gt[1], gt[3] + (r0 + h) * gt[5]),
                                     shapely.Point(gt[0] + (c0 + w) * gt[1], gt[3] + r0 * gt[5])], crs=MERC).to_crs(LL)
            sw, ne = corners.iloc[0], corners.iloc[1]
            out.append({"url": "data:image/webp;base64," + base64.b64encode(bytes(data)).decode("ascii"),
                        "bounds": [[round(sw.y, 7), round(sw.x, 7)], [round(ne.y, 7), round(ne.x, 7)]]})
    return out


def collect(run_dir: Path, cfg: dict, data: dict, reviewed: bool) -> dict:
    vectors = run_dir / "vectors" / "flood_change.gpkg"
    if reviewed:
        flood = _polygons(run_dir / "review" / "approved.gpkg", "approved_inundation")
    else:
        flood = _polygons(vectors, "new_inundation_filled")
    river, missed = _river(run_dir, cfg)
    keep = ("rank", "level", "lat", "lon", "km", "area_dunam", "farm_dunam", "reasons", "confidence", "confidence_reasons")
    sites = [{k: s.get(k) for k in keep} for s in (data.get("sites") or [])]
    water = _polygons(vectors, "baseline_water", simplify=5.0)
    bounds = [[c[1], c[0]] for f in flood["features"] for c in _outer(f["geometry"])]
    return {"flood": flood, "water": water, "river": river, "missed": missed, "sites": sites,
            "tiles": picture_tiles(run_dir / "rasters" / "truecolor_event.tif"), "bounds": bounds or river}


def _outer(g):
    parts = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return [c for p in parts for c in p[0]]


def section(run_dir, cfg: dict, data: dict, reviewed: bool) -> str:
    run_dir = Path(run_dir)
    if not (run_dir / "vectors" / "flood_change.gpkg").exists():
        return ""
    try:
        leaflet_js = (WEB / "leaflet.js").read_text(encoding="utf-8")
        leaflet_css = (WEB / "leaflet.css").read_text(encoding="utf-8")
        script = (WEB / "map.js").read_text(encoding="utf-8")
    except OSError:
        return ""
    packed = collect(run_dir, cfg, data, reviewed)
    if not packed["river"] and not packed["flood"]["features"]:
        return ""
    empty = T("<p>اضغط «حدد مستطيلاً» ثم اسحب على الخريطة، فتظهر هنا مساحة الغمر داخله.</p>"
              "<p class='muted'>وانقر على أي موقع مرقّم أو بقعة برتقالية لتفاصيلها.</p>",
              "<p>Press Select a rectangle, then drag on the map: the inundated area inside it appears here.</p>"
              "<p class='muted'>Click a numbered place or an orange patch for its details.</p>")
    packed["lang"] = "en" if english() else "ar"
    payload = json.dumps(packed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    css = CSS
    if english():
        css = css.replace("direction:rtl;text-align:right", "direction:ltr;text-align:left").replace('content:"الطبقات والخلفية"', 'content:"Layers and background"')
    return (f'<style>{leaflet_css}{css}</style>'
            f'<section class="c1 live"><h2>{T("الخريطة التفاعلية", "Interactive map")}</h2><div class="tools">'
            f'<button id="efm-rect" type="button">▭ {T("حدد مستطيلاً", "Select a rectangle")}</button><button id="efm-clear" type="button">{T("امسح التحديد", "Clear")}</button>'
            f'<button id="efm-all" type="button">{T("كل المقطع", "Whole stretch")}</button></div>'
            f'<div class="mapbox"><aside id="efm-result" data-empty="{empty.replace(chr(34), "&quot;")}">{empty}</aside>'
            f'<div id="efm-map" dir="ltr"></div></div></section>'
            f'<script>{leaflet_js}</script><script type="application/json" id="efm-data">{payload}</script>'
            f'<script>{script}</script>')


CSS = """
.tools{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px}.tools button.on{background:#37474F;color:#fff}
.mapbox{display:grid;grid-template-columns:300px 1fr;gap:12px}
#efm-map{height:640px;border:1px solid #cbd5e1;border-radius:8px;background:#e8edf3}
#efm-result{font-size:13px;max-height:640px;overflow:auto}#efm-result th{font-weight:600;background:none}
#efm-result td{white-space:nowrap}
.leaflet-container{font:13px/1.6 Cairo,"Segoe UI",Tahoma,sans-serif}.leaflet-control-layers{direction:rtl;text-align:right}
.leaflet-control-layers-toggle{background-image:none!important;width:auto!important;height:auto!important;padding:4px 10px;color:#1e293b}
.leaflet-control-layers-toggle::after{content:"الطبقات والخلفية"}.leaflet-control-layers-expanded .leaflet-control-layers-toggle{display:none}
.efm-mark{display:flex;align-items:center;justify-content:center;background:none;border:0}
.efm-mark i{position:absolute;inset:1px;border:2px solid #fff;box-shadow:0 0 3px rgba(0,0,0,.6)}
.efm-mark span{position:relative;color:#fff;font:700 11px/1 "Segoe UI",sans-serif}
.efm-mark.high i{background:#b91c1c}.efm-mark.medium i{background:#d97706;transform:rotate(45deg);inset:3px}
.efm-mark.low i{background:#64748b;border-radius:50%}.efm-mark.small i{border-width:1px}
@media(max-width:800px){.mapbox{grid-template-columns:1fr}#efm-map{height:460px;order:-1}}
@media print{.live{display:none}}
"""
