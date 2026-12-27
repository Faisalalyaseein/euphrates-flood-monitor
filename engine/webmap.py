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

from . import admin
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
    districts = _districts(river)
    return {"flood": flood, "water": water, "river": river, "missed": missed, "sites": sites, "districts": districts,
            "tiles": picture_tiles(run_dir / "rasters" / "truecolor_event.tif"), "bounds": bounds or river}


def _districts(river: list) -> dict:
    """District outlines around the analysed river, with the name in the language of the page."""
    out = {"type": "FeatureCollection", "features": []}
    if not river:
        return out
    ends = gpd.GeoSeries([shapely.Point(min(p[1] for p in river), min(p[0] for p in river)),
                          shapely.Point(max(p[1] for p in river), max(p[0] for p in river))], crs=LL).to_crs(UTM)
    a, b = ends.iloc[0], ends.iloc[1]
    found = admin.outlines("districts", (a.x - 8000, a.y - 8000, b.x + 8000, b.y + 8000), 120.0)
    if found is None:
        return out
    for _, row in found.to_crs(LL).iterrows():
        geo = mapping(row.geometry)
        geo["coordinates"] = _round(geo["coordinates"])
        out["features"].append({"type": "Feature", "geometry": geo, "properties": {"name": row.name_en if english() else row.name_ar}})
    return out


def _outer(g):
    parts = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return [c for p in parts for c in p[0]]


ICON = {
    "pan": '<path d="M8 13V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-6a1.5 1.5 0 0 1 3 0v8-4a1.5 1.5 0 0 1 3 0v6c0 4-3 7-7 7h-1c-3 0-4-1-6-4l-2-4c-.8-1.5 1.2-2.6 2.2-1.3L8 15"/>',
    "rect": '<path d="M4 4h3M10 4h4M17 4h3v3M20 10v4M20 17v3h-3M14 20h-4M7 20H4v-3M4 14v-4M4 7V4"/>',
    "clear": '<path d="M7 20h13M16 4l5 5-10 10H7l-4-4zM9 9l6 6"/>',
    "all": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "zin": '<path d="M12 5v14M5 12h14"/>',
    "zout": '<path d="M5 12h14"/>',
    "print": '<path d="M7 9V3h10v6M7 17H4v-7h16v7h-3M7 14h10v7H7z"/>',
    "kmz": '<path d="M12 3v12M7 10l5 5 5-5M4 20h16"/>',
    "hide": '<path d="M4 4h16v16H4zM14 4v16"/>',
}


def _button(key: str, label: str, on: bool = False) -> str:
    return (f'<button type="button" id="efm-{key}" class="{"on" if on else ""}" title="{label}">'
            f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICON[key]}</svg><span>{label}</span></button>')


def section(run_dir, cfg: dict, data: dict, reviewed: bool) -> str:
    """The content of the explore tab: side panel, toolbar and map, with the data and the scripts they need."""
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
    empty = T("<p>اضغط «مستطيل» فوق الخارطة ثم اسحب، فتظهر هنا مساحة الغمر داخله.</p>",
              "<p>Press Rectangle above the map, then drag: the inundated area inside it appears here.</p>")
    packed["lang"] = "en" if english() else "ar"
    payload = json.dumps(packed, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    levels = "".join(f'<button type="button" class="on" data-l="{key}" style="--c:{colour}">{mark} {name}</button>' for key, colour, mark, name in (
        ("high", "#b91c1c", "■", T("عالية", "High")), ("medium", "#d97706", "◆", T("متوسطة", "Medium")), ("low", "#64748b", "●", T("منخفضة", "Low"))))
    sorts = "".join(f'<option value="{v}">{t}</option>' for v, t in (("rank", T("الأهمية", "Importance")), ("area", T("المساحة", "Area")), ("km", T("الكيلومتر", "km"))))
    side = (f'<aside id="efm-side"><div class="stabs"><button type="button" class="on" data-s="places">{T("المواقع", "Places")} (<bdi id="efm-n"></bdi>)</button>'
            f'<button type="button" data-s="sel">{T("التحديد", "Selection")}</button><button type="button" data-s="layers">{T("الطبقات", "Layers")}</button></div>'
            f'<div class="sb" id="s-places"><input id="efm-q" type="search" placeholder="{T("ابحث برقم الموقع أو السبب", "Search by place number or reason")}">'
            f'<div class="levels" id="efm-levels">{levels}</div><label class="sort">{T("رتّب حسب", "Sort by")} <select id="efm-sort">{sorts}</select></label>'
            f'<div id="efm-range" class="range" hidden><span id="efm-range-text"></span> <button type="button" id="efm-range-clear">{T("كل النهر", "Whole river")}</button></div>'
            f'<ul id="efm-list"></ul></div>'
            f'<div class="sb" id="s-sel" hidden><div id="efm-result" data-empty="{empty.replace(chr(34), "&quot;")}">{empty}</div></div>'
            f'<div class="sb" id="s-layers" hidden><div id="efm-layers"></div></div></aside>')
    menu = "".join(f'<button type="button" data-m="{m}">{t}</button>' for m, t in (
        ("all", T("كل المواقع ومساحات الغمر", "All places and inundated areas")),
        ("filtered", T("المواقع المعروضة بالقائمة (مع كل المساحات)", "The places in the list (with all areas)")),
        ("selection", T("داخل المستطيل فقط", "Inside the rectangle only"))))
    bar = ('<div class="mapbar" id="efm-bar">' + _button("pan", T("تصفح", "Pan"), True) + _button("rect", T("مستطيل", "Rectangle")) + _button("clear", T("امسح", "Clear"))
           + _button("all", T("كل المقطع", "Whole stretch")) + _button("zin", T("قرّب", "Zoom in")) + _button("zout", T("بعّد", "Zoom out"))
           + '<span class="sp"></span>' + _button("print", T("اطبع الخارطة", "Print map"))
           + f'<span class="drop">{_button("kmz", T("صدّر KMZ", "Export KMZ"))}<span id="efm-kmz-menu" class="menu" hidden>{menu}</span></span>'
           + _button("hide", T("أخفِ القائمة", "Hide list")) + '</div>')
    return (f'<style>{leaflet_css}{CSS}</style><div class="ex" id="efm-ex">{side}<div class="center">{bar}<div id="efm-map" dir="ltr"></div><!--legend--></div></div>'
            f'<script>{leaflet_js}</script><script type="application/json" id="efm-data">{payload}</script><script>{script}</script>')


CSS = """
.ex{display:grid;grid-template-columns:360px 1fr;height:100%;min-height:0}
.ex.noside{grid-template-columns:1fr}.ex.noside #efm-side{display:none}
#efm-side{display:flex;flex-direction:column;min-height:0;background:#fff;border-inline-end:1px solid #cbd5e1}
.stabs{display:flex;border-bottom:1px solid #cbd5e1}.stabs button{flex:1;border:0;border-bottom:3px solid transparent;border-radius:0;padding:7px 4px;background:#fff;font-weight:600}
.stabs button.on{border-bottom-color:#00796B;color:#00796B}
.sb{overflow:auto;padding:10px;min-height:0;flex:1;font-size:13px}.sb[hidden]{display:none}
#efm-q{width:100%;font:inherit;border:1px solid #94a3b8;border-radius:8px;padding:5px 10px}
.levels{display:flex;gap:6px;margin:8px 0}.levels button{flex:1;padding:2px 4px;border-color:#cbd5e1;color:#94a3b8}
.levels button.on{color:var(--c);border-color:var(--c);font-weight:700}
.sort{display:block;margin-bottom:8px;color:#64748b}.sort select{font:inherit;border:1px solid #94a3b8;border-radius:6px}
.range{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:5px 8px;margin-bottom:8px}
#efm-list{list-style:none;margin:0;padding:0}
#efm-list li{display:flex;gap:9px;border:1px solid #e2e8f0;border-inline-start:5px solid var(--c,#cbd5e1);border-radius:8px;padding:6px 9px;margin-bottom:6px;cursor:pointer}
#efm-list li:hover,#efm-list li:focus{background:#f8fafc;outline:none;box-shadow:0 0 0 2px #cbd5e1}#efm-list li.sel{background:#e0f2f1;box-shadow:0 0 0 2px #00796B}
#efm-list li.none{cursor:default;color:#64748b}
#efm-list .num{min-width:26px;height:26px;border-radius:6px;background:var(--c);color:#fff;text-align:center;line-height:26px;font-size:12px}
#efm-list .top{display:flex;gap:10px;flex-wrap:wrap;font-weight:700}#efm-list .top span:first-child{color:var(--c)}
#efm-list .why{line-height:1.55}
#efm-layers label{display:block;padding:3px 0;cursor:pointer}#efm-layers i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-inline-end:5px}
#efm-result th{font-weight:600;background:none;color:inherit}#efm-result td{white-space:nowrap}
.center{display:flex;flex-direction:column;min-width:0;min-height:0}
.mapbar{display:flex;gap:4px;flex-wrap:wrap;padding:6px 8px;background:#f8fafc;border-bottom:1px solid #cbd5e1}.mapbar .sp{flex:1}
.mapbar button{display:flex;flex-direction:column;align-items:center;gap:1px;padding:4px 9px;min-width:58px;font-size:11.5px;line-height:1.4}
.mapbar button.on{background:#37474F;color:#fff;border-color:#37474F}
.mapbar svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.drop{position:relative;display:flex}.menu{position:absolute;top:100%;inset-inline-end:0;z-index:1200;display:flex;flex-direction:column;gap:4px;background:#fff;border:1px solid #94a3b8;border-radius:8px;padding:6px;box-shadow:0 6px 18px rgba(0,0,0,.18);width:max-content;max-width:300px}
.menu[hidden]{display:none}.menu button{display:block;min-width:0;font-size:13px;text-align:start}.menu button:disabled{opacity:.45;cursor:default}
#efm-map{flex:1;min-height:420px;background:#e8edf3}
.leaflet-container{font:13px/1.6 Cairo,"Segoe UI",Tahoma,sans-serif}
.efm-district{background:rgba(17,24,39,.6);border:0;box-shadow:none;color:#fff;font-weight:700;padding:0 7px}.efm-district:before{display:none}
.efm-mark{display:flex;align-items:center;justify-content:center;background:none;border:0}
.efm-mark i{position:absolute;inset:1px;border:2px solid #fff;box-shadow:0 0 3px rgba(0,0,0,.6)}
.efm-mark span{position:relative;color:#fff;font:700 11px/1 "Segoe UI",sans-serif}
.efm-mark.high i{background:#b91c1c}.efm-mark.medium i{background:#d97706;transform:rotate(45deg);inset:3px}
.efm-mark.low i{background:#64748b;border-radius:50%}.efm-mark.small i{border-width:1px}
@media(max-width:800px){.ex{grid-template-columns:1fr;height:auto}#efm-map{height:460px;flex:none}#efm-side{order:2;max-height:520px}.mapbar button span{display:none}.mapbar button{min-width:0}}
body.print-map .ex{display:block;height:auto}body.print-map #efm-side,body.print-map .mapbar{display:none}
body.print-map #efm-map{width:280mm;height:148mm;min-height:0;flex:none}
"""
