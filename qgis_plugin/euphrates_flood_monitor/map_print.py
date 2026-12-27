"""A printable map of a finished result on A3 or A4: a real QGIS print layout (map, grid, scale bar, north arrow, legend,
figures), exported to PDF in the run's report folder and left in the Layout Manager so it can be edited.

Uses only the files of the run (vectors, the event picture, report/summary.json or the approved review), so it needs no
internet unless the user asks for the basemap shown in their project. Runs on the QGIS main thread.
"""
import csv
import json
from pathlib import Path

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFillSymbol, QgsLayoutExporter,
                       QgsLayoutItemMap, QgsLayoutItemMapGrid, QgsLayoutItemPage, QgsLayoutItemScaleBar, QgsLayoutPoint,
                       QgsLayoutSize, QgsLineSymbol, QgsPrintLayout, QgsProject, QgsRasterLayer, QgsRectangle,
                       QgsFeature, QgsGeometry, QgsSingleSymbolRenderer, QgsUnitTypes, QgsVectorLayer)
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QRadioButton, QVBoxLayout

from . import map_math
from .boundaries import boundary_layers
from .report_layout import _Builder, _font, logo_box
from .map_math import nice_scale, nice_step

MM = QgsUnitTypes.LayoutMillimeters
UTM = "EPSG:32638"
PAGES = {"A3": (420.0, 297.0), "A4": (297.0, 210.0)}           # long side, short side (mm)
TAG = "efm/print_map"                                          # marks the layers this module adds to the project
SLATE, BLUE, ORANGE, GREY = "#37474F", "#1f78b4", "#e65014", "#475569"


class MapPrintError(Exception):
    pass


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _vector(path, name, symbol, title):
    layer = QgsVectorLayer(f"{path}|layername={name}", title, "ogr")
    if not layer.isValid():
        return None
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    return layer


def _fill(color, outline=None, width=0.0):
    props = {"color": color, "outline_style": "no"}
    if outline:
        props.update({"outline_style": "solid", "outline_color": outline, "outline_width": str(width)})
    return QgsFillSymbol.createSimple(props)


def run_route(run_dir):
    """The line this run was measured along (its own, so kilometres match the report), as a shapely line in UTM."""
    from shapely import wkb
    from .engine_loader import engine_root
    from shapely.ops import linemerge
    cfg = _json(Path(run_dir) / "config.json")
    path = Path(cfg.get("route_path") or "")
    if not path.is_file():                                     # a result copied from another computer
        path, cfg = engine_root() / "data" / "euphrates_iraq_route.gpkg", {"route_layer": "river_route"}
    layer = QgsVectorLayer(f"{path}|layername={cfg['route_layer']}" if cfg.get("route_layer") else str(path), "route", "ogr")
    if not layer.isValid():
        raise MapPrintError(f"تعذر فتح خط النهر: {path}")
    geom = QgsGeometry(next(layer.getFeatures()).geometry())
    geom.transform(QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem(UTM), QgsProject.instance()))
    line = wkb.loads(bytes(geom.asWkb()))
    return linemerge(line) if line.geom_type == "MultiLineString" else line


def _line_layer(title, lines, style):
    layer = QgsVectorLayer(f"LineString?crs={UTM}", title, "memory")
    feats = []
    for line in lines:
        f = QgsFeature()
        g = QgsGeometry()
        g.fromWkb(line.wkb)
        f.setGeometry(g)
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    layer.updateExtents()
    layer.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple(style)))
    return layer


def _missed_layer(run_dir):
    """The river pieces that no usable picture covered, so that white space is never read as dry land."""
    try:
        with open(Path(run_dir) / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
            ranges = map_math.missed_ranges(list(csv.DictReader(f)))
    except (OSError, KeyError, ValueError):
        return None
    if not ranges:
        return None
    from shapely.ops import substring
    route = run_route(run_dir)
    return _line_layer("ما انشاف", [substring(route, a * 1000, b * 1000) for a, b in ranges],
                       {"line_color": "126,34,206,200", "line_width": "2.2", "capstyle": "flat"})


LEVELS = {"high": ("#b91c1c", "■", "square", "عالية"), "medium": ("#d97706", "◆", "diamond", "متوسطة"),
          "low": ("#64748b", "●", "circle", "منخفضة")}


def priority_data(run_dir):
    """The ranked places saved by the engine: the approved list once the result was reviewed."""
    run_dir = Path(run_dir)
    if _json(run_dir / "review" / "review.json"):
        found = _json(run_dir / "review" / "priority.json")
        if found:
            return found
    return _json(run_dir / "report" / "priority.json")


def new_layer_of(layers):
    return next((l for l in layers if l.customProperty("efm/role") == "new"), None)


def north_arrow(b, x, y, k, rotation=0.0):
    b.rect(x, y, 11 * k, 17 * k, 0, "#ffffff")
    arrow = next((p for p in (Path(d) / "arrows" / "NorthArrow_04.svg" for d in QgsApplication.svgPaths()) if p.exists()), None)
    if arrow:
        item = b.picture(arrow, x + 1 * k, y + 0.5, 9 * k, 11 * k, 0)
        item.setPictureRotation(rotation)
    b.label("N" if arrow else "▲\nN", x, y + (11 if arrow else 3) * k, 11 * k, 6 * k if arrow else 13 * k, 0,
            size=9 * k, bold=True, align=Qt.AlignHCenter)


def result_layers(run_dir, route_path=None, approved_only=None):
    """The map's layers from top to bottom, and the legend that goes with them."""
    run_dir = Path(run_dir)
    vectors = run_dir / "vectors" / "flood_change.gpkg"
    if not vectors.exists():
        raise MapPrintError("لا توجد طبقات لهذه النتيجة (vectors/flood_change.gpkg).")
    approved = run_dir / "review" / "approved.gpkg"
    reviewed = bool(_json(run_dir / "review" / "review.json")) if approved_only is None else approved_only
    layers, legend = [], []
    river = _line_layer("خط النهر", [run_route(run_dir)],
                        {"line_color": "20,40,159,255", "line_width": "0.3", "line_style": "dash"})
    layers.append(river)
    legend.append(("خط النهر", "#14289f"))
    missed = _missed_layer(run_dir)
    if missed:
        layers.append(missed)
        legend.append(("ما انشاف (بلا صورة)", "#7e22ce"))
    area = _vector(vectors, "study_area", _fill("0,0,0,0", "192,0,0,255", 0.6), "منطقة الدراسة")
    if area:
        layers.append(area)
        legend.append(("المنطقة المرسومة", "#c00000"))
    title = "الغمر المعتمد بعد المراجعة" if reviewed else "مياه جديدة (غمر)"
    if reviewed:          # no approved file means the reviewer removed every patch: then nothing is drawn
        new = _vector(approved, "approved_inundation", _fill("230,80,20,235", "230,80,20,255", 0.4), title) if approved.exists() else None
    else:
        new = _vector(vectors, "new_inundation_filled", _fill("230,80,20,235", "230,80,20,255", 0.4), title)
    if new:               # the outline keeps a patch of a few pixels visible at small scale
        new.setCustomProperty("efm/role", "new")
        layers.append(new)
    legend.insert(0, (title, ORANGE))
    for name, colour, rgba, label in (("recession_filled", "#ffd228", "255,210,40,210", "انحسار الماء"),
                                      ("baseline_water", BLUE, "31,120,180,170", "مياه المقارنة (قبل الغمر)")):
        layer = _vector(vectors, name, _fill(rgba), label)
        if layer:
            layers.append(layer)
            legend.insert(1, (label, colour))
    picture = run_dir / "rasters" / "truecolor_event.tif"
    for layer in boundary_layers():                      # under the results, over the picture
        layers.append(layer)
    legend.append((f"الأقضية (تقريبية، OCHA 2019)", "#374151"))
    if picture.exists():
        back = QgsRasterLayer(str(picture), "صورة فترة الغمر")
        if back.isValid():
            layers.append(back)
    return layers, legend


def extent_of(layers):
    """What the whole result covers: the event picture, or the polygons when there is no picture."""
    for layer in layers:
        if isinstance(layer, QgsRasterLayer):
            return QgsRectangle(layer.extent())
    ext = QgsRectangle()
    for layer in layers:
        if layer.name() != "خط النهر" and "محافظات" not in layer.name() and "الأقضية" not in layer.name():
            ext.combineExtentWith(layer.extent())
    return ext


def _keep(project, layers, run_dir, replace=True, tag=""):
    """The layout only points at layers, so they live in the project (out of the layer tree). Old ones are replaced."""
    mark = f"{run_dir}|{tag}"
    if replace:
        old = [l.id() for l in project.mapLayers().values() if l.customProperty(TAG) == mark]
        if old:
            project.removeMapLayers(old)
    for layer in layers:
        layer.setCustomProperty(TAG, mark)
        project.addMapLayer(layer, False)


def build_map_layout(project, run_dir, size="A3", view=None, basemaps=(), name=None):
    """view: a QgsRectangle in UTM metres (the part to print), or None for the whole result."""
    run_dir = Path(run_dir)
    reviewed = bool(_json(run_dir / "review" / "review.json"))
    summary = _json(run_dir / "review" / "summary.json") if reviewed else {}
    summary = summary or _json(run_dir / "report" / "summary.json")
    if not summary:
        raise MapPrintError("هذه النتيجة بلا تقرير (report/summary.json).")
    cfg = _json(run_dir / "config.json")
    layers, legend = result_layers(run_dir)
    layers += list(basemaps)                                   # underneath everything
    ext = QgsRectangle(view) if view is not None else extent_of(layers)
    sites = (priority_data(run_dir).get("sites") or [])
    marks = []
    if sites:
        from .map_strip import site_layers
        marks = site_layers(sites, 15, 1.0 if size == "A3" else 0.8, near=max(ext.width(), ext.height()) / 55)
    layers = marks + layers
    _keep(project, [l for l in layers if l not in basemaps], run_dir, tag=name or size)

    long_side, short_side = PAGES[size]
    landscape = ext.width() >= ext.height() * 0.9
    pw, ph = (long_side, short_side) if landscape else (short_side, long_side)
    k = 1.0 if size == "A3" else 0.76                          # type and boxes shrink on A4
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name or f"خريطة الغمر {size}")
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(pw, ph, MM))
    b = _Builder(layout)
    m, title_h = 8.0 * k, 22.0 * k

    b.rect(0, 0, pw, title_h, 0, SLATE)
    logo_box(b, m, 4.0 * k, 14.0 * k)
    b.label("خريطة المساحات المغمورة على نهر الفرات", m, 1.5 * k, pw - 2 * m, 11 * k, 0, size=19 * k, bold=True,
            color=QColor("white"), valign=Qt.AlignVCenter)
    b.label(summary["subtitle"] + ("، جزء مقرّب" if view is not None else ""), m, 12.5 * k, pw - 2 * m, 8 * k, 0, size=10 * k,
            color=QColor("#cbd5e1"), valign=Qt.AlignVCenter)

    top = title_h + m
    if landscape:                                              # the panel on the right, where Arabic reading starts
        side = 104.0 * k
        mx, my, mw, mh = m + 7, top + 2, pw - side - 3 * m - 9, ph - top - m - 7
        px, py, panel_w, legend_x, legend_w = pw - m - side, top, side, pw - m - side, side
    else:                                                      # the panel under the map: facts right, legend left
        band = 92.0 * k
        mx, my, mw, mh = m + 7, top + 2, pw - 2 * m - 9, ph - top - band - m - 8
        panel_w = (pw - 3 * m) * 0.64
        px, py = pw - m - panel_w, my + mh + 7
        legend_x, legend_w = m, pw - 3 * m - panel_w

    # ------------------------------------------------ the map
    item = QgsLayoutItemMap(layout)
    item.attemptMove(QgsLayoutPoint(mx, my, MM))
    item.attemptResize(QgsLayoutSize(mw, mh, MM))
    item.setCrs(QgsCoordinateReferenceSystem(UTM))
    item.setLayers(layers)
    item.setKeepLayerSet(True)
    item.setBackgroundColor(QColor("#eef2f6"))
    layout.addLayoutItem(item)
    item.zoomToExtent(ext)
    item.setScale(nice_scale(item.scale()))
    item.setFrameEnabled(True)
    shown = item.extent()

    grid = QgsLayoutItemMapGrid("utm", item)
    item.grids().addGrid(grid)
    step = nice_step(max(shown.width(), shown.height()))
    grid.setIntervalX(step)
    grid.setIntervalY(step)
    grid.setStyle(QgsLayoutItemMapGrid.FrameAnnotationsOnly)
    grid.setAnnotationEnabled(True)
    grid.setAnnotationPrecision(0)
    try:
        grid.setAnnotationFont(_font(7 * k))
        grid.setAnnotationDirection(QgsLayoutItemMapGrid.Vertical, QgsLayoutItemMapGrid.Left)
        grid.setAnnotationDisplay(QgsLayoutItemMapGrid.HideAll, QgsLayoutItemMapGrid.Right)
        grid.setAnnotationDisplay(QgsLayoutItemMapGrid.HideAll, QgsLayoutItemMapGrid.Top)
    except (AttributeError, TypeError):
        pass                                                   # an older QGIS keeps its default annotations

    # scale bar and north arrow sit on white boxes inside the map
    bar_m = nice_step(shown.width())
    bar_w = bar_m / shown.width() * mw
    b.rect(mx + 3, my + mh - 16 * k, bar_w + 24, 14 * k, 0, "#ffffff")
    bar = QgsLayoutItemScaleBar(layout)
    bar.setStyle("Single Box")
    bar.setLinkedMap(item)
    km = bar_m >= 1000
    bar.setUnits(QgsUnitTypes.DistanceKilometers if km else QgsUnitTypes.DistanceMeters)
    bar.setUnitLabel("km" if km else "m")
    bar.setNumberOfSegmentsLeft(0)
    bar.setNumberOfSegments(2)
    bar.setUnitsPerSegment(bar_m / 2 / (1000 if km else 1))
    bar.setFont(_font(8 * k))
    bar.setHeight(2.5 * k)
    bar.attemptMove(QgsLayoutPoint(mx + 5, my + mh - 15 * k, MM))
    layout.addLayoutItem(bar)
    north_arrow(b, mx + mw - 14 * k, my + 3, k)

    # ------------------------------------------------ figures and facts
    y = py
    kpis = summary.get("kpis") or []
    if kpis:
        caption, value = kpis[0]
        b.rect(px, y, panel_w, 21 * k, 0, "#fff3ec")
        b.rect(px + panel_w - 1.5, y, 1.5, 21 * k, 0, ORANGE)
        b.label(value, px, y + 1 * k, panel_w - 4, 11 * k, 0, size=20 * k, bold=True, color=QColor("#9a3412"), valign=Qt.AlignVCenter)
        b.label(caption, px, y + 13 * k, panel_w - 4, 7 * k, 0, size=9 * k, color=QColor(GREY), valign=Qt.AlignVCenter)
        y += 23 * k
        rest = "   |   ".join(f"{c}: {v}" for c, v in kpis[1:])
        b.label(rest, px, y, panel_w, 11 * k, 0, size=8.5 * k, color=QColor(GREY))
        y += 12 * k
    if summary.get("warning"):
        b.rect(px, y, panel_w, 17 * k, 0, "#fdecea")
        b.label(summary["warning"], px + 1, y, panel_w - 2, 17 * k, 0, size=8 * k, bold=True, color=QColor("#7f1d1d"),
                valign=Qt.AlignVCenter)
        y += 19 * k
    facts = "\n".join(f"{key}: {value}" for key, value in summary.get("meta") or [])
    note = (f"تقدير من صور الأقمار، غير متحقق ميدانياً. الإحداثيات ‪UTM 38N‬ بالمتر. المقياس ‪1:{item.scale():,.0f}‬ على ‪{size}‬.\n"
            f"{summary.get('generated', '')}  |  Euphrates Inundation Monitor {summary.get('engine_version', '')}")
    bottom = ph - m
    b.label(facts, px, y, panel_w, max(bottom - y - (24 * k if not landscape else 24 * k + 8 * k * (len(legend) + bool(sites))), 20), 0, size=8.5 * k)

    # ------------------------------------------------ legend
    back = "رادار" if cfg.get("sensor") == "s1" else "صورة بصرية"
    entries = legend + [(f"الخلفية: {back} من فترة الغمر", "#9ca3af")]
    ly = (bottom - 18 * k - 7.5 * k * (len(entries) + 1 + bool(sites))) if landscape else py
    b.label("المفتاح", legend_x, ly, legend_w, 7 * k, 0, size=11 * k, bold=True, color=QColor(SLATE))
    ly += 8 * k
    for text, colour in entries:
        b.rect(legend_x + legend_w - 8 * k, ly + 1.4 * k, 7 * k, 4 * k, 0, colour, line="#64748b")
        b.label(text, legend_x, ly, legend_w - 10 * k, 7 * k, 0, size=8.5 * k, valign=Qt.AlignVCenter)
        ly += 7.5 * k
    if sites:                                                  # one row: the three levels, right to left
        x = legend_x + legend_w
        for colour, symbol, _, word in LEVELS.values():
            b.label(symbol, x - 6 * k, ly, 6 * k, 7 * k, 0, size=11 * k, color=QColor(colour), align=Qt.AlignHCenter,
                    valign=Qt.AlignVCenter, margin=0)
            b.label(word, x - 26 * k, ly, 19 * k, 7 * k, 0, size=8.5 * k, valign=Qt.AlignVCenter)
            x -= 29 * k
    b.label(note, px, bottom - 16 * k, panel_w, 16 * k, 0, size=7 * k, color=QColor(GREY), valign=Qt.AlignBottom)
    return layout


def export_map(project, run_dir, size="A3", view=None, basemaps=(), strip=False):
    """Build the layout, keep it in the Layout Manager and write the PDF. Returns the PDF path."""
    run_dir = Path(run_dir)
    part = "_شريطية" if strip else ("_مقرّب" if view is not None else "")
    name = f"خريطة الغمر {size}{part} {run_dir.name}"
    manager = project.layoutManager()
    old = manager.layoutByName(name)
    if old is not None:
        manager.removeLayout(old)
    if strip:
        from .map_strip import build_strip_layout
        for layer_id in [l.id() for l in project.mapLayers().values() if l.customProperty(TAG) == f"{run_dir}|{name}"]:
            project.removeMapLayer(layer_id)
        layout = build_strip_layout(project, run_dir, size, basemaps, name)
    else:
        layout = build_map_layout(project, run_dir, size, view, basemaps, name)
    manager.addLayout(layout)
    pdf = run_dir / "report" / f"خريطة_{size}{part}.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    settings = QgsLayoutExporter.PdfExportSettings()
    settings.dpi = 220
    if QgsLayoutExporter(layout).exportToPdf(str(pdf), settings) != QgsLayoutExporter.Success:
        raise MapPrintError("تعذر كتابة ملف PDF. أغلقه إن كان مفتوحاً ثم أعد المحاولة.")
    return pdf


STRIP_FROM_KM = 50.0


class PrintMapDialog(QDialog):
    def __init__(self, parent=None, has_basemap=False, length_km=0.0):
        super().__init__(parent)
        self.setWindowTitle("طباعة خريطة · Print map")
        self.setLayoutDirection(Qt.RightToLeft)
        v = QVBoxLayout(self)
        self.a3, self.a4 = QRadioButton("A3"), QRadioButton("A4")
        self.whole = QRadioButton("المقطع كله · Whole result")
        self.view = QRadioButton("الجزء المعروض على الشاشة الآن · Current map view")
        self.strip = QRadioButton("خريطة شريطية: المقطع كله ومعه تقريب لأكبر المواقع · Strip map")
        self.sizes, self.areas = QButtonGroup(self), QButtonGroup(self)
        for title, group, pair in (("حجم الورقة:", self.sizes, (self.a3, self.a4)), ("نوع الخريطة:", self.areas, (self.whole, self.strip, self.view))):
            v.addWidget(QLabel(title))
            for radio in pair:
                group.addButton(radio)
                v.addWidget(radio)
        self.a3.setChecked(True)
        (self.strip if length_km > STRIP_FROM_KM else self.whole).setChecked(True)
        self.basemap = QCheckBox("ضع خلفية الخريطة المعروضة (مثل صور Esri)، تحتاج إنترنت")
        self.basemap.setEnabled(has_basemap)
        v.addWidget(self.basemap)
        hint = QLabel(f"للمقاطع الأطول من {STRIP_FROM_KM:.0f} كم تنفع الخريطة الشريطية. ولمكان واحد قرّب عليه ثم اختر «الجزء المعروض».")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#475569;")
        v.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("اطبع PDF")
        buttons.button(QDialogButtonBox.Cancel).setText("إلغاء")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)


def print_from_qgis(iface, run_dir):
    """Ask size and kind, write the PDF and open it."""
    from .map_strip import stretch_of
    canvas = iface.mapCanvas()
    basemaps = [l for l in canvas.layers() if l.providerType() == "wms"]
    try:
        km0, km1 = stretch_of(run_dir)
    except (MapPrintError, KeyError, ValueError):
        km0, km1 = 0.0, 0.0
    dialog = PrintMapDialog(iface.mainWindow(), bool(basemaps), km1 - km0)
    if dialog.exec_() != QDialog.Accepted:
        return None
    view = None
    if dialog.view.isChecked():
        to_utm = QgsCoordinateTransform(canvas.mapSettings().destinationCrs(), QgsCoordinateReferenceSystem(UTM), QgsProject.instance())
        view = to_utm.transformBoundingBox(canvas.extent())
    try:
        pdf = export_map(QgsProject.instance(), run_dir, "A3" if dialog.a3.isChecked() else "A4", view,
                         basemaps if dialog.basemap.isChecked() else (), strip=dialog.strip.isChecked())
    except (MapPrintError, OSError) as e:
        QMessageBox.warning(iface.mainWindow(), "Euphrates Inundation Monitor", str(e))
        return None
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(pdf)))
    return pdf
