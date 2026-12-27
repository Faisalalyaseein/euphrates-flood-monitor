"""The simple panel: area, inundation week, comparison date, check of the available images, run.

It only collects the choices and hands them to the Processing tool (algorithm.py). The image check runs the engine in its own
process, like the analysis does, so QGIS stays responsive and PROJ is never used from two threads.
"""
import csv
import json
import tempfile
from pathlib import Path

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY,
                       QgsProcessingAlgRunnerTask, QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsVectorLayer, QgsWkbTypes)
from qgis.gui import QgsMapToolEmitPoint, QgsMapToolExtent, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import QDate, QDateTime, QProcess, QProcessEnvironment, Qt, QTime, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QColor, QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDateEdit, QDockWidget, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                                 QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
                                 QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from .algorithm import MAX_EVENT_DAYS, FloodChangeAlgorithm as F, default_output_dir
from .engine_loader import engine_module, engine_root, python_executable, subprocess_env

ALG_ID = "euphratesflood:floodchange"
UTM = "EPSG:32638"
LL = "EPSG:4326"
FAR_M = 5000.0          # a click farther than this from the river is refused
COMPARE_DAYS = 10       # images are listed this many days around the chosen comparison date
CLOUDY = 60.0
HEAD_CSS = "background:#37474F; color:white; font-weight:bold; padding:5px 8px; border-radius:4px;"


class _Feedback(QgsProcessingFeedback):
    """Passes the messages of the running tool to the panel (signals are safe across threads)."""
    said = pyqtSignal(str)
    failed = pyqtSignal(str)

    def pushInfo(self, info):
        self.said.emit(info)
        super().pushInfo(info)

    def setProgressText(self, text):
        self.said.emit(text)
        super().setProgressText(text)

    def reportError(self, error, fatalError=False):
        self.failed.emit(error)
        super().reportError(error, fatalError)


def _head(text):
    w = QLabel(text)
    w.setStyleSheet(HEAD_CSS)
    return w


def _note(text=""):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setStyleSheet("color:#475569;")
    return w


HELP = """<div dir="rtl" align="right">
<h3>الخطوات</h3>
<p>1. <b>المنطقة:</b> نقطتان على النهر، أو مستطيل فوقه.</p>
<p>2. <b>أسبوع الغمر</b> ونوع الصور: بصرية، أو رادار للأيام الغائمة.</p>
<p>3. <b>شغّل التحليل</b>. المقارنة مع مرجع آب المخزّن.</p>
<p><b>المزيد:</b> المقارنة مع تاريخ تختاره (اضغط «افحص الصور» أولاً)، والتصريف، وطبقات المديرية، ومجلد الحفظ، وكاش الصور.</p>
<h3>بعد التشغيل (تبويب النتائج)</h3>
<p><b>راجع النتيجة</b> أولاً واحذف البقع الغلط، ثم اعتمدها. بعدها التقرير. موقف المدير وملف الفرق والخرائط تحت «المزيد».</p>
<p>النتيجة تقدير من صور الأقمار، غير متحقق ميدانياً.</p>
</div>"""


def _header():
    """The slate title bar with the partners' logos, as on the other Anbar tools."""
    box = QWidget()
    box.setObjectName("efmHeader")
    box.setStyleSheet("#efmHeader{background:#37474F;} #efmHeader QLabel{color:white;background:transparent;}")
    box.setAttribute(Qt.WA_StyledBackground, True)
    v = QVBoxLayout(box)
    v.setContentsMargins(8, 6, 8, 6)
    title = QLabel("رصد الغمر على نهر الفرات")
    title.setStyleSheet("font-weight:bold; font-size:13pt;")
    title.setAlignment(Qt.AlignCenter)
    sub = QLabel("Euphrates Inundation Monitor")
    sub.setStyleSheet("font-size:8pt;")
    sub.setAlignment(Qt.AlignCenter)
    v.addWidget(title)
    v.addWidget(sub)
    folder = engine_root() / "engine" / "web" / "brand"
    images = [folder / n for n in ("logo-gizdz.png", "logo-anbar.png", "logo-dwr.png")]
    images = [f for f in images if f.is_file()]
    if images:
        strip = QWidget()
        strip.setObjectName("efmLogos")
        strip.setStyleSheet("#efmLogos{background:white; border-radius:6px;}")
        strip.setAttribute(Qt.WA_StyledBackground, True)
        strip.setLayoutDirection(Qt.LeftToRight)
        h = QHBoxLayout(strip)
        h.setContentsMargins(8, 3, 8, 3)
        h.setSpacing(8)
        for f in images:
            pic = QLabel()
            pic.setPixmap(QPixmap(str(f)).scaledToHeight(30, Qt.SmoothTransformation))
            h.addWidget(pic)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(strip)
        row.addStretch(1)
        v.addLayout(row)
    return box


def _date_edit(d):
    w = QDateEdit(d)
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd")
    w.setLayoutDirection(Qt.LeftToRight)
    return w


def _foldable():
    """A «المزيد» button and the box it shows and hides."""
    button, box = QPushButton("المزيد ▾"), QWidget()
    button.setCheckable(True)
    button.setFlat(True)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    box.setVisible(False)

    def show(on):
        box.setVisible(on)
        button.setText("أقل ▴" if on else "المزيد ▾")

    button.toggled.connect(show)
    return button, box


class InundationPanel(QDockWidget):
    def __init__(self, iface, open_advanced, parent=None, open_review=None):
        super().__init__("تحليل الغمر · Inundation", parent)
        self.open_review = open_review
        self.setObjectName("EuphratesInundationPanel")
        self.iface, self.canvas, self.open_advanced = iface, iface.mapCanvas(), open_advanced
        self.start_pt = self.end_pt = None          # (lon, lat) on the river line
        self.rect_wkt = None
        self.tool = None
        self.proc = self.task = None
        self.results = {}
        self._radar_result = False
        self.markers = []
        self.line_band = QgsRubberBand(self.canvas, QgsWkbTypes.LineGeometry)
        self.line_band.setColor(QColor(220, 38, 38, 200))
        self.line_band.setWidth(4)
        self.rect_band = QgsRubberBand(self.canvas, QgsWkbTypes.PolygonGeometry)
        self.rect_band.setColor(QColor(220, 38, 38))
        self.rect_band.setFillColor(QColor(220, 38, 38, 30))
        self.rect_band.setWidth(2)
        self._route = None
        self._build()

    # ------------------------------------------------------------ layout
    def _build(self):
        body = QWidget()
        body.setLayoutDirection(Qt.RightToLeft)
        v = QVBoxLayout(body)

        v.addWidget(_head("1. المنطقة · Area"))
        row = QHBoxLayout()
        self.b_start = QPushButton("نقطة أولى · Point 1")
        self.b_end = QPushButton("نقطة ثانية · Point 2")
        self.b_start.clicked.connect(lambda: self._pick_point("start"))
        self.b_end.clicked.connect(lambda: self._pick_point("end"))
        row.addWidget(self.b_start)
        row.addWidget(self.b_end)
        v.addLayout(row)
        row = QHBoxLayout()
        b = QPushButton("أو ارسم مستطيل · Rectangle")
        b.clicked.connect(self._pick_rect)
        row.addWidget(b)
        b = QPushButton("امسح · Clear")
        b.clicked.connect(self.clear_area)
        row.addWidget(b)
        v.addLayout(row)
        self.area_note = _note("اضغط «نقطة أولى» ثم انقر على النهر. النقطة تنسحب إلى خط النهر.")
        v.addWidget(self.area_note)
        b = QPushButton("أضف النهر وصور الأقمار إلى الخريطة · Add map")
        b.clicked.connect(self._add_map)
        v.addWidget(b)

        v.addWidget(_head("2. أسبوع الغمر · Inundation week"))
        end = QDate.currentDate().addDays(-2)
        self.d0 = _date_edit(end.addDays(-6))
        self.d1 = _date_edit(end)
        self.d0.dateChanged.connect(self._week_changed)
        self.d1.dateChanged.connect(lambda _: self._forget_check())
        row = QHBoxLayout()
        row.addWidget(QLabel("من"))
        row.addWidget(self.d0, 1)
        row.addWidget(QLabel("إلى"))
        row.addWidget(self.d1, 1)
        v.addLayout(row)
        v.addWidget(_note("الأداة تختار أنظف صورة داخل هذه المدة."))
        self.r_s2 = QRadioButton("صور بصرية · Sentinel-2")
        self.r_s1 = QRadioButton("رادار للأيام الغائمة · Sentinel-1")
        self.r_s2.setChecked(True)
        box = QWidget()                                  # own box: these two radios must not switch the comparison radios
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.addWidget(self.r_s2)
        bv.addWidget(self.r_s1)
        v.addWidget(box)
        self.sensor_note = _note("")
        v.addWidget(self.sensor_note)
        self.r_s1.toggled.connect(self._sensor_changed)

        self.compare_line = _note("")                 # always in view: what the week is compared with
        v.addWidget(self.compare_line)
        self.b_more, self.more = _foldable()
        v.addWidget(self.b_more)
        v.addWidget(self.more)
        v.addStretch(1)
        v = self.more.layout()                        # what follows is optional
        v.addWidget(_head("المقارنة مع · Compare with"))
        self.r_ref = QRadioButton("المرجع الثابت (آب 2026) · Stored reference")
        self.r_date = QRadioButton("تاريخ معين · A chosen date")
        # each pair has its own group: without it Qt treats all four radios of the panel as one set and the choices jam
        self.g_sensor, self.g_compare = QButtonGroup(self), QButtonGroup(self)
        for group, pair in ((self.g_sensor, (self.r_s2, self.r_s1)), (self.g_compare, (self.r_ref, self.r_date))):
            for radio in pair:
                group.addButton(radio)
        self.r_ref.setChecked(True)
        self.r_date.toggled.connect(self._compare_changed)
        self._compare_text()
        v.addWidget(self.r_ref)
        v.addWidget(self.r_date)
        self.dc = _date_edit(end.addDays(-37))
        self.dc.dateChanged.connect(lambda _: self._forget_check())
        self.dc_pick = QComboBox()
        self.dc_pick.setLayoutDirection(Qt.LeftToRight)
        self.dc.setEnabled(False)
        self.dc_pick.setEnabled(False)
        v.addWidget(self.dc)
        self.pick_note = _note("الصورة المعتمدة للمقارنة (تظهر بعد الفحص):")
        v.addWidget(self.pick_note)
        v.addWidget(self.dc_pick)

        v.addWidget(_head("الصور المتاحة · Available images"))
        self.b_check = QPushButton("افحص الصور · Check images")
        self.b_check.clicked.connect(self.check_images)
        v.addWidget(self.b_check)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["الفترة", "التاريخ", "الغيوم ٪", "تغطية ٪"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)     # the date must be readable
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(150)
        v.addWidget(self.table)
        self.check_note = _note("الغيوم هي نسبة المشهد كله، لا منطقتك وحدها.")
        v.addWidget(self.check_note)

        v.addWidget(_head("التصريف (اختياري) · Discharge"))
        self.q_release, self.q_syria = QSpinBox(), QSpinBox()
        for label, w in (("إطلاق سد حديثة", self.q_release), ("الوارد من سوريا", self.q_syria)):
            w.setRange(0, 100000)
            w.setSingleStep(50)
            w.setSuffix(" m³/s")
            w.setSpecialValueText("—")
            w.setLayoutDirection(Qt.LeftToRight)
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            row.addWidget(w, 1)
            v.addLayout(row)
        self.q_date = _date_edit(self.d0.date())
        row = QHBoxLayout()
        row.addWidget(QLabel("تاريخ الرقم"))
        row.addWidget(self.q_date, 1)
        v.addLayout(row)
        self.q_source = QLineEdit()
        self.q_source.setPlaceholderText("مصدر الرقم (دائرة أو محطة)")
        v.addWidget(self.q_source)
        v.addWidget(_note("يُكتب في التقرير وفي سجل discharge_log.csv بمجلد النتائج. الأداة لا تحسب منه شيئاً."))

        self.asset_ids = []
        self.b_assets = QPushButton("طبقات المديرية (اختياري) · Own layers")
        self.b_assets.clicked.connect(self._pick_assets)
        v.addWidget(self.b_assets)
        v.addWidget(_note("مضخات وسداد وطرق وجسور من مشروعك، ليُعطى الغمر القريب منها أولوية عالية."))

        v.addWidget(_head("مجلد الحفظ · Folder"))
        row = QHBoxLayout()
        self.folder = QLineEdit(default_output_dir())
        self.folder.setLayoutDirection(Qt.LeftToRight)
        b = QPushButton("…")
        b.setMaximumWidth(32)
        b.clicked.connect(self._browse)
        row.addWidget(self.folder, 1)
        row.addWidget(b)
        v.addLayout(row)
        b = QPushButton("خيارات متقدمة · Advanced")
        b.setFlat(True)
        b.clicked.connect(lambda: self.open_advanced())
        v.addWidget(b)

        v.addWidget(_head("كاش الصور · Image cache"))
        self.cache_note = _note("")
        v.addWidget(self.cache_note)
        self.b_clear = QPushButton("امسح كاش الصور · Clear cache")
        self.b_clear.clicked.connect(self.clear_cache)
        v.addWidget(self.b_clear)
        self.b_more.toggled.connect(lambda on: self._show_cache() if on else None)   # measured only when looked at

        # ---------------- results tab
        results = QWidget()
        results.setLayoutDirection(Qt.RightToLeft)
        r = QVBoxLayout(results)
        self.result = QLabel("لا توجد نتيجة بعد. شغّل التحليل من تبويب التشغيل.")
        self.result.setWordWrap(True)
        self.result.setStyleSheet("font-weight:bold;")
        r.addWidget(self.result)

        def button(text, action, enabled=False):
            x = QPushButton(text)
            x.setEnabled(enabled)
            x.clicked.connect(action)
            return x

        r.addWidget(_head("راجع أولاً · Check first"))
        self.b_review = button("راجع النتيجة وصحّحها · Review", lambda: self.open_review(self.results.get(F.O_RUN)))
        r.addWidget(self.b_review)
        self.b_confirm = button("أكّد الرادار بالبصري · Confirm", self.confirm_radar)
        self.b_confirm.setToolTip("يقارن نتيجة الرادار بأول صورة صافية بعد تاريخها. جرّبه بعد أيام إن لم تتوفر صورة.")
        self.b_confirm.setVisible(False)              # only a radar result has something to confirm
        r.addWidget(self.b_confirm)
        r.addWidget(_head("التقرير · Report"))
        self.b_pdf = button("التقرير PDF", lambda: self._open(self.results.get(F.O_PDF)))
        r.addWidget(self.b_pdf)

        self.b_more_results, more = _foldable()
        r.addWidget(self.b_more_results)
        r.addWidget(more)
        m = more.layout()
        m.addWidget(_head("للمدير والفرق · Manager and field"))
        self.b_brief = button("موقف المدير · Brief", lambda: self._open(self._report_file("موقف_المدير.html")))
        self.b_kml = button("ملف الفرق · KML", self._open_kml)
        m.addWidget(self.b_brief)
        m.addWidget(self.b_kml)
        m.addWidget(_head("الخرائط والملفات · Maps and files"))
        self.b_dash = button("الداشبورد · Dashboard", lambda: self._open(self._dashboard()))
        self.b_map = button("طباعة خريطة A3 / A4 · Print map", self._print_map)
        m.addWidget(self.b_dash)
        m.addWidget(self.b_map)
        self.b_dir = button("مجلد النتائج · Folder", lambda: self._open(self.results.get(F.O_RUN)))
        self.b_priority = button("أعد حساب الأولوية · Re-rank", self.recompute_priority)
        m.addWidget(self.b_dir)
        m.addWidget(self.b_priority)
        r.addStretch(1)

        help_page = QTextBrowser()
        help_page.setHtml(HELP)

        # ---------------- bottom bar: always in view
        bottom = QWidget()
        bottom.setLayoutDirection(Qt.RightToLeft)
        f = QVBoxLayout(bottom)
        f.setContentsMargins(8, 4, 8, 6)
        self.b_run = QPushButton("شغّل التحليل · Run")
        self.b_run.setStyleSheet("font-weight:bold; padding:7px;")
        self.b_run.clicked.connect(self.run_analysis)
        self.b_cancel = QPushButton("إلغاء · Cancel")
        self.b_cancel.setEnabled(False)
        self.b_cancel.clicked.connect(self.cancel)
        row = QHBoxLayout()
        row.addWidget(self.b_run, 1)
        row.addWidget(self.b_cancel)
        f.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setMaximumHeight(16)
        f.addWidget(self.bar)
        self.status = _note()
        f.addWidget(self.status)

        def scrolled(page):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            area.setLayoutDirection(Qt.RightToLeft)
            area.setWidget(page)
            return area

        self.tabs = QTabWidget()
        self.tabs.setLayoutDirection(Qt.RightToLeft)
        self.tabs.addTab(scrolled(body), "التشغيل")
        self.tabs.addTab(scrolled(results), "النتائج")
        self.tabs.addTab(help_page, "مساعدة")

        whole = QWidget()
        w = QVBoxLayout(whole)
        w.setContentsMargins(0, 0, 0, 0)
        w.setSpacing(0)
        w.addWidget(_header())
        w.addWidget(self.tabs, 1)
        w.addWidget(bottom)
        self.setWidget(whole)
        # wide enough for the buttons with the font of this computer, so nothing is cut, also with «المزيد» open
        folds = (self.more, more)
        for box in folds:
            box.setVisible(True)
        self.setMinimumWidth(min(max(360, max(body.minimumSizeHint().width(), results.minimumSizeHint().width()) + 34), 560))
        for box in folds:
            box.setVisible(False)

    # ------------------------------------------------------------ the river line
    def _river(self):
        """The bundled route in UTM metres (loaded once, never added to the project)."""
        if self._route is None:
            layer = QgsVectorLayer(str(engine_root() / "data" / "euphrates_iraq_route.gpkg") + "|layername=river_route", "route", "ogr")
            g = QgsGeometry(next(layer.getFeatures()).geometry())
            g.transform(QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem(UTM), QgsProject.instance()))
            if g.isMultipart():
                g = QgsGeometry.fromPolylineXY(g.asMultiPolyline()[0])
            self._route = g
        return self._route

    def _tr(self, a, b):
        return QgsCoordinateTransform(QgsCoordinateReferenceSystem(a), b if isinstance(b, QgsCoordinateReferenceSystem)
                                      else QgsCoordinateReferenceSystem(b), QgsProject.instance())

    def _canvas_crs(self):
        return self.canvas.mapSettings().destinationCrs()

    def _chain(self, lonlat):
        p = self._tr(LL, UTM).transform(QgsPointXY(*lonlat))
        return self._river().lineLocatePoint(QgsGeometry.fromPointXY(p))

    def set_point(self, which, map_point):
        """Snap a clicked point (map coordinates) to the river. Returns False when it is too far."""
        utm = self._tr(self._canvas_crs().authid(), UTM).transform(map_point)
        g = QgsGeometry.fromPointXY(utm)
        near = self._river().nearestPoint(g)
        dist = near.distance(g)
        if dist > FAR_M:
            self.area_note.setText(f"النقطة تبعد {dist / 1000:.1f} كم عن النهر. انقر أقرب إلى الفرات.")
            return False
        ll = self._tr(UTM, LL).transform(near.asPoint())
        self.rect_wkt = None
        self.rect_band.reset(QgsWkbTypes.PolygonGeometry)
        setattr(self, "start_pt" if which == "start" else "end_pt", (ll.x(), ll.y()))
        self._draw_points()
        self._forget_check()
        return True

    def _draw_points(self):
        for m in self.markers:
            self.canvas.scene().removeItem(m)
        self.markers = []
        self.line_band.reset(QgsWkbTypes.LineGeometry)
        to_map = self._tr(LL, self._canvas_crs())
        for pt, color in ((self.start_pt, "#16a34a"), (self.end_pt, "#dc2626")):
            if pt:
                m = QgsVertexMarker(self.canvas)
                m.setCenter(to_map.transform(QgsPointXY(*pt)))
                m.setColor(QColor(color))
                m.setIconType(QgsVertexMarker.ICON_CIRCLE)
                m.setIconSize(14)
                m.setPenWidth(4)
                self.markers.append(m)
        if self.start_pt and self.end_pt:
            a, b = sorted((self._chain(self.start_pt), self._chain(self.end_pt)))
            part = self._river().constGet().curveSubstring(a, b)
            line = QgsGeometry(part)
            line.transform(self._tr(UTM, self._canvas_crs()))
            self.line_band.setToGeometry(line, None)
            self.area_note.setText(f"المقطع المحدد: {(b - a) / 1000:.0f} كم تقريباً." +
                                   (" المقطع طويل، سيأخذ وقتاً أطول." if b - a > 40000 else ""))
        else:
            self.area_note.setText("تم تحديد نقطة. حدّد النقطة الثانية على النهر.")

    def set_rect(self, rect):
        """rect: QgsRectangle in map coordinates."""
        g = QgsGeometry.fromRect(rect)
        self.rect_band.setToGeometry(g, None)
        g2 = QgsGeometry(g)
        g2.transform(self._tr(self._canvas_crs().authid(), LL))
        self.rect_wkt = g2.asWkt()
        self.start_pt = self.end_pt = None
        for m in self.markers:
            self.canvas.scene().removeItem(m)
        self.markers = []
        self.line_band.reset(QgsWkbTypes.LineGeometry)
        u = QgsGeometry(g2)
        u.transform(self._tr(LL, UTM))
        inside = self._river().intersection(u)
        if inside.isEmpty():
            self.area_note.setText("المستطيل لا يحوي النهر. ارسمه فوق الفرات.")
        else:
            self.area_note.setText(f"المستطيل يقطع {inside.length() / 1000:.0f} كم من النهر تقريباً. يُحلَّل على قطاعات كاملة طولها 10 كم.")
        self._forget_check()

    def clear_area(self):
        self.start_pt = self.end_pt = self.rect_wkt = None
        for m in self.markers:
            self.canvas.scene().removeItem(m)
        self.markers = []
        self.line_band.reset(QgsWkbTypes.LineGeometry)
        self.rect_band.reset(QgsWkbTypes.PolygonGeometry)
        self.area_note.setText("اضغط «نقطة أولى» ثم انقر على النهر.")
        self._forget_check()

    def has_area(self):
        return bool(self.rect_wkt or (self.start_pt and self.end_pt))

    def _pick_point(self, which):
        self.tool = QgsMapToolEmitPoint(self.canvas)

        def clicked(point, button, which=which):
            if self.set_point(which, point):
                self.canvas.unsetMapTool(self.tool)
        self.tool.canvasClicked.connect(clicked)
        self.canvas.setMapTool(self.tool)
        self.area_note.setText("انقر الآن على النهر في الخريطة.")

    def _pick_rect(self):
        self.tool = QgsMapToolExtent(self.canvas)

        def drawn(rect):
            if not rect.isEmpty():
                self.set_rect(rect)
                self.canvas.unsetMapTool(self.tool)
        self.tool.extentChanged.connect(drawn)
        self.canvas.setMapTool(self.tool)
        self.area_note.setText("اسحب بالفأرة على الخريطة لرسم مستطيل فوق النهر.")

    def _add_map(self):
        from .river_layer import add_bundled_layers, build_start_project
        if not QgsProject.instance().mapLayers():
            ext = build_start_project()
            if ext is not None:
                self.canvas.setExtent(ext)
        else:
            add_bundled_layers()
        self.canvas.refresh()

    # ------------------------------------------------------------ dates
    def _week_changed(self, d):
        self.d1.setDate(d.addDays(6))
        self._forget_check()

    def radar(self):
        return self.r_s1.isChecked()

    def _sensor_changed(self, radar):
        self.sensor_note.setText("الرادار يرى خلال الغيوم، لكنه قد يحسب الأرض الملساء ماءً. يُقارَن بصور من المدار نفسه؛ "
                                 "والأفضل «تاريخ معين» (من «المزيد») قريب قبل الغمر، وتُؤخذ معه الصورتان اللتان قبله." if radar else "")
        self.table.setHorizontalHeaderLabels(["الفترة", "التاريخ", "المدار" if radar else "الغيوم ٪", "تغطية ٪"])
        self._forget_check()

    def _compare_changed(self, chosen):
        self.dc.setEnabled(chosen)
        self.dc_pick.setEnabled(chosen)
        self._compare_text()
        self._forget_check()

    def _compare_text(self):
        self.compare_line.setText("المقارنة: مع تاريخ تختاره." if self.r_date.isChecked() else "المقارنة: مع المرجع الثابت (آب 2026).")

    def _forget_check(self):
        self.table.setRowCount(0)
        self.dc_pick.clear()
        self.check_note.setText(self._cloud_note())

    def _cloud_note(self):
        return "الرادار لا تحجبه الغيوم. المدار رقم زاوية التصوير." if self.radar() else "الغيوم هي نسبة المشهد كله، لا منطقتك وحدها."

    @staticmethod
    def _iso(d):
        return d.toString("yyyy-MM-dd")

    def _problem(self):
        """Why the choices cannot be used yet, or None."""
        if not self.has_area():
            return "حدّد المنطقة أولاً: نقطتين على النهر، أو مستطيلاً فوقه."
        days = self.d0.date().daysTo(self.d1.date()) + 1
        if days < 1:
            return "تاريخ البداية بعد تاريخ النهاية."
        if days > MAX_EVENT_DAYS:
            return f"مدة الغمر أطول من {MAX_EVENT_DAYS} يوماً. قصّرها."
        return None

    def _requirements_ok(self):
        from . import engine_loader
        if getattr(engine_loader, "_READY", False):
            return True
        from .requirements_dialog import ensure_requirements
        if not ensure_requirements(self.iface.mainWindow()):
            return False
        engine_loader._READY = True
        return True

    # ------------------------------------------------------------ check the images
    def check_request(self):
        req = {"check": True, "config": {"buffer_m": 1000.0, "event": [self._iso(self.d0.date()), self._iso(self.d1.date())],
                                         "sensor": "s1" if self.radar() else "s2"},
               "windows": {"event": [self._iso(self.d0.date()), self._iso(self.d1.date())]}, "river": None, "scope": {"mode": "whole"}}
        if self.r_date.isChecked():
            c = self.dc.date()
            req["windows"]["compare"] = [self._iso(c.addDays(-COMPARE_DAYS)), self._iso(c.addDays(COMPARE_DAYS))]
        if self.rect_wkt:
            req["scope"] = {"mode": "from_aoi", "aoi_wkt": self.rect_wkt}
        else:
            a, b = sorted((self.start_pt, self.end_pt), key=self._chain)
            req["river"] = {"path": str(engine_root() / "data" / "euphrates_osm.gpkg"), "layer": None, "network": True,
                            "start": list(a), "end": list(b)}
        return req

    def check_images(self):
        problem = self._problem()
        if problem:
            self.check_note.setText(problem)
            return
        if self.proc is not None or not self._requirements_ok():
            return
        self._forget_check()
        req_file = Path(tempfile.mkdtemp(prefix="efm_check_")) / "check.json"
        req_file.write_text(json.dumps(self.check_request()), encoding="utf-8")
        try:
            root = engine_root()
            env = QProcessEnvironment()
            for k, val in subprocess_env(root).items():
                env.insert(k, val)
            self.proc = QProcess(self)
            self.proc.setProcessEnvironment(env)
            self.proc.setWorkingDirectory(str(root))
            self.proc.finished.connect(self._checked)
            self.proc.errorOccurred.connect(self._check_failed_to_start)
            self.b_check.setEnabled(False)
            self.check_note.setText("يبحث عن الصور… (يحتاج إنترنت)")
            self.proc.start(str(python_executable()), ["-m", "engine.run_cli", str(req_file)])
        except Exception as e:
            self.proc = None
            self.b_check.setEnabled(True)
            self.check_note.setText(f"تعذر تشغيل الفحص: {e}")

    def _check_failed_to_start(self, error):
        if error == QProcess.FailedToStart:
            self.proc = None
            self.b_check.setEnabled(True)
            self.check_note.setText("تعذر تشغيل محرك الفحص.")

    def _checked(self, *_):
        out = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        err = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        self.proc = None
        self.b_check.setEnabled(True)
        msg = None
        for line in out.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") in ("result", "error"):
                msg = m
        if msg is None or msg["type"] == "error":
            detail = msg["message"] if msg else err[-300:]
            self.check_note.setText("فشل الفحص. تأكد من الإنترنت.\n" + detail)
            return
        self.show_dates(msg["dates"])

    def show_dates(self, dates):
        rows = [("الغمر", r) for r in dates.get("event", [])] + [("المقارنة", r) for r in dates.get("compare", [])]
        cloud = lambda r: r.get("cloud_pct") or 0.0          # radar passes have no cloud figure
        self.table.setRowCount(len(rows))
        for i, (period, r) in enumerate(rows):
            third = str(r.get("orbit", "")) if r.get("cloud_pct") is None else f"{r['cloud_pct']:.0f}"
            for j, text in enumerate((period, r["date"], third, f"{r['cover_pct']:.0f}")):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignCenter)
                if cloud(r) > CLOUDY:
                    it.setForeground(QColor("#b91c1c"))
                self.table.setItem(i, j, it)
        notes = []
        ev = dates.get("event", [])
        if not ev:
            notes.append("لا توجد صور في أسبوع الغمر. وسّع المدة أو غيّرها.")
        elif self.radar():
            notes.append(f"أسبوع الغمر: {len(ev)} مرور رادار.")
        elif min(cloud(r) for r in ev) > CLOUDY:
            notes.append("كل صور أسبوع الغمر غائمة كثيراً. النتيجة قد تكون ناقصة؛ جرّب مدة أطول.")
        else:
            best = min(ev, key=lambda r: (cloud(r), -r["cover_pct"]))
            notes.append(f"أسبوع الغمر: {len(ev)} تاريخ، أوضحها {best['date']}.")
        if self.r_date.isChecked():
            cmp_ = dates.get("compare", [])
            chosen = self.dc.date()
            for r in cmp_:
                what = f"orbit {r.get('orbit')}" if self.radar() else f"cloud {r['cloud_pct']:.0f}%"
                self.dc_pick.addItem(f"{r['date']}   ·   {what}", r["date"])
            if cmp_:
                clear = [r for r in cmp_ if cloud(r) <= 20 and r["cover_pct"] >= 95] or [min(cmp_, key=cloud)]
                pick = min(clear, key=lambda r: abs(chosen.daysTo(QDate.fromString(r["date"], "yyyy-MM-dd"))))
                self.dc_pick.setCurrentIndex(self.dc_pick.findData(pick["date"]))
            else:
                notes.append("لا توجد صور قرب تاريخ المقارنة. غيّر التاريخ.")
        notes.append(self._cloud_note())
        self.check_note.setText("\n".join(notes))

    # ------------------------------------------------------------ run
    def parameters(self):
        def day(d):
            return QDateTime(d, QTime(0, 0))
        p = {F.E0: day(self.d0.date()), F.E1: day(self.d1.date()), F.OUT: self.folder.text().strip() or default_output_dir(),
             F.SENSOR: 1 if self.radar() else 0}
        if self.q_release.value() or self.q_syria.value():
            if self.q_release.value():
                p[F.RELEASE] = float(self.q_release.value())
            if self.q_syria.value():
                p[F.SYRIA] = float(self.q_syria.value())
            p[F.FLOWDATE] = self._iso(self.q_date.date())
            p[F.FLOWSRC] = self.q_source.text().strip()
        if self._assets():
            p[F.ASSETS] = [l.id() for l in self._assets()]
        if self.rect_wkt:
            r = QgsGeometry.fromWkt(self.rect_wkt).boundingBox()
            p[F.MODE] = 1
            p[F.AOI_EXT] = f"{r.xMinimum()},{r.xMaximum()},{r.yMinimum()},{r.yMaximum()} [{LL}]"
        else:
            a, b = sorted((self.start_pt, self.end_pt), key=self._chain)      # upstream first, whatever the click order
            p[F.MODE] = 0
            p[F.START] = f"{a[0]},{a[1]} [{LL}]"
            p[F.END] = f"{b[0]},{b[1]} [{LL}]"
        if self.r_date.isChecked():
            d = QDate.fromString(self.dc_pick.currentData(), "yyyy-MM-dd")
            p[F.BASESRC], p[F.B0], p[F.B1] = 2, day(d), day(d)
        else:
            p[F.BASESRC] = 0
        return p

    def run_analysis(self):
        problem = self._problem()
        if not problem and self.r_date.isChecked() and not self.dc_pick.currentData():
            problem = "اضغط «افحص الصور» أولاً واختر صورة المقارنة."
            self.b_more.setChecked(True)                 # the button lives there
        if problem:
            self.status.setText(problem)
            return
        if self.task is not None:
            return
        alg = QgsApplication.processingRegistry().createAlgorithmById(ALG_ID)
        context = QgsProcessingContext()
        context.setProject(QgsProject.instance())
        params = self.parameters()
        for d in alg.parameterDefinitions():
            if d.name() not in params and not d.isDestination():
                params[d.name()] = d.defaultValue()
        ok, why = alg.checkParameterValues(params, context)
        if not ok:
            self.status.setText(why)
            return
        fb = _Feedback()
        fb.said.connect(self.status.setText)
        fb.failed.connect(self._failed)
        self.results, self._error = {}, ""
        self.result.clear()
        self.bar.setValue(0)
        self._busy(True)
        self._alg, self._context, self._fb, self._params = alg, context, fb, params
        self.task = QgsProcessingAlgRunnerTask(alg, params, context, fb)
        self.task.progressChanged.connect(lambda p: self.bar.setValue(int(p)))
        self.task.executed.connect(self._done)
        QgsApplication.taskManager().addTask(self.task)

    # ------------------------------------------------------------ image cache
    def _cache_folder(self):
        return engine_module("paths").cache_dir()

    def _show_cache(self, said=""):
        try:
            storage, folder = engine_module("storage"), self._cache_folder()
            size, count = storage.cache_size(folder)
            text = f"الصور المنزّلة: {storage.human(size)} ({count} ملف)\n\u2066{folder}\u2069"
            self.b_clear.setEnabled(count > 0 and self.task is None and self.proc is None)
        except Exception as e:
            text = f"تعذر قياس الكاش: {e}"
        self.cache_note.setText(said + ("\n" if said else "") + text)

    def _ask_clear(self, size_text):
        box = QMessageBox(self.iface.mainWindow())
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("مسح كاش الصور")
        box.setText(f"سيُمسح {size_text} من الصور المنزّلة على هذا الحاسوب.\nالنتائج والتقارير لا تتأثر، "
                    "لكن التشغيل القادم قد ينزّل الصور من جديد.\n\nهل تريد المسح؟")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        box.button(QMessageBox.Yes).setText("نعم، امسح")
        box.button(QMessageBox.No).setText("لا")
        return box.exec_() == QMessageBox.Yes

    def clear_cache(self):
        if self.task is not None or self.proc is not None:
            self.cache_note.setText("انتظر حتى ينتهي العمل الجاري.")
            return
        storage, folder = engine_module("storage"), self._cache_folder()
        size, count = storage.cache_size(folder)
        if not count or not self._ask_clear(storage.human(size)):
            return
        freed, removed, kept = storage.clear_cache(folder)
        said = f"مُسح {storage.human(freed)}."
        if kept:
            said += f" بقي {kept} ملفاً مفتوحاً في برنامج آخر."
        self._show_cache(said)

    def _busy(self, on):
        self.b_clear.setEnabled(not on)
        self.b_run.setEnabled(not on)
        self.b_check.setEnabled(not on)
        self.b_cancel.setEnabled(on)
        if on:
            self.b_pdf.setEnabled(False)
            self.b_dir.setEnabled(False)
            self.b_dash.setEnabled(False)
            self.b_map.setEnabled(False)
            self.b_review.setEnabled(False)
            self.b_priority.setEnabled(False)
            self.b_confirm.setEnabled(False)
            self.b_brief.setEnabled(False)
            self.b_kml.setEnabled(False)

    def _failed(self, text):
        self._error = text

    def cancel(self):
        if self.task is not None:
            self.status.setText("يُلغى…")
            self.task.cancel()
        elif self.proc is not None and self.b_cancel.isEnabled():     # the optical comparison
            self.status.setText("يُلغى…")
            self.proc.kill()

    def _done(self, successful, results):
        self.task = None
        self._busy(False)
        if not successful or not results or F.O_KM2 not in results:
            self.status.setText(self._error or "لم يكتمل التشغيل (أُلغي أو تعذر). التفاصيل في سجل QGIS.")
            return
        self.results = dict(results)
        try:
            from processing.gui.Postprocessing import handleAlgorithmResults
            handleAlgorithmResults(self._alg, self._context, self._fb)          # loads the result layers
        except Exception as e:
            self.status.setText(f"النتائج محفوظة لكن تعذر إضافتها للخريطة: {e}")
        self.bar.setValue(100)
        self.status.setText("اكتمل.")
        self._radar_result = self._params.get(F.SENSOR) == 1
        self.result.setText(self.result_text(results, self._radar_result))
        self.b_confirm.setVisible(self._radar_result)
        self.b_confirm.setEnabled(self._radar_result and bool(results.get(F.O_RUN)))
        self.tabs.setCurrentIndex(1)                     # to the outputs
        self.b_pdf.setEnabled(bool(results.get(F.O_PDF)))
        self.b_dir.setEnabled(bool(results.get(F.O_RUN)))
        self.b_dash.setEnabled(self._dashboard() is not None)
        self.b_map.setEnabled(bool(results.get(F.O_RUN)))
        self.b_review.setEnabled(bool(results.get(F.O_RUN)) and self.open_review is not None)
        self.b_priority.setEnabled(bool(results.get(F.O_RUN)))
        self.b_brief.setEnabled(self._report_file("موقف_المدير.html") is not None)
        self.b_kml.setEnabled(self._report_file("مواقع_الغمر.kml") is not None)

    def _report_file(self, name):
        run = self.results.get(F.O_RUN)
        path = Path(run) / "report" / name if run else None
        return str(path) if path and path.exists() else None

    def _open_kml(self):
        path = self._report_file("مواقع_الغمر.kml")
        if path and not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.status.setText("لا يوجد برنامج يفتح KML على هذا الحاسوب. أرسل الملف للموبايل:\n" + path)

    # ------------------------------------------------------------ own layers and priority
    def _assets(self):
        layers = [QgsProject.instance().mapLayer(i) for i in self.asset_ids]
        return [l for l in layers if l is not None]

    def _pick_assets(self):
        from .own_layers import LayersDialog
        dialog = LayersDialog(self.iface.mainWindow(), self.asset_ids)
        if dialog.exec_() == dialog.Accepted:
            self.set_assets(dialog.chosen())

    def set_assets(self, ids):
        self.asset_ids = list(ids)
        n = len(self._assets())
        self.b_assets.setText(f"طبقات المديرية: {n} مختارة" if n else "طبقات المديرية (اختياري) · Own layers")

    def recompute_priority(self):
        """Rank the places of the current result again with the chosen layers, without repeating the analysis."""
        run_dir = self.results.get(F.O_RUN)
        if not run_dir or self.proc is not None or self.task is not None:
            return
        from .own_layers import export
        try:
            folder = Path(tempfile.mkdtemp(prefix="efm_rank_"))
            req = {"priority": str(run_dir), "assets": export(self._assets(), folder)}
            req_file = folder / "priority.json"
            req_file.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
            self._start_after_run(req_file, "يعيد حساب الأولوية…")
        except Exception as e:
            self.proc = None
            self._rank_done(f"تعذر حساب الأولوية: {e}")

    def confirm_radar(self):
        """Compare the current radar result with the first clear optical pictures after its date."""
        run_dir = self.results.get(F.O_RUN)
        if not run_dir or self.proc is not None or self.task is not None:
            return
        try:
            req_file = Path(tempfile.mkdtemp(prefix="efm_confirm_")) / "confirm.json"
            req_file.write_text(json.dumps({"confirm": str(run_dir)}, ensure_ascii=False), encoding="utf-8")
            self._start_after_run(req_file, "يقارن بالصور البصرية… قد ينزّل صوراً.")
            self.b_cancel.setEnabled(True)
        except Exception as e:
            self.proc = None
            self._rank_done(f"تعذرت المقارنة: {e}")

    def _start_after_run(self, req_file, message):
        root = engine_root()
        env = QProcessEnvironment()
        for k, val in subprocess_env(root).items():
            env.insert(k, val)
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(root))
        self._output = b""
        self.proc.readyReadStandardOutput.connect(self._progress_line)
        self.proc.finished.connect(self._ranked)
        self.proc.errorOccurred.connect(self._rank_failed_to_start)
        self.b_priority.setEnabled(False)
        self.b_confirm.setEnabled(False)
        self.b_run.setEnabled(False)
        self.b_check.setEnabled(False)
        self.status.setText(message)
        self.proc.start(str(python_executable()), ["-m", "engine.run_cli", str(req_file)])

    def _progress_line(self):
        if self.proc is None:
            return
        chunk = bytes(self.proc.readAllStandardOutput())
        self._output += chunk
        for line in chunk.decode("utf-8", "replace").splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") == "progress":
                self.status.setText(m.get("message", ""))

    def _rank_done(self, text):
        self.b_priority.setEnabled(True)
        self.b_confirm.setEnabled(self._radar_result)
        self.b_cancel.setEnabled(False)
        self.b_run.setEnabled(True)
        self.b_check.setEnabled(True)
        self.status.setText(text)

    def _rank_failed_to_start(self, error):
        if error == QProcess.FailedToStart:
            self.proc = None
            self._rank_done("تعذر تشغيل المحرك.")

    def _ranked(self, *_):
        out = (getattr(self, "_output", b"") + bytes(self.proc.readAllStandardOutput())).decode("utf-8", "replace")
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
            self._rank_done("لم يكتمل.\n" + (msg["message"] if msg else err[-300:]))
            return
        c = msg["counts"]
        text = f"الأولوية: {c['high']} عالية، {c['medium']} متوسطة، {c['low']} منخفضة."
        checked = self._comparison(msg["run_dir"])
        if checked:
            text = checked + "\n" + text
            self.result.setText(self.result_text(self.results, self._radar_result))
        try:                                        # the PDF is made here, from the updated summary
            from . import report_layout
            run_dir = Path(msg["run_dir"])
            if msg["approved"]:
                report_layout.add_and_export(QgsProject.instance(), run_dir / "review", msg["summary"], stem="تقرير_الغمر_المعتمد")
            else:
                pdf = report_layout.add_and_export(QgsProject.instance(), run_dir, msg["summary"])["pdf"]
                if not pdf:
                    text += "\nلم يُحدَّث ملف PDF. أغلقه إن كان مفتوحاً ثم أعد المحاولة."
        except Exception as e:
            text += f"\nلم يُحدَّث ملف PDF: {e}"
        self._rank_done(text)

    def _print_map(self):
        from . import map_print
        map_print.print_from_qgis(self.iface, self.results.get(F.O_RUN))

    def _dashboard(self):
        """The run's dashboard page, when the engine wrote one."""
        run = self.results.get(F.O_RUN)
        page = Path(run) / "report" / "dashboard.html" if run else None
        return str(page) if page and page.exists() else None

    @staticmethod
    def _comparison(run_dir):
        """The engine's sentence on how a radar result compares with the optical pictures, if it was made."""
        try:
            return json.loads((Path(run_dir) / "report" / "confirm.json").read_text(encoding="utf-8"))["text"]
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    @staticmethod
    def result_text(results, radar=False):
        text = f"المساحة المغمورة حديثاً: {results[F.O_KM2]:.3f} كم² ({results[F.O_DUNAM]:.0f} دونم)"
        try:
            with open(results[F.O_CSV], encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            sections = [r for r in rows if r["segment_id"] != "CORRIDOR"]
            missed = [r for r in sections if r.get("status") != "ok"]
            if missed:          # they are left out of the totals, so say it plainly
                km = sum(float(r["actual_length_km"]) for r in missed)
                what = "صورة رادار" if radar else "صورة صافية"
                text += f"\nتنبيه: {len(missed)} من {len(sections)} قطاعات ({km:.0f} كم) ما بيها {what}، وهي خارج الحساب."
            total = next(r for r in rows if r["segment_id"] == "CORRIDOR")
            seen = float(total["valid_coverage_pct_filled"])
            text += f"\nالرصد الواضح للقطاعات المحسوبة: {seen:.1f}٪"
            if seen < 99.5:
                text += " (الرقم حد أدنى، جزء من المنطقة ما انشاف)"
        except Exception:
            pass
        if radar:
            checked = InundationPanel._comparison(results.get(F.O_RUN))
            text += "\n" + (checked or "نتيجة رادار: راجع البقع قبل اعتمادها (الأرض الملساء قد تظهر ماءً).")
        return text + "\nتقدير من الصور، غير متحقق ميدانياً."

    # ------------------------------------------------------------ misc
    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "مجلد حفظ النتائج", self.folder.text())
        if d:
            self.folder.setText(d)

    @staticmethod
    def _open(path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def cleanup(self):
        self.cancel()
        if self.proc is not None:
            self.proc.kill()
        if self.tool is not None:
            self.canvas.unsetMapTool(self.tool)
        for item in self.markers + [self.line_band, self.rect_band]:
            self.canvas.scene().removeItem(item)
        self.markers = []
