"""Review a finished run on the map: remove false new-inundation patches, draw missing ones, approve.

The decisions are written straight into <run>/review/review.gpkg. Building that file and computing the approved result
run in the engine process (engine/review.py), like the analysis does. The automatic result is never changed.
"""
import json
import tempfile
from pathlib import Path

from qgis.core import (QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFillSymbol,
                       QgsGeometry, QgsPointXY, QgsProject, QgsRendererCategory, QgsSettings, QgsVectorLayer, QgsWkbTypes)
from qgis.gui import QgsMapTool, QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt.QtCore import QDateTime, QProcess, QProcessEnvironment, Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDockWidget, QFileDialog, QHeaderView, QLabel,
                                 QLineEdit, QMessageBox, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout,
                                 QWidget)

from .widgets import ListBox, NumberBox
from .i18n import T, direction
from .algorithm import default_output_dir
from .engine_loader import engine_root, python_executable, subprocess_env

UTM = "EPSG:32638"
DUNAM = 2500.0
FAR_M = 300
LAYER_NAME = "مراجعة الغمر · Review"
# the Arabic word is what is saved in the review file and printed in the Arabic report
REASONS = [("رمل أو أرض ملساء", "Sand or smooth ground"), ("ظل غيم أو تضاريس", "Cloud or terrain shadow"), ("بناية أو سقف", "Building or roof"),
           ("حقل مسقي أو حوض", "Irrigated field or basin"), ("قناة أو بحيرة دائمة", "Canal or permanent lake"), ("سبب آخر", "Other reason")]
STATES = {"kept": ("مقبولة", "Kept"), "far": ("للمراجعة", "Check"), "removed": ("محذوفة", "Removed"), "added": ("مضافة", "Added")}
ORDER = {"far": 0, "added": 1, "kept": 2, "removed": 3}


class _DrawPolygon(QgsMapTool):
    """Left click adds a corner, right click finishes. Esc, the cancel button or choosing any other tool throws away
    what was half drawn: nothing unfinished stays on the map or in the file."""

    def __init__(self, canvas, done, ended=None):
        super().__init__(canvas)
        self.done, self.ended, self.points = done, ended, []
        self.band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self.band.setColor(QColor(22, 163, 74))
        self.band.setFillColor(QColor(22, 163, 74, 50))
        self.band.setWidth(2)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            pts = self.points
            self.reset()
            if len(pts) >= 3:
                self.done(QgsGeometry.fromPolygonXY([pts]))
            self.finish(len(pts) >= 3)
            return
        self.points.append(QgsPointXY(self.toMapCoordinates(e.pos())))
        self._show(self.points)

    def canvasMoveEvent(self, e):
        if self.points:
            self._show(self.points + [QgsPointXY(self.toMapCoordinates(e.pos()))])

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.reset()
            self.finish(False)
            e.ignore()
        elif e.key() == Qt.Key_Backspace and self.points:          # take back the last corner
            self.points.pop()
            self._show(self.points) if self.points else self.reset()
            e.ignore()

    def deactivate(self):
        half = bool(self.points)
        self.reset()
        super().deactivate()
        if self.ended:
            self.ended(False if half else None)

    def finish(self, completed):
        self.canvas().unsetMapTool(self)
        if self.ended and not completed:
            self.ended(False)

    def reset(self):
        self.points = []
        self.band.reset(QgsWkbTypes.PolygonGeometry)

    def _show(self, pts):
        self.band.setToGeometry(QgsGeometry.fromPolygonXY([pts]), None)

    def remove(self):
        self.canvas().scene().removeItem(self.band)


class ReviewDock(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(T("مراجعة النتيجة", "Review"), parent)
        self.setObjectName("EuphratesReviewDock")
        self.iface, self.canvas = iface, iface.mapCanvas()
        self.run_dir = None
        self.layer_id = None
        self.tool = self.draw_tool = None
        self.proc = None
        self.pdf = None
        self._rows = []             # feature ids in table order
        self._build()

    # ------------------------------------------------------------ layout
    def _build(self):
        body = QWidget()
        body.setLayoutDirection(direction())
        v = QVBoxLayout(body)

        b = QPushButton(T("افتح نتيجة محفوظة…", "Open a saved result…"))
        b.clicked.connect(self._choose)
        v.addWidget(b)
        self.run_label = self._note(T("لا توجد نتيجة مفتوحة.", "No result is open."))
        v.addWidget(self.run_label)

        v.addWidget(QLabel(T("علّم ما يبعد عن النهر أكثر من:", "Mark patches farther from the river than:")))
        self.far = NumberBox()
        self.far.setRange(50, 3000)
        self.far.setSingleStep(50)
        self.far.setValue(FAR_M)
        self.far.setSuffix(" m")
        self.far.setLayoutDirection(Qt.LeftToRight)
        self.far.valueChanged.connect(self._threshold_changed)
        v.addWidget(self.far)
        self.only_far = QCheckBox(T("اعرض فقط التي تحتاج مراجعة", "Show only those to check"))
        self.only_far.toggled.connect(lambda _: self.refresh())
        v.addWidget(self.only_far)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([T("دونم", "Dunam"), T("البعد م", "Distance m"), T("الحالة", "State")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)      # the columns share the width, no side scrolling
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(240)
        self.table.itemSelectionChanged.connect(self._show_selected)
        v.addWidget(self.table, 1)

        self.b_pick = QPushButton(T("اختر من الخريطة", "Pick on the map"))
        self.b_pick.clicked.connect(self._pick)
        v.addWidget(self.b_pick)
        v.addWidget(QLabel(T("سبب الحذف:", "Reason for removing:")))
        self.reason = ListBox()
        for ar, en in REASONS:
            self.reason.addItem(T(ar, en), ar)
        self.reason.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.reason.setMinimumContentsLength(12)
        v.addWidget(self.reason)
        self.b_remove = QPushButton(T("احذف المحدد", "Remove selected"))
        self.b_remove.clicked.connect(self.remove_selected)
        v.addWidget(self.b_remove)
        self.b_restore = QPushButton(T("استرجع المحدد", "Restore selected"))
        self.b_restore.clicked.connect(self.restore_selected)
        v.addWidget(self.b_restore)
        self.b_draw = QPushButton(T("ارسم مساحة غمر ناقصة", "Draw a missing area"))
        self.b_draw.clicked.connect(self._draw)
        v.addWidget(self.b_draw)
        self.b_cancel = QPushButton(T("✕ ألغِ الرسم", "✕ Cancel drawing"))
        self.b_cancel.clicked.connect(self.cancel_drawing)
        self.b_cancel.setVisible(False)
        v.addWidget(self.b_cancel)

        self.totals = QLabel()
        self.totals.setWordWrap(True)
        self.totals.setStyleSheet("font-weight:bold;")
        v.addWidget(self.totals)

        v.addWidget(self._note(T("اسم المراجع (يظهر في التقرير):", "Reviewer name (shown in the report):")))
        self.reviewer = QLineEdit(QgsSettings().value("euphratesflood/reviewer", ""))
        v.addWidget(self.reviewer)
        self.b_approve = QPushButton(T("اعتمد وأطلع التقرير", "Approve and make the report"))
        self.b_approve.setStyleSheet("font-weight:bold; padding:7px;")
        self.b_approve.clicked.connect(self.approve)
        v.addWidget(self.b_approve)
        self.status = self._note()
        v.addWidget(self.status)
        self.b_pdf = QPushButton(T("التقرير المعتمد PDF", "Approved PDF report"))
        self.b_pdf.clicked.connect(lambda: self._open(self.pdf))
        self.b_pdf.setEnabled(False)
        v.addWidget(self.b_pdf)
        self.b_english = QPushButton(T("التقرير والداشبورد بالإنكليزي", "English report and dashboard"))
        self.b_english.clicked.connect(self._make_english)
        v.addWidget(self.b_english)
        self.b_folder = QPushButton(T("مجلد المراجعة", "Review folder"))
        self.b_folder.clicked.connect(lambda: self._open(self.run_dir / "review" if self.run_dir else None))
        v.addWidget(self.b_folder)
        self.b_map = QPushButton(T("طباعة خريطة A3 / A4", "Print an A3 / A4 map"))
        self.b_map.clicked.connect(self._print_map)
        v.addWidget(self.b_map)

        scroll = QScrollArea()                       # a low laptop screen scrolls instead of squeezing the table
        scroll.setWidgetResizable(True)
        scroll.setLayoutDirection(direction())
        scroll.setWidget(body)
        self.setWidget(scroll)
        self.setMinimumWidth(400)
        self._enable(False)

    @staticmethod
    def _note(text=""):
        w = QLabel(text)
        w.setWordWrap(True)
        w.setStyleSheet("color:#475569;")
        return w

    def _enable(self, on):
        for w in (self.b_pick, self.b_remove, self.b_restore, self.b_draw, self.b_approve, self.b_folder, self.b_map, self.b_english):
            w.setEnabled(on)

    def _print_map(self):
        from . import map_print
        if self.run_dir:
            map_print.print_from_qgis(self.iface, self.run_dir)

    # ------------------------------------------------------------ open a run
    def _choose(self):
        d = QFileDialog.getExistingDirectory(self, T("اختر مجلد النتيجة (يبدأ عادة بـ flood_)", "Choose a result folder (usually starts with flood_)"), default_output_dir())
        if d:
            self.open_run(d)

    def open_run(self, run_dir):
        if self.proc is not None:
            return
        self.run_dir = Path(run_dir)
        self.pdf = None
        self.b_pdf.setEnabled(False)
        self._enable(False)
        self.table.setRowCount(0)
        self.totals.clear()
        self.run_label.setText(self.run_dir.name)
        self.status.setText(T("يجهّز البقع للمراجعة…", "Preparing the patches…"))
        self._engine({"review": "prepare", "run_dir": str(self.run_dir)}, self._prepared)

    def _prepared(self, msg):
        self.load(msg["review"])
        self.status.setText(T("اختر البقع الغلط واحذفها، ثم اعتمد. الحذف قابل للاسترجاع.", "Select wrong patches and remove them, then approve. Removing can be undone."))

    def load(self, gpkg):
        """Show the review file on the map and in the table."""
        project = QgsProject.instance()
        if self.layer_id and project.mapLayer(self.layer_id):
            project.removeMapLayer(self.layer_id)
        layer = QgsVectorLayer(f"{gpkg}|layername=patches", LAYER_NAME, "ogr")
        if not layer.isValid():
            self.status.setText(T("تعذر فتح ملف المراجعة.", "The review file could not be opened."))
            return
        self.run_dir = Path(gpkg).parents[1]
        self.run_label.setText(self.run_dir.name)
        project.addMapLayer(layer)
        self.layer_id = layer.id()
        self._style(layer)
        self._enable(True)
        self.refresh()

    def layer(self):
        layer = QgsProject.instance().mapLayer(self.layer_id) if self.layer_id else None
        if layer is None:
            self.status.setText(T("طبقة المراجعة انحذفت من المشروع. افتح النتيجة من جديد.", "The review layer was removed from the project. Open the result again."))
        return layer

    def _style(self, layer):
        expr = (f'CASE WHEN "status"=\'removed\' THEN \'removed\' WHEN "source"=\'manual\' THEN \'added\' '
                f'WHEN "dist_m" > {self.far.value()} THEN \'far\' ELSE \'kept\' END')
        looks = {"kept": {"color": "230,80,20,130", "outline_color": "230,80,20", "outline_width": "0.5"},
                 "far": {"color": "250,204,21,110", "outline_color": "126,34,206", "outline_width": "1.1"},
                 "removed": {"color": "0,0,0,0", "outline_color": "100,116,139", "outline_width": "0.5", "outline_style": "dash"},
                 "added": {"color": "22,163,74,120", "outline_color": "22,101,52", "outline_width": "0.6"}}
        cats = [QgsRendererCategory(k, QgsFillSymbol.createSimple(p), T(*STATES[k])) for k, p in looks.items()]
        layer.setRenderer(QgsCategorizedSymbolRenderer(expr, cats))
        layer.triggerRepaint()

    def _threshold_changed(self, _):
        layer = QgsProject.instance().mapLayer(self.layer_id) if self.layer_id else None
        if layer:
            self._style(layer)
            self.refresh()

    # ------------------------------------------------------------ the table
    def state_of(self, f):
        if f["status"] == "removed":
            return "removed"
        if f["source"] == "manual":
            return "added"
        return "far" if f["dist_m"] > self.far.value() else "kept"

    def refresh(self):
        layer = self.layer()
        if layer is None:
            return
        feats = list(layer.getFeatures())
        rows = [(self.state_of(f), f) for f in feats]
        shown = [r for r in rows if not self.only_far.isChecked() or r[0] == "far"]
        shown.sort(key=lambda r: (ORDER[r[0]], -r[1]["area_m2"]))
        self.table.blockSignals(True)
        self.table.setRowCount(len(shown))
        self._rows = []
        for i, (state, f) in enumerate(shown):
            dist = "-" if f["source"] == "manual" else f"{f['dist_m']:.0f}"
            why = ""
            if state == "removed" and f["reason"]:
                shown_reason = T(f["reason"], dict(REASONS).get(f["reason"], f["reason"]))
                why = T("سبب الحذف: ", "Removed: ") + shown_reason
            for j, text in enumerate((f"{f['area_m2'] / DUNAM:,.1f}", dist, T(*STATES[state]))):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignCenter)
                it.setToolTip(why or text)
                if state == "far":
                    it.setBackground(QColor("#fef08a"))
                elif state == "removed":
                    it.setForeground(QColor("#64748b"))
                self.table.setItem(i, j, it)
            self._rows.append(f.id())
        self.table.blockSignals(False)
        self._totals(rows)

    def _totals(self, rows):
        auto = sum(f["area_m2"] for _, f in rows if f["source"] == "auto")
        removed = sum(f["area_m2"] for s, f in rows if s == "removed" and f["source"] == "auto")
        drawn = [f.geometry() for s, f in rows if s == "added"]
        added = 0.0
        if drawn:                    # counted like the report: only what no kept patch already covers, overlaps once
            extra = QgsGeometry.unaryUnion(drawn)
            kept = [f.geometry() for s, f in rows if s in ("kept", "far")]
            if kept:
                extra = extra.difference(QgsGeometry.unaryUnion(kept))
            added = max(extra.area(), 0.0)
        far = sum(1 for s, _ in rows if s == "far")
        a, r, d, left = (f"{v / DUNAM:,.0f}" for v in (auto, removed, added, auto - removed + added))
        self.totals.setText(T(f"الآلي: {a} دونم\nالمحذوف: {r}   ·   المضاف: {d}\nبعد المراجعة: {left} دونم\nتحتاج مراجعة: {far} بقعة",
                              f"Automatic: {a} dunam\nRemoved: {r}   ·   Added: {d}\nAfter review: {left} dunam\nTo check: {far} patches"))

    def selected_ids(self):
        return [self._rows[i.row()] for i in self.table.selectionModel().selectedRows()]

    def _show_selected(self):
        layer = self.layer()
        ids = self.selected_ids()
        if layer is None:
            return
        layer.selectByIds(ids)
        if not ids:
            return
        box = None
        for f in layer.getFeatures():
            if f.id() in ids:
                g = f.geometry().boundingBox()
                if box is None:
                    box = g
                else:
                    box.combineExtentWith(g)
        to_map = QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(), QgsProject.instance())
        box = to_map.transformBoundingBox(box)
        box.grow(max(box.width(), box.height(), 200.0 if not self.canvas.mapSettings().destinationCrs().isGeographic() else 0.002) * 1.5)
        self.canvas.setExtent(box)
        self.canvas.refresh()

    # ------------------------------------------------------------ decisions
    def _set_status(self, ids, status, reason):
        layer = self.layer()
        if layer is None or not ids:
            return False
        idx = {n: layer.fields().indexOf(n) for n in ("status", "reason", "reviewer", "changed")}
        now = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm")
        values = {idx["status"]: status, idx["reason"]: reason, idx["reviewer"]: self.reviewer.text().strip(), idx["changed"]: now}
        ok = layer.dataProvider().changeAttributeValues({i: dict(values) for i in ids})
        if not ok:
            self.status.setText(T("تعذر حفظ التغيير في ملف المراجعة.", "The change could not be saved in the review file."))
        self.pdf = None                      # the approved report no longer matches
        self.b_pdf.setEnabled(False)
        layer.triggerRepaint()
        self.refresh()
        return ok

    def remove_selected(self):
        ids = self.selected_ids()
        if not ids:
            self.status.setText(T("حدّد بقعة من الجدول أو من الخريطة أولاً.", "Select a patch in the table or on the map first."))
            return
        layer = self.layer()
        if layer is None:
            return
        area = f"{sum(f['area_m2'] for f in layer.getFeatures() if f.id() in ids) / DUNAM:,.1f}"
        reason = self.reason.currentText()
        if not self._ask(T("تأكيد الحذف", "Confirm removal"),
                         T(f"تأكد: تحذف {len(ids)} بقعة ({area} دونم) بسبب «{reason}»؟", f"Are you sure? Remove {len(ids)} patches ({area} dunam) as «{reason}»?")):
            self.status.setText(T("لم يُحذف شيء.", "Nothing was removed."))
            return
        if self._set_status(ids, "removed", self.reason.currentData()):
            self.status.setText(T(f"حُذفت {len(ids)} بقعة. تكدر تسترجعها.", f"Removed {len(ids)} patches. You can restore them."))

    def restore_selected(self):
        ids = self.selected_ids()
        if not ids:
            self.status.setText(T("حدّد بقعة محذوفة من الجدول أولاً.", "Select a removed patch in the table first."))
            return
        if self._set_status(ids, "kept", ""):
            self.status.setText(T(f"استرجعت {len(ids)} بقعة.", f"Restored {len(ids)} patches."))

    def _pick(self):
        self.tool = QgsMapToolEmitPoint(self.canvas)
        self.tool.canvasClicked.connect(lambda p, button: self.pick_at(p))
        self.canvas.setMapTool(self.tool)
        self.status.setText(T("انقر على بقعة في الخريطة.", "Click a patch on the map."))

    def pick_at(self, map_point):
        layer = self.layer()
        if layer is None:
            return False
        tr = QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), layer.crs(), QgsProject.instance())
        near = QgsPointXY(map_point.x() + 8 * self.canvas.mapUnitsPerPixel(), map_point.y())
        p = tr.transform(map_point)
        tolerance = max(p.distance(tr.transform(near)), 10.0)
        g = QgsGeometry.fromPointXY(p)
        hits = sorted((f.geometry().distance(g), f.id()) for f in layer.getFeatures())
        if not hits or hits[0][0] > tolerance or hits[0][1] not in self._rows:
            self.status.setText(T("ماكو بقعة بهذا المكان.", "There is no patch here."))
            return False
        self.table.selectRow(self._rows.index(hits[0][1]))
        return True

    def _draw(self):
        if self.draw_tool is None:
            self.draw_tool = _DrawPolygon(self.canvas, self._drawn, self._drawing_ended)
        self.canvas.setMapTool(self.draw_tool)
        self.b_cancel.setVisible(True)
        self.status.setText(T("انقر زوايا المساحة، ثم زر الفأرة الأيمن للإنهاء. Backspace يمسح آخر زاوية، وEsc يلغي.",
                              "Click the corners, then right-click to finish. Backspace removes the last corner, Esc cancels."))

    def cancel_drawing(self):
        if self.draw_tool is not None:
            self.draw_tool.reset()
            self.canvas.unsetMapTool(self.draw_tool)
        self._drawing_ended(False)

    def _drawing_ended(self, completed):
        self.b_cancel.setVisible(False)
        if completed is False:
            self.status.setText(T("أُلغي الرسم. لم يُضف شيء.", "Drawing cancelled. Nothing was added."))

    def _drawn(self, map_geometry):
        g = QgsGeometry(map_geometry)
        layer = self.layer()
        if layer is None:
            return
        g.transform(QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), layer.crs(), QgsProject.instance()))
        area = f"{g.area() / DUNAM:,.1f}"
        if self._ask(T("إضافة مساحة", "Add an area"), T(f"تضيف المساحة المرسومة ({area} دونم) إلى الغمر؟", f"Add the drawn area ({area} dunam) to the inundation?")):
            self.add_area(map_geometry)
        else:
            self.status.setText(T("لم تُضف المساحة.", "The area was not added."))

    def add_area(self, map_geometry):
        """map_geometry: a polygon in map coordinates, drawn by the reviewer."""
        layer = self.layer()
        if layer is None:
            return False
        g = QgsGeometry(map_geometry)
        g.transform(QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), layer.crs(), QgsProject.instance()))
        g = g.makeValid()
        if g.isEmpty() or g.area() <= 0:
            self.status.setText(T("المساحة المرسومة غير صالحة. ارسمها من جديد.", "The drawn area is not valid. Draw it again."))
            return False
        g.convertToMultiType()
        f = QgsFeature(layer.fields())
        f.setGeometry(g)
        for name, value in (("patch_id", 0), ("source", "manual"), ("area_m2", g.area()), ("dist_m", 0.0), ("status", "kept"),
                            ("reason", ""), ("reviewer", self.reviewer.text().strip()),
                            ("changed", QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm"))):
            f.setAttribute(name, value)
        ok, _ = layer.dataProvider().addFeatures([f])
        layer.updateExtents()
        layer.triggerRepaint()
        self.pdf = None
        self.b_pdf.setEnabled(False)
        self.refresh()
        self.status.setText(T("أضيفت المساحة.", "Area added.") if ok else T("تعذر حفظ المساحة.", "The area could not be saved."))
        return ok

    # ------------------------------------------------------------ approve
    def approve(self):
        layer = self.layer()
        if layer is None or self.proc is not None:
            return
        name = self.reviewer.text().strip()
        if not name:
            self.status.setText(T("اكتب اسم المراجع أولاً.", "Type the reviewer name first."))
            return
        far = sum(1 for f in layer.getFeatures() if self.state_of(f) == "far")
        if far and not self._confirm(T(f"بقيت {far} بقعة بعيدة عن النهر لم تُحذف، وتُعتبر مقبولة. تتابع الاعتماد؟", f"{far} patches far from the river are still there and will count as accepted. Approve anyway?")):
            return
        QgsSettings().setValue("euphratesflood/reviewer", name)
        self.status.setText(T("يحسب النتيجة المعتمدة ويطلع التقرير…", "Calculating the approved result and the report…"))
        self._enable(False)
        self._engine({"review": "approve", "run_dir": str(self.run_dir), "reviewer": name, "far_m": self.far.value()}, self._approved)

    def _confirm(self, text):
        return self._ask(T("اعتماد النتيجة", "Approve the result"), text)

    def _ask(self, title, text):
        """A yes or no question; «no» is the default, so Enter or closing the window changes nothing."""
        box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        box.setEscapeButton(QMessageBox.No)
        box.setLayoutDirection(direction())
        box.button(QMessageBox.Yes).setText(T("نعم", "Yes"))
        box.button(QMessageBox.No).setText(T("لا", "No"))
        return box.exec_() == QMessageBox.Yes

    def _approved(self, msg):
        self._enable(True)
        ok, a, r, d = (f"{msg[k] / DUNAM:,.0f}" for k in ("approved_m2", "auto_m2", "removed_m2", "added_m2"))
        text = T(f"اعتُمدت: {ok} دونم (الآلي {a}، حُذف {r}، أُضيف {d}).", f"Approved: {ok} dunam (automatic {a}, removed {r}, added {d}).")
        try:
            from . import report_layout
            out = report_layout.add_and_export(QgsProject.instance(), self.run_dir / "review", msg["summary"],
                                               stem="تقرير_الغمر_المعتمد")
            self.pdf = out["pdf"]
            self.b_pdf.setEnabled(bool(self.pdf))
            if not self.pdf:
                text += T("\nتعذر تصدير PDF؛ افتح التخطيط من Layout Manager.", "\nThe PDF could not be exported; open the layout from the Layout Manager.")
        except Exception as e:
            text += T("\nالأرقام محفوظة لكن تعذر إخراج PDF: ", "\nThe figures are saved but the PDF failed: ") + str(e)
        self.status.setText(text)

    # ------------------------------------------------------------ engine process
    def _engine(self, request, done):
        req = Path(tempfile.mkdtemp(prefix="efm_review_")) / "review.json"
        req.write_text(json.dumps(request), encoding="utf-8")
        try:
            root = engine_root()
            env = QProcessEnvironment()
            for k, val in subprocess_env(root).items():
                env.insert(k, val)
            self.proc = QProcess(self)
            self.proc.setProcessEnvironment(env)
            self.proc.setWorkingDirectory(str(root))
            self.proc.finished.connect(lambda *_: self._finished(done))
            self.proc.errorOccurred.connect(self._not_started)
            self.proc.start(str(python_executable()), ["-m", "engine.run_cli", str(req)])
        except Exception as e:
            self.proc = None
            self.status.setText(T("تعذر تشغيل المحرك: ", "The engine could not start: ") + str(e))

    def _not_started(self, error):
        if error == QProcess.FailedToStart:
            self.proc = None
            self.status.setText(T("تعذر تشغيل المحرك.", "The engine could not start."))

    def _finished(self, done):
        out = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        err = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        self.proc = None
        msg = None
        for line in out.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") in ("result", "error"):
                msg = m
        if msg is None or msg["type"] == "error":
            self.status.setText(msg["message"] if msg else err[-300:])
            self._enable(self.layer_id is not None and QgsProject.instance().mapLayer(self.layer_id) is not None)
            return
        done(msg)

    # ------------------------------------------------------------ English copy
    def _make_english(self):
        if self.proc is not None or not self.run_dir:
            return
        self._enable(False)
        self.status.setText(T("يجهّز النسخة الإنكليزية…", "Preparing the English report and dashboard…"))
        self._engine({"english": str(self.run_dir)}, self._english_ready)

    def _english_ready(self, msg):
        self._enable(True)
        try:
            from . import report_layout
            made = report_layout.export_english(QgsProject.instance(), self.run_dir, msg)
        except Exception as e:
            self.status.setText(T("تعذر إخراج PDF: ", "The PDF could not be made: ") + str(e))
            return
        pdf = made["approved_pdf"] or made["pdf"]            # the approved one, once the result was approved
        self.status.setText(T("جاهزة: التقرير والداشبورد بالإنكليزي.", "The English report and dashboard are ready.") if pdf else
                            T("لم يُحدَّث ملف PDF. أغلقه إن كان مفتوحاً ثم أعد المحاولة.", "The PDF was not updated. Close it if it is open and try again."))
        self._open(pdf)
        self._open(msg["dashboard"])

    # ------------------------------------------------------------ misc
    @staticmethod
    def _open(path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def cleanup(self):
        if self.proc is not None:
            self.proc.kill()
        for t in (self.tool, self.draw_tool):
            if t is not None:
                self.canvas.unsetMapTool(t)
        if self.draw_tool is not None:
            self.draw_tool.remove()
