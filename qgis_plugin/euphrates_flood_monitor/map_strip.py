"""The strip map for long stretches: the river laid flat (upstream on the right) in one to three rows, numbered places,
and a close-up of each of the largest ones underneath. Built from the same run files as the ordinary printed map.
"""
import csv
from pathlib import Path

from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsLayoutItemMap,
                       QgsLayoutItemScaleBar, QgsLayoutPoint, QgsLayoutSize, QgsMarkerSymbol, QgsPalLayerSettings, QgsPointXY,
                       QgsPrintLayout, QgsRectangle, QgsSingleSymbolRenderer, QgsTextBackgroundSettings, QgsTextBufferSettings,
                       QgsTextFormat, QgsUnitTypes, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QSizeF, Qt
from qgis.PyQt.QtGui import QColor
from shapely import wkb
from shapely.geometry import Point
from shapely.ops import substring

from . import map_math
from .map_print import (logo_box, GREY, LEVELS, MM, ORANGE, PAGES, SLATE, UTM, MapPrintError, _json, _keep, new_layer_of, north_arrow,
                        priority_data, result_layers, run_route)
from .report_layout import _Builder, _font

SPOT_RED = "#b91c1c"


def section_rows(run_dir):
    try:
        with open(Path(run_dir) / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def stretch_of(run_dir):
    """(start_km, end_km) of what was analysed, along the run's own route."""
    rows = [r for r in section_rows(run_dir) if r.get("segment_id") != "CORRIDOR"]
    if not rows:
        raise MapPrintError("هذه النتيجة بلا جدول قطاعات (tables/section_statistics.csv).")
    return (min(float(r["start_chainage_km"]) for r in rows), max(float(r["end_chainage_km"]) for r in rows))


def _points(title, items, marker, text_size, text_color, buffer=None, circle=None, offset_mm=0.0, on_top=False):
    """A labelled point layer kept in memory. items: [(x, y, text)]."""
    layer = QgsVectorLayer(f"Point?crs={UTM}&field=label:string", title, "memory")
    feats = []
    for x, y, text in items:
        f = QgsFeature(layer.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        f["label"] = text
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    layer.updateExtents()
    layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(marker)))
    fmt = QgsTextFormat()
    fmt.setFont(_font(text_size, True))
    fmt.setSize(text_size)
    fmt.setColor(QColor(text_color))
    if buffer:
        halo = QgsTextBufferSettings()
        halo.setEnabled(True)
        halo.setSize(0.7)
        halo.setColor(QColor(buffer))
        fmt.setBuffer(halo)
    if circle:
        back = QgsTextBackgroundSettings()
        back.setEnabled(True)
        back.setType(QgsTextBackgroundSettings.ShapeCircle)
        back.setSizeType(QgsTextBackgroundSettings.SizeBuffer)
        back.setSize(QSizeF(0.5, 0.5))
        back.setFillColor(QColor(circle))
        back.setStrokeColor(QColor("white"))
        fmt.setBackground(back)
    settings = QgsPalLayerSettings()
    settings.fieldName = "label"
    settings.setFormat(fmt)
    settings.placement = Qgis.LabelPlacement.OverPoint
    settings.yOffset = offset_mm
    settings.offsetUnits = QgsUnitTypes.RenderMillimeters
    settings.displayAll = True
    settings.zIndex = 2.0 if on_top else 1.0          # kilometre text stays readable over a number
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    return layer


def site_layers(sites, numbered, k, near=0.0, tag=""):
    """The ranked places as map symbols: shape and colour give the level. The first ones carry their number, lifted above
    the patch (higher when a neighbour is already there); the rest (high and medium) are small marks on the spot."""
    top = sorted((s for s in sites if s["rank"] <= numbered), key=lambda s: s["rank"])
    tiers = dict(zip((s["rank"] for s in top), map_math.marker_tiers([(s["x"], s["y"]) for s in top], near)))
    out = []
    for level, (colour, _, shape, word) in LEVELS.items():
        rest = [(s["x"], s["y"], "") for s in sites if s["level"] == level and s["rank"] > numbered and level != "low"]
        marker = {"name": shape, "color": colour, "outline_color": "white"}
        for tier in sorted(set(tiers.values())):
            first = [(s["x"], s["y"], str(s["rank"])) for s in top if s["level"] == level and tiers[s["rank"]] == tier]
            if not first:
                continue
            lift = (6.0 + 6.2 * tier) * k
            big = dict(marker, size=str(round((6.4 if level == "medium" else 5.6) * k, 1)), offset=f"0,{-lift}",
                       offset_unit="MM")
            out.append(_points(f"أولوية {word} {tier + 1}{tag}", first, big, 9 * k, "white", offset_mm=-lift))
        if rest:
            out.append(_points(f"أولوية {word} (أخرى){tag}", rest, dict(marker, size=str(round(2.2 * k, 1))), 6 * k, "white"))
    return out


def _map(layout, x, y, w, h, layers, centre, scale, rotation=0.0, background="#eef2f6"):
    item = QgsLayoutItemMap(layout)
    item.attemptMove(QgsLayoutPoint(x, y, MM))
    item.attemptResize(QgsLayoutSize(w, h, MM))
    item.setCrs(QgsCoordinateReferenceSystem(UTM))
    item.setLayers(layers)
    item.setKeepLayerSet(True)
    item.setBackgroundColor(QColor(background))
    half_w, half_h = w / 1000.0 * scale / 2, h / 1000.0 * scale / 2
    item.setExtent(QgsRectangle(centre[0] - half_w, centre[1] - half_h, centre[0] + half_w, centre[1] + half_h))
    item.setMapRotation(rotation)
    item.setFrameEnabled(True)
    layout.addLayoutItem(item)
    return item


def build_strip_layout(project, run_dir, size="A3", basemaps=(), name=None):
    run_dir = Path(run_dir)
    reviewed = bool(_json(run_dir / "review" / "review.json"))
    summary = (_json(run_dir / "review" / "summary.json") if reviewed else {}) or _json(run_dir / "report" / "summary.json")
    if not summary:
        raise MapPrintError("هذه النتيجة بلا تقرير (report/summary.json).")
    layers, legend = result_layers(run_dir)
    _keep(project, [l for l in layers if l not in basemaps], run_dir, tag=name or size)   # the layout only points at them
    route = run_route(run_dir)
    km0, km1 = stretch_of(run_dir)
    new = new_layer_of(layers)
    polygons = [wkb.loads(bytes(f.geometry().asWkb())) for f in new.getFeatures()] if new else []
    ranked = priority_data(run_dir)
    by_priority = bool(ranked)
    places = ranked.get("sites") if by_priority else map_math.spots(polygons)
    pw, ph = PAGES[size]
    k = 1.0 if size == "A3" else 0.72
    shown = places[:6 if size == "A3" else 4]
    for i, p in enumerate(shown, 1):
        p["rank"], p["km"] = i, route.project(Point(p["x"], p["y"])) / 1000.0
    for p in places[len(shown):]:
        p["km"] = route.project(Point(p["x"], p["y"])) / 1000.0

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name or f"خريطة شريطية {size}")
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(pw, ph, MM))
    b = _Builder(layout)
    m = 8.0 * k

    # ------------------------------------------------ title and facts
    b.rect(0, 0, pw, 20 * k, 0, SLATE)
    logo_box(b, m, 3.5 * k, 13.0 * k)
    b.label("الخريطة الشريطية للغمر على نهر الفرات", m, 1 * k, pw - 2 * m, 11 * k, 0, size=18 * k, bold=True,
            color=QColor("white"), valign=Qt.AlignVCenter)
    b.label(summary["subtitle"], m, 11.5 * k, pw - 2 * m, 7.5 * k, 0, size=9.5 * k, color=QColor("#cbd5e1"), valign=Qt.AlignVCenter)
    kpis = summary.get("kpis") or []
    top = 22 * k
    if kpis:
        caption, value = kpis[0]
        box_w = 86 * k
        b.rect(pw - m - box_w, top, box_w, 17 * k, 0, "#fff3ec")
        b.rect(pw - m - 1.5, top, 1.5, 17 * k, 0, ORANGE)
        b.label(value, pw - m - box_w, top, box_w - 4, 10 * k, 0, size=17 * k, bold=True, color=QColor("#9a3412"), valign=Qt.AlignVCenter)
        b.label(caption, pw - m - box_w, top + 10 * k, box_w - 4, 6 * k, 0, size=8.5 * k, color=QColor(GREY), valign=Qt.AlignVCenter)
    meta = dict(summary.get("meta") or [])
    facts = "\n".join(f"{key}: {meta[key]}" for key in ("فترة الغمر", "المقارنة مع", "التصريف (مُدخَل من المستخدم)") if meta.get(key))
    if len(kpis) > 1:
        facts += "\n" + "   |   ".join(f"{c}: {v}" for c, v in kpis[1:])
    facts_w = pw - 3 * m - 86 * k
    b.label(facts, m, top - 1, facts_w, 22 * k, 0, size=7.5 * k, color=QColor("#1d2733"))
    top += 22 * k
    if summary.get("warning"):
        b.rect(m, top, pw - 2 * m, 7 * k, 0, "#fdecea")
        b.label(summary["warning"].replace("\n", " "), m, top, pw - 2 * m, 7 * k, 0, size=7.5 * k, bold=True,
                color=QColor("#7f1d1d"), valign=Qt.AlignVCenter)
        top += 8 * k

    # ------------------------------------------------ the strip, one row per piece of river
    inset_map_h, caption_h, footer_h = 56 * k, (21 if by_priority else 15) * k, 17 * k
    strip_bottom = ph - m - footer_h - caption_h - inset_map_h - 9 * k
    rows = map_math.strip_rows(km1 - km0)
    row_h = (strip_bottom - top) / len(rows)
    width = pw - 2 * m
    pieces = [substring(route, (km0 + a) * 1000, (km0 + c) * 1000) for a, c in rows]
    frames = [map_math.strip_frame(list(p.coords), width, row_h - 2) for p in pieces]
    scale = map_math.nice_scale(max(f[2] for f in frames))
    step = max(map_math.nice_step((km1 - km0) / len(rows)), 1)
    first_item = None
    for i, ((a, c), (rotation, centre, _)) in enumerate(zip(rows, frames)):
        start, end = km0 + a, km0 + c
        posts = []
        km = (int(start // step) + 1) * step if start % step else start
        while km <= end + 1e-6:
            p = route.interpolate(km * 1000)
            posts.append((p.x, p.y, f"كم {km:.0f}"))
            km += step
        here = [p for p in shown if start - 1e-6 <= p["km"] < end + 1e-6]
        km_layer = _points(f"كيلومترات {i + 1}", posts, {"name": "circle", "size": "1.6", "color": "white", "outline_color": "#14289f"},
                           7 * k, "#14289f", buffer="white", offset_mm=4.0 * k, on_top=True)
        if by_priority:
            spots = site_layers([p for p in places if start - 1e-6 <= p["km"] < end + 1e-6], len(shown), k, near=scale * 0.007, tag=f" {i + 1}")
        else:
            spots = [_points(f"مواقع {i + 1}", [(p["x"], p["y"], str(p["rank"])) for p in here],
                             {"name": "circle", "size": "1.8", "color": SPOT_RED, "outline_color": "white"},
                             10 * k, "white", circle=SPOT_RED, offset_mm=-6.0 * k)]
        _keep(project, [km_layer] + spots, run_dir, replace=False, tag=name or size)
        y = top + i * row_h
        item = _map(layout, m, y, width, row_h - 2, spots + [km_layer] + layers + list(basemaps), centre, scale, rotation)
        first_item = first_item or item
        b.rect(pw - m - 62 * k, y + 1.5, 61 * k, 6.5 * k, 0, "#ffffff")
        b.label(f"من كم {start:.0f} إلى كم {end:.0f}", pw - m - 62 * k, y + 1.5, 60 * k, 6.5 * k, 0, size=8.5 * k, bold=True,
                color=QColor(SLATE), valign=Qt.AlignVCenter)
        north_arrow(b, m + 1.5, y + 1.5, 0.85 * k, rotation)

    # ------------------------------------------------ close-ups of the largest places, right to left
    y = strip_bottom + 2 * k
    heading = ("المواقع الأعلى أولوية للكشف (الترتيب بالدرجة ثم المساحة)" if by_priority else
               "أكبر تجمعات الغمر مساحةً (الترتيب حسب المساحة وليس حسب الأهمية)")
    b.label(heading, m, y, pw - 2 * m, 6.5 * k, 0, size=10 * k,
            bold=True, color=QColor(SLATE), valign=Qt.AlignVCenter)
    y += 7 * k
    columns = 6 if size == "A3" else 4
    gap = 3 * k
    cell = (pw - 2 * m - (columns - 1) * gap) / columns
    to_wgs = QgsCoordinateTransform(QgsCoordinateReferenceSystem(UTM), QgsCoordinateReferenceSystem("EPSG:4326"), project)
    if not shown:
        b.label("لا توجد مساحات غمر جديدة في هذه النتيجة.", m, y, pw - 2 * m, 12 * k, 0, size=11 * k)
    for i, p in enumerate(shown):
        x = pw - m - (i + 1) * cell - i * gap
        x0, y0, x1, y1 = p["bounds"]
        half_needed = max(x1 - x0, (y1 - y0) * cell / inset_map_h, 350.0) * 0.8
        close = map_math.nice_scale(2 * half_needed / (cell / 1000.0))
        _map(layout, x, y, cell, inset_map_h, layers + list(basemaps), (p["x"], p["y"]), close)
        badge = LEVELS[p["level"]][0] if by_priority else SPOT_RED
        b.rect(x + cell - 8 * k, y, 8 * k, 8 * k, 0, badge)
        b.label(str(p["rank"]), x + cell - 8 * k, y, 8 * k, 8 * k, 0, size=11 * k, bold=True, color=QColor("white"),
                align=Qt.AlignHCenter, valign=Qt.AlignVCenter, margin=0)
        geo = to_wgs.transform(QgsPointXY(p["x"], p["y"]))
        area = p["area_m2"]
        head = ""
        if by_priority:
            _, symbol, _, word = LEVELS[p["level"]]
            doubt = f" ({p['confidence']})" if p["confidence_reasons"] else ""
            head = f"{symbol} {word}{doubt}\n{p['reasons'][0]}\n"
        text = (head + f"كم {p['km']:.1f}  |  {area / 2500:.1f} دونم ({area:,.0f} م²)\n"
                f"‪{geo.y():.5f}, {geo.x():.5f}‬\n"
                f"مقياس ‪1:{close:,}‬")
        b.label(text, x, y + inset_map_h + 0.5, cell, caption_h - 0.5, 0, size=7.5 * k, align=Qt.AlignHCenter)

    # ------------------------------------------------ legend, scale bar, note
    fy = ph - m - footer_h + 2 * k
    bar_km = map_math.nice_step(scale * (width / 1000.0) / 1000.0 / 2)
    bar = QgsLayoutItemScaleBar(layout)
    bar.setStyle("Single Box")
    bar.setLinkedMap(first_item)
    bar.setUnits(QgsUnitTypes.DistanceKilometers)
    bar.setUnitLabel("km")
    bar.setNumberOfSegmentsLeft(0)
    bar.setNumberOfSegments(2)
    bar.setUnitsPerSegment(bar_km / 2)
    bar.setFont(_font(8 * k))
    bar.setHeight(2.2 * k)
    bar.attemptMove(QgsLayoutPoint(m, fy, MM))
    layout.addLayoutItem(bar)
    x = pw - m
    marks = [(f"أولوية {word}", colour, symbol) for colour, symbol, _, word in LEVELS.values()] if by_priority else \
        [("موقع مرقّم", SPOT_RED, "")]
    for text, colour, symbol in [(t, c, "") for t, c in legend] + marks:
        text_w = (len(text) * 1.75 + 4) * k
        if symbol:
            b.label(symbol, x - 6 * k, fy, 6 * k, 6 * k, 0, size=11 * k, color=QColor(colour), align=Qt.AlignHCenter,
                    valign=Qt.AlignVCenter, margin=0)
        else:
            b.rect(x - 6 * k, fy + 1.2 * k, 6 * k, 3.6 * k, 0, colour, line="#64748b")
        b.label(text, x - 7 * k - text_w, fy, text_w, 6 * k, 0, size=8 * k, valign=Qt.AlignVCenter)
        x -= 11 * k + text_w
    back = "رادار" if _json(run_dir / "config.json").get("sensor") == "s1" else "صورة بصرية"
    b.label(f"تقدير من صور الأقمار، غير متحقق ميدانياً. النهر مدوَّر ليصير أفقياً، وأعلى المجرى على اليمين؛ السهم يبيّن الشمال. "
            f"مقياس الشريط ‪1:{scale:,}‬ على ‪{size}‬. الخلفية: {back} من فترة الغمر.\n"
            f"{summary.get('generated', '')}  |  Euphrates Inundation Monitor {summary.get('engine_version', '')}",
            m, fy + 7.5 * k, pw - 2 * m, 9 * k, 0, size=7 * k, color=QColor(GREY))
    return layout
