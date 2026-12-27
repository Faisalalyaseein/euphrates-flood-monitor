"""Two-page Arabic A4 report as a QGIS print layout.

Built from report/summary.json (written by the engine). The layout is added to the project's Layout Manager, so it can be
opened, edited (swap a map picture, change a word) and exported again; it is also exported to PDF and saved as a .qpt
template file. Runs on the QGIS main thread only.
"""
import json
from pathlib import Path

from qgis.core import (QgsFillSymbol, QgsLayoutExporter, QgsLayoutItem, QgsLayoutItemLabel, QgsLayoutItemPage, QgsLayoutItemPicture,
                       QgsLayoutItemShape, QgsLayoutPoint, QgsLayoutSize, QgsPrintLayout, QgsProject, QgsReadWriteContext,
                       QgsUnitTypes)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase

MM = QgsUnitTypes.LayoutMillimeters
from .engine_loader import engine_root

X0, W = 12.0, 186.0                     # content left edge and width on the A4 page (mm)
NAVY, ORANGE, GREY = QColor("#37474F"), QColor("#b03a0a"), QColor("#555555")


SLATE = "#37474F"
LOGOS = (("logo-gizdz.png", 3.14), ("logo-anbar.png", 1.0), ("logo-dwr.png", 1.0))    # file and width / height


def logo_box(b, x, y, h, page=0):
    """The partners' logos on a white box, as on the other Anbar tools. Nothing is drawn when the files are not there."""
    folder = engine_root() / "engine" / "web" / "brand"
    found = [(folder / name, ratio) for name, ratio in LOGOS if (folder / name).is_file()]
    if not found:
        return 0.0
    pad, gap, inner = h * 0.12, h * 0.16, h * 0.76
    width = sum(inner * r for _, r in found) + gap * (len(found) - 1) + pad * 2
    b.rect(x, y, width, h, page, "#ffffff")
    left = x + pad
    for path, ratio in found:
        b.picture(path, left, y + pad, inner * ratio, inner, page)
        left += inner * ratio + gap
    return width


def _font(size, bold=False):
    fams = set(QFontDatabase().families())
    fam = next((f for f in ("Cairo", "Segoe UI", "Tahoma", "Arial") if f in fams), "Arial")
    f = QFont(fam, int(size))
    f.setBold(bold)
    return f


class _Builder:
    def __init__(self, layout):
        self.l = layout

    def _place(self, item, x, y, w, h, page):
        item.attemptMove(QgsLayoutPoint(x, y, MM), True, False, page)
        item.attemptResize(QgsLayoutSize(w, h, MM))
        self.l.addLayoutItem(item)
        return item

    def label(self, text, x, y, w, h, page, size=9, bold=False, color=QColor("#1d2733"), align=Qt.AlignRight,
              bg=None, frame=False, valign=Qt.AlignTop, margin=0.8):
        it = QgsLayoutItemLabel(self.l)
        it.setText(text)
        it.setFont(_font(size, bold))
        it.setFontColor(color)
        it.setHAlign(align)
        it.setVAlign(valign)
        it.setMargin(margin)
        if bg is not None:
            it.setBackgroundColor(QColor(bg))
            it.setBackgroundEnabled(True)
        it.setFrameEnabled(frame)
        if frame:
            it.setFrameStrokeColor(QColor("#c5d0da"))
            it.setFrameStrokeWidth(self._w(0.2))
        return self._place(it, x, y, w, h, page)

    @staticmethod
    def _w(v):
        from qgis.core import QgsLayoutMeasurement
        return QgsLayoutMeasurement(v, MM)

    def rect(self, x, y, w, h, page, fill, line=None):
        it = QgsLayoutItemShape(self.l)
        it.setShapeType(QgsLayoutItemShape.Rectangle)
        props = {"color": fill, "outline_style": "no" if line is None else "solid", "outline_color": line or fill, "outline_width": "0.2"}
        it.setSymbol(QgsFillSymbol.createSimple(props))
        return self._place(it, x, y, w, h, page)

    def picture(self, path, x, y, w, h, page):
        it = QgsLayoutItemPicture(self.l)
        it.setResizeMode(QgsLayoutItemPicture.Zoom)
        it.setPicturePath(str(path))
        try:
            it.setPictureAnchor(QgsLayoutItem.Middle)
        except Exception:
            pass
        return self._place(it, x, y, w, h, page)

    def heading(self, text, y, page):
        self.label(text, X0, y, W, 6.5, page, size=12, bold=True, color=NAVY, valign=Qt.AlignVCenter)
        self.rect(X0, y + 6.6, W, 0.5, page, "#1f78b4")
        return y + 8.5

    def grid(self, x_right, y, widths, rows, page, header=True, row_h=5.6, size=8):
        """Right-to-left table of labels: the first logical column is the right-most one."""
        for r, row in enumerate(rows):
            x = x_right
            for c, cell in enumerate(row):
                w = widths[c]
                x -= w
                head = header and r == 0
                self.label(str(cell), x, y + r * row_h, w, row_h, page, size=size, bold=head, frame=True, bg="#eef3f7" if head else None,
                           valign=Qt.AlignVCenter, align=Qt.AlignRight if c == 0 else Qt.AlignCenter, margin=1.0)
        return y + len(rows) * row_h + 2


def build_layout(project, summary_path, title=None):
    s = json.loads(Path(summary_path).read_text(encoding="utf-8"))
    img = s.get("images", {})
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(title or s["title"])
    pc = layout.pageCollection()
    pc.page(0).setPageSize("A4", QgsLayoutItemPage.Portrait)
    p2 = QgsLayoutItemPage(layout)
    p2.setPageSize("A4", QgsLayoutItemPage.Portrait)
    pc.addPage(p2)
    b = _Builder(layout)

    # ------------------------------------------------ page 1
    b.rect(0, 0, 210, 27, 0, SLATE)
    taken = logo_box(b, X0, 5.5, 16.0)
    X_T, W_T = X0 + taken + 2 if taken else X0, W - taken - 2 if taken else W
    b.label(s["title"], X_T, 5, W_T, 11, 0, size=17 if taken else 20, bold=True, color=QColor("white"), valign=Qt.AlignVCenter)
    b.label(s["subtitle"], X_T, 16.5, W_T, 8, 0, size=8.5 if taken else 10, color=QColor("#cfd8dc"), valign=Qt.AlignVCenter)
    y = b.grid(X0 + W, 31, [44, 142], [[k, v] for k, v in s["meta"]], 0, header=False, size=8.5, row_h=5.8)
    y += 1
    bw, gap = 43.5, 4.0
    for i, (cap, val) in enumerate(s["kpis"]):
        x = X0 + W - (i + 1) * bw - i * gap
        b.rect(x, y, bw, 17, 0, "#f1f6fa")
        b.rect(x + bw - 1.2, y, 1.2, 17, 0, "#00796B")
        b.label(val, x, y + 1, bw - 3, 9, 0, size=15, bold=True, color=QColor("#00796B"), valign=Qt.AlignVCenter)
        b.label(cap, x, y + 10, bw - 3, 6, 0, size=8, color=GREY, valign=Qt.AlignVCenter)
    y += 20
    warn = s.get("warning")
    if warn:                                  # part of the stretch was never observed: say it next to the numbers
        b.rect(X0, y - 1.5, W, 11, 0, "#fdecea")
        b.rect(X0 + W - 1.2, y - 1.5, 1.2, 11, 0, "#b91c1c")
        b.label(warn, X0 + 1, y - 1.5, W - 3, 11, 0, size=8.5, bold=True, color=QColor("#7f1d1d"), valign=Qt.AlignVCenter)
        y += 11.5
    y = b.heading("خريطة الغمر", y, 0)
    long_run = "chart_sections" in img
    map_max = (78.0 if long_run else 112.0) - (11.5 if warn else 0.0) - 5.8 * max(len(s["meta"]) - 5, 0)
    map_h = map_max
    if "map" in img and Path(img["map"]).exists():
        from qgis.PyQt.QtGui import QImage
        im = QImage(str(img["map"]))
        if not im.isNull():
            map_h = max(40.0, min(map_max, W * im.height() / im.width()))
        b.picture(img["map"], X0, y, W, map_h, 0)
    y += map_h + 1
    lw = W / max(len(s["legend"]), 1)
    for i, (txt, col) in enumerate(s["legend"]):
        x = X0 + W - (i + 1) * lw
        b.rect(x + lw - 5, y + 1.3, 4, 3.4, 0, col, line="#888888")
        b.label(txt, x, y, lw - 5.5, 6, 0, size=7.5, valign=Qt.AlignVCenter)
    y += 8
    if long_run and Path(img["chart_sections"]).exists():
        y = b.heading("الغمر على طول النهر (كل قطاع 10 كم" + ("، البنفسجي لم يُرصد)" if warn else ")") + s.get("chart_flag", ""), y, 0)
        b.picture(img["chart_sections"], X0, y, W, 38, 0)
        y += 40
    y = b.heading("ماذا تعني الأرقام؟", y, 0)
    b.label("\n".join("• " + t for t in s["read"]), X0, y, W, 297 - y - 12, 0, size=9)
    b.label(f"{s['generated']}  |  Euphrates Inundation Monitor {s['engine_version']}", X0, 287, W, 5, 0, size=7, color=GREY, align=Qt.AlignLeft)

    # ------------------------------------------------ page 2
    y = 12.0
    y = b.heading("المساحات المغمورة حسب التاريخ ومقارنتها" + s.get("chart_flag", ""), y, 1)
    ch = 78.0
    if "chart_dates" in img and Path(img["chart_dates"]).exists():
        b.picture(img["chart_dates"], X0, y, W, ch, 1)
    y += ch + 1
    b.label(s["chart_note"], X0, y, W, 9, 1, size=7.5, color=GREY)
    y += 10
    n = len(s["date_table_head"])
    widths = [52, 38, 58, 38][:n]
    scale = W / sum(widths)
    widths = [w * scale for w in widths]
    y = b.grid(X0 + W, y, widths, [s["date_table_head"]] + s["date_table"], 1, size=8)
    b.label(f"مساحة مياه المرجع في المنطقة: {s['baseline_water_km2']:.2f} كم²", X0, y - 1, W, 5, 1, size=8, color=GREY)
    y += 6
    y = b.heading("الدقة وجودة النتيجة", y, 1)
    y = b.grid(X0 + W, y, [118, 68], [[a, v] for a, v in s["accuracy_rows"]], 1, header=False, size=8)
    nh = 11 if len(s["accuracy_note"]) < 230 else 16             # the radar note is one line longer than the box held
    b.rect(X0, y, W, nh, 1, "#fff8e6")
    b.rect(X0 + W - 1.2, y, 1.2, nh, 1, "#e69100")
    b.label(s["accuracy_note"], X0 + 1, y, W - 3, nh, 1, size=8, valign=Qt.AlignVCenter)
    y += nh + 3
    y = b.heading("معلومات مهمة", y, 1)
    b.label("\n".join("• " + t for t in s["notes"]), X0, y, W, 292 - y, 1, size=7.5)
    if s.get("priority"):
        _priority_page(layout, pc, b, s["priority"])
    return layout


def _priority_page(layout, pc, b, p):
    """Page 3: the places that deserve attention first, with the reason for each level."""
    page = QgsLayoutItemPage(layout)
    page.setPageSize("A4", QgsLayoutItemPage.Portrait)
    pc.addPage(page)
    y = b.heading(p["title"], 12.0, 2)
    b.label(p["line"], X0, y - 1, W, 6, 2, size=8.5, valign=Qt.AlignVCenter)
    y += 7
    if p["rows"]:
        widths = [8, 20, 16, 13, 68, 27, 34]
        widths = [w * W / sum(widths) for w in widths]
        y = b.grid(X0 + W, y, widths, [p["head"]] + p["rows"], 2, size=7, row_h=9.0)
    y = b.heading("كيف حُددت الدرجة؟", y + 2, 2)
    b.label("\n".join("• " + t for t in p["rules"] + p["notes"]), X0, y, W, 292 - y, 2, size=8)


def add_and_export(project, run_dir, summary_path, log=None, stem="تقرير_الغمر"):
    """Create the layout in `project`, export the PDF and the .qpt template next to the summary. Returns paths."""
    s = json.loads(Path(summary_path).read_text(encoding="utf-8"))
    name = f"{s['title']} {Path(run_dir).parent.name}/{Path(run_dir).name}"
    mgr = project.layoutManager()
    old = mgr.layoutByName(name)
    if old is not None:
        mgr.removeLayout(old)
    layout = build_layout(project, summary_path, name)
    mgr.addLayout(layout)
    folder = Path(summary_path).parent
    pdf, qpt = folder / f"{stem}.pdf", folder / "Flood_Report_Template.qpt"
    res = QgsLayoutExporter(layout).exportToPdf(str(pdf), QgsLayoutExporter.PdfExportSettings())
    ok_pdf = res == QgsLayoutExporter.Success
    layout.saveAsTemplate(str(qpt), QgsReadWriteContext())
    if log:
        log(f"Arabic PDF report: {pdf}" if ok_pdf else "The PDF could not be exported; open the layout in Layout Manager and export it.")
    return {"pdf": str(pdf) if ok_pdf else None, "template": str(qpt), "layout": name}
