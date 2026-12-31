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
from qgis.PyQt.QtWidgets import (QAbstractItemView, QButtonGroup, QDockWidget, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                                 QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QTableWidget, QTableWidgetItem,
                                 QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from .activity import Activity
from .algorithm import MAX_EVENT_DAYS, FloodChangeAlgorithm as F, default_output_dir
from .engine_loader import engine_module, engine_root, python_executable, subprocess_env
from .widgets import DateBox, ListBox, NumberBox
from .i18n import T, direction, language, pick, set_language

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
    told = pyqtSignal(object)                # stage, section and image counts from the engine

    def state(self, message):
        self.told.emit(message)

    def pushWarning(self, warning):
        self.said.emit("WARNING: " + warning)
        super().pushWarning(warning)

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


HELP_AR = """<div dir="rtl" align="right">
<h3>الخطوات</h3>
<p>1. <b>المنطقة:</b> نقطتان على النهر، أو مستطيل فوقه.</p>
<p>2. <b>أسبوع الغمر</b> ونوع الصور: بصرية، أو رادار للأيام الغائمة.</p>
<p>3. <b>شغّل التحليل</b>. المقارنة مع مرجع آب المخزّن.</p>
<p><b>المزيد:</b> المقارنة مع تاريخ تختاره (اضغط «افحص الصور» أولاً)، والتصريف، وطبقات المديرية، ومجلد الحفظ، وكاش الصور.</p>
<p>التقرير والداشبورد يُفتحان بلغة الشاشة؛ موقف المدير وملف الفرق والخرائط المطبوعة عربية.</p>
<h3>بعد التشغيل (تبويب النتائج)</h3>
<p><b>راجع النتيجة</b> أولاً واحذف البقع الغلط، ثم اعتمدها. بعدها التقرير. موقف المدير وملف الفرق والخرائط تحت «المزيد».</p>
<p>النتيجة تقدير من صور الأقمار، غير متحقق ميدانياً.</p>
</div>"""

HELP_EN = """<div dir="ltr">
<h3>Steps</h3>
<p>1. <b>Area:</b> two points on the river, or a rectangle drawn over it.</p>
<p>2. <b>Inundation week</b> and images: optical, or radar for cloudy days.</p>
<p>3. <b>Run</b>. The result is compared with the stored August water.</p>
<p><b>More:</b> compare with a date you choose (press "Check images" first), discharge, your own layers, the folder and the image cache.</p>
<h3>After the run (Results tab)</h3>
<p><b>Review the result</b> first, remove wrong patches and approve. Then the report. The manager brief, field file and maps are under "More".</p>
<p>The report and dashboard open in the language of these screens. The manager brief, field file and printed maps are in Arabic.</p>
<p>The result is an estimate from satellite images, not field-verified.</p>
</div>"""


def _header(switch):
    """The slate title bar with the partners' logos, as on the other Anbar tools."""
    box = QWidget()
    box.setObjectName("efmHeader")
    box.setStyleSheet("#efmHeader{background:#37474F;} #efmHeader QLabel{color:white;background:transparent;}")
    box.setAttribute(Qt.WA_StyledBackground, True)
    v = QVBoxLayout(box)
    v.setContentsMargins(8, 6, 8, 6)
    switch.setStyleSheet("QPushButton{color:white; background:transparent; border:1px solid #94a3b8; border-radius:4px; padding:1px 10px;}")
    top = QHBoxLayout()
    top.addStretch(1)
    top.addWidget(switch)
    v.addLayout(top)
    title = QLabel(T("رصد الغمر على نهر الفرات", "Euphrates Inundation Monitor"))
    title.setStyleSheet("font-weight:bold; font-size:13pt;")
    title.setAlignment(Qt.AlignCenter)
    sub = QLabel(T("Euphrates Inundation Monitor", "رصد الغمر على نهر الفرات"))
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
    w = DateBox(d)
    w.setMaximumDate(QDate.currentDate())        # there are no pictures of the future
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd")
    w.setLayoutDirection(Qt.LeftToRight)
    return w


def _foldable():
    """A «المزيد» button and the box it shows and hides."""
    more, less = T("المزيد ▾", "More ▾"), T("أقل ▴", "Less ▴")
    button, box = QPushButton(more), QWidget()
    button.setCheckable(True)
    button.setFlat(True)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    box.setVisible(False)

    def show(on):
        box.setVisible(on)
        button.setText(less if on else more)

    button.toggled.connect(show)
    return button, box


class InundationPanel(QDockWidget):
    def __init__(self, iface, open_advanced, parent=None, open_review=None, on_language=None):
        super().__init__(T("تحليل الغمر", "Inundation"), parent)
        self.open_review, self.on_language = open_review, on_language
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
        body.setLayoutDirection(direction())
        v = QVBoxLayout(body)

        v.addWidget(_head(T("1. المنطقة", "1. Area")))
        row = QHBoxLayout()
        self.b_start = QPushButton(T("نقطة أولى", "Point 1"))
        self.b_end = QPushButton(T("نقطة ثانية", "Point 2"))
        self.b_start.clicked.connect(lambda: self._pick_point("start"))
        self.b_end.clicked.connect(lambda: self._pick_point("end"))
        row.addWidget(self.b_start)
        row.addWidget(self.b_end)
        v.addLayout(row)
        row = QHBoxLayout()
        b = QPushButton(T("أو ارسم مستطيلاً", "Or draw a rectangle"))
        b.clicked.connect(self._pick_rect)
        row.addWidget(b)
        b = QPushButton(T("امسح", "Clear"))
        b.clicked.connect(self.clear_area)
        row.addWidget(b)
        v.addLayout(row)
        self.area_note = _note(T("اضغط «نقطة أولى» ثم انقر على النهر. النقطة تنسحب إلى خط النهر.", "Press Point 1, then click on the river. The point moves onto the river line."))
        v.addWidget(self.area_note)
        b = QPushButton(T("أضف النهر وصور الأقمار إلى الخريطة", "Add the river and a satellite map"))
        b.clicked.connect(self._add_map)
        v.addWidget(b)

        v.addWidget(_head(T("2. أسبوع الغمر", "2. Inundation week")))
        end = QDate.currentDate().addDays(-2)
        self.d0 = _date_edit(end.addDays(-6))
        self.d1 = _date_edit(end)
        self.d0.dateChanged.connect(self._week_changed)
        self.d1.dateChanged.connect(lambda _: self._forget_check())
        row = QHBoxLayout()
        row.addWidget(QLabel(T("من", "From")))
        row.addWidget(self.d0, 1)
        row.addWidget(QLabel(T("إلى", "To")))
        row.addWidget(self.d1, 1)
        v.addLayout(row)
        v.addWidget(_note(T("الأداة تختار أنظف صورة داخل هذه المدة.", "The tool takes the clearest image inside this period.")))
        self.r_auto = QRadioButton(T("تلقائي: البصري أولاً (مستحسن)", "Automatic: optical first (recommended)"))
        self.r_s2 = QRadioButton(T("صور بصرية (Sentinel-2)", "Optical images (Sentinel-2)"))
        self.r_s1 = QRadioButton(T("رادار للأيام الغائمة (Sentinel-1)", "Radar, for cloudy days (Sentinel-1)"))
        self.r_auto.setChecked(True)
        box = QWidget()                                  # own box: these two radios must not switch the comparison radios
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.addWidget(self.r_auto)
        bv.addWidget(self.r_s2)
        bv.addWidget(self.r_s1)
        v.addWidget(box)
        self.sensor_note = _note("")
        v.addWidget(self.sensor_note)
        for radio in (self.r_auto, self.r_s2, self.r_s1):
            radio.toggled.connect(lambda on: self._sensor_changed() if on else None)

        self.compare_line = _note("")                 # always in view: what the week is compared with
        v.addWidget(self.compare_line)
        self.b_more, self.more = _foldable()
        v.addWidget(self.b_more)
        v.addWidget(self.more)
        v.addStretch(1)
        v = self.more.layout()                        # what follows is optional
        v.addWidget(_head(T("المقارنة مع", "Compare with")))
        self.r_ref = QRadioButton(T("المرجع الثابت (آب 2026)", "Stored reference (August 2026)"))
        self.r_date = QRadioButton(T("تاريخ معين", "A chosen date"))
        # each pair has its own group: without it Qt treats all four radios of the panel as one set and the choices jam
        self.g_sensor, self.g_compare = QButtonGroup(self), QButtonGroup(self)
        for group, pair in ((self.g_sensor, (self.r_auto, self.r_s2, self.r_s1)), (self.g_compare, (self.r_ref, self.r_date))):
            for radio in pair:
                group.addButton(radio)
        self.r_ref.setChecked(True)
        self.r_date.toggled.connect(self._compare_changed)
        self._compare_text()
        v.addWidget(self.r_ref)
        v.addWidget(self.r_date)
        self.dc = _date_edit(end.addDays(-37))
        self.dc.dateChanged.connect(lambda _: self._forget_check())
        self.dc_pick = ListBox()
        self.dc_pick.setLayoutDirection(Qt.LeftToRight)
        self.dc.setEnabled(False)
        self.dc_pick.setEnabled(False)
        v.addWidget(self.dc)
        self.pick_note = _note(T("الصورة المعتمدة للمقارنة (تظهر بعد الفحص):", "Image used for the comparison (after the check):"))
        v.addWidget(self.pick_note)
        v.addWidget(self.dc_pick)

        v.addWidget(_head(T("الصور المتاحة", "Available images")))
        self.b_check = QPushButton(T("افحص الصور", "Check images"))
        self.b_check.clicked.connect(self.check_images)
        v.addWidget(self.b_check)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(self._headers("auto"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)     # the date must be readable
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(150)
        v.addWidget(self.table)
        self.check_note = _note(self._cloud_note_for("auto"))
        v.addWidget(self.check_note)

        v.addWidget(_head(T("التصريف (اختياري)", "Discharge (optional)")))
        self.q_release, self.q_syria = NumberBox(), NumberBox()
        for label, w in ((T("إطلاق سد حديثة", "Haditha release"), self.q_release), (T("الوارد من سوريا", "Inflow from Syria"), self.q_syria)):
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
        row.addWidget(QLabel(T("تاريخ الرقم", "Date of the figure")))
        row.addWidget(self.q_date, 1)
        v.addLayout(row)
        self.q_source = QLineEdit()
        self.q_source.setPlaceholderText(T("مصدر الرقم (دائرة أو محطة)", "Source (office or station)"))
        v.addWidget(self.q_source)
        v.addWidget(_note(T("يُكتب في التقرير وفي سجل discharge_log.csv بمجلد النتائج. الأداة لا تحسب منه شيئاً.", "Written in the report and in discharge_log.csv in the results folder. Nothing is calculated from it.")))

        self.asset_ids_kept = list(getattr(self, "asset_ids", []))
        self.asset_ids = []
        self.b_assets = QPushButton(self._assets_text(0))
        self.b_assets.clicked.connect(self._pick_assets)
        v.addWidget(self.b_assets)
        v.addWidget(_note(T("مضخات وسداد وطرق وجسور من مشروعك، ليُعطى الغمر القريب منها أولوية عالية.", "Pumps, levees, roads and bridges from your project: inundation near them gets high priority.")))

        v.addWidget(_head(T("مجلد الحفظ", "Results folder")))
        row = QHBoxLayout()
        self.folder = QLineEdit(default_output_dir())
        self.folder.setLayoutDirection(Qt.LeftToRight)
        b = QPushButton("…")
        b.setMaximumWidth(32)
        b.clicked.connect(self._browse)
        row.addWidget(self.folder, 1)
        row.addWidget(b)
        v.addLayout(row)
        b = QPushButton(T("خيارات متقدمة", "Advanced options"))
        b.setFlat(True)
        b.clicked.connect(lambda: self.open_advanced())
        v.addWidget(b)

        v.addWidget(_head(T("كاش الصور", "Image cache")))
        self.cache_note = _note("")
        v.addWidget(self.cache_note)
        self.b_clear = QPushButton(T("امسح كاش الصور", "Clear the image cache"))
        self.b_clear.clicked.connect(self.clear_cache)
        v.addWidget(self.b_clear)
        self.b_more.toggled.connect(lambda on: self._show_cache() if on else None)   # measured only when looked at

        # ---------------- results tab
        results = QWidget()
        results.setLayoutDirection(direction())
        r = QVBoxLayout(results)
        self.result = QLabel(T("لا توجد نتيجة بعد. شغّل التحليل من تبويب التشغيل.", "No result yet. Run the analysis on the Run tab."))
        self.result.setWordWrap(True)
        self.result.setStyleSheet("font-weight:bold;")
        r.addWidget(self.result)

        def button(text, action, enabled=False):
            x = QPushButton(text)
            x.setEnabled(enabled)
            x.clicked.connect(action)
            return x

        r.addWidget(_head(T("راجع أولاً", "Check first")))
        self.b_review = button(T("راجع النتيجة وصحّحها", "Review and correct the result"), lambda: self.open_review(self.results.get(F.O_RUN)))
        r.addWidget(self.b_review)
        self.b_confirm = button(T("أكّد الرادار بالبصري", "Confirm radar with optical"), self.confirm_radar)
        self.b_confirm.setToolTip(T("يقارن نتيجة الرادار بأول صورة صافية بعد تاريخها. جرّبه بعد أيام إن لم تتوفر صورة.", "Compares the radar result with the first clear optical image after its date. Try again in a few days if there is none."))
        self.b_confirm.setVisible(False)              # only a radar result has something to confirm
        r.addWidget(self.b_confirm)
        r.addWidget(_head(T("التقرير", "Report")))
        self.b_pdf = button(T("التقرير PDF", "PDF report"), self._open_report)
        r.addWidget(self.b_pdf)

        r.addWidget(_head(T("مشاركة النتيجة", "Share the result")))
        self.b_export = button(T("صدّر النتيجة (ملف مضغوط)", "Export the result (zip)"), self.export_result)
        self.b_import = button(T("افتح نتيجة مستلمة", "Open a received result"), self.import_result, True)
        r.addWidget(self.b_export)
        r.addWidget(self.b_import)

        self.b_more_results, more = _foldable()
        r.addWidget(self.b_more_results)
        r.addWidget(more)
        m = more.layout()
        m.addWidget(_head(T("للمدير والفرق", "Manager and field teams")))
        self.b_brief = button(T("موقف المدير", "Manager brief (Arabic)"), lambda: self._open(self._report_file("موقف_المدير.html")))
        self.b_kml = button(T("ملف الفرق (KML)", "Field file (KML)"), self._open_kml)
        m.addWidget(self.b_brief)
        m.addWidget(self.b_kml)
        m.addWidget(_head(T("الخرائط والملفات", "Maps and files")))
        self.b_dash = button(T("الداشبورد", "Dashboard"), self._open_dashboard)
        self.b_map = button(T("طباعة خريطة A3 / A4", "Print an A3 / A4 map"), self._print_map)
        m.addWidget(self.b_dash)
        m.addWidget(self.b_map)
        self.b_dir = button(T("مجلد النتائج", "Result folder"), lambda: self._open(self.results.get(F.O_RUN)))
        self.b_priority = button(T("أعد حساب الأولوية", "Recalculate priority"), self.recompute_priority)
        m.addWidget(self.b_dir)
        m.addWidget(self.b_priority)
        r.addStretch(1)

        help_page = QTextBrowser()
        help_page.setHtml(T(HELP_AR, HELP_EN))

        # ---------------- bottom bar: always in view
        bottom = QWidget()
        bottom.setLayoutDirection(direction())
        f = QVBoxLayout(bottom)
        f.setContentsMargins(8, 4, 8, 6)
        self.b_run = QPushButton(T("شغّل التحليل", "Run the analysis"))
        self.b_run.setStyleSheet("font-weight:bold; padding:7px;")
        self.b_run.clicked.connect(self.run_analysis)
        self.b_cancel = QPushButton(T("إلغاء", "Cancel"))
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
        old_activity = getattr(self, "activity", None)
        self.activity = Activity()
        if old_activity is not None:                      # rebuilt for the other language: keep the log
            self.activity.lines, self.activity.counts, self.activity.stage = old_activity.lines, old_activity.counts, old_activity.stage
            self.activity.started = old_activity.started
            self.activity.log.setPlainText("\n".join(old_activity.lines))
            self.activity.language_changed()
        f.addWidget(self.activity)

        def scrolled(page):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            area.setLayoutDirection(direction())
            area.setWidget(page)
            return area

        self.tabs = QTabWidget()
        self.tabs.setLayoutDirection(direction())
        self.tabs.addTab(scrolled(body), T("التشغيل", "Run"))
        self.tabs.addTab(scrolled(results), T("النتائج", "Results"))
        self.tabs.addTab(help_page, T("مساعدة", "Help"))

        whole = QWidget()
        w = QVBoxLayout(whole)
        w.setContentsMargins(0, 0, 0, 0)
        w.setSpacing(0)
        self.b_lang = QPushButton("العربية" if language() == "en" else "English")
        self.b_lang.clicked.connect(self.switch_language)
        w.addWidget(_header(self.b_lang))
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

    # ------------------------------------------------------------ language
    def switch_language(self):
        """Rebuild the panel in the other language, keeping what was chosen and the last result."""
        if self.task is not None or self.proc is not None:
            self.status.setText(T("انتظر حتى ينتهي العمل الجاري.", "Wait until the current work has finished."))
            return
        keep = {"d0": self.d0.date(), "d1": self.d1.date(), "dc": self.dc.date(), "q_date": self.q_date.date(),
                "release": self.q_release.value(), "syria": self.q_syria.value(), "source": self.q_source.text(),
                "folder": self.folder.text(), "sensor": self.sensor(), "by_date": self.r_date.isChecked(),
                "open": self.b_more.isChecked(), "lang": "ar" if language() == "en" else "en",
                "pick": (self.dc_pick.currentText(), self.dc_pick.currentData())}
        set_language(keep["lang"])
        old = self.widget()
        self.g_sensor.deleteLater()
        self.g_compare.deleteLater()
        self._build()
        old.deleteLater()
        self.setWindowTitle(T("تحليل الغمر", "Inundation"))
        {"auto": self.r_auto, "s2": self.r_s2, "s1": self.r_s1}[keep["sensor"]].setChecked(True)
        (self.r_date if keep["by_date"] else self.r_ref).setChecked(True)
        self.d0.setDate(keep["d0"])
        self.d1.setDate(keep["d1"])
        self.dc.setDate(keep["dc"])
        self.q_date.setDate(keep["q_date"])
        if keep["pick"][1]:                                  # the comparison image that was chosen after a check
            self.dc_pick.addItem(*keep["pick"])
        self.q_release.setValue(keep["release"])
        self.q_syria.setValue(keep["syria"])
        self.q_source.setText(keep["source"])
        self.folder.setText(keep["folder"])
        self.set_assets(self.asset_ids_kept)
        if self.rect_wkt or self.start_pt or self.end_pt:
            self._area_text()
        if self.results:
            self._show_result(self.results)
        self.b_more.setChecked(keep["open"])
        if self.on_language:
            self.on_language()

    def _area_text(self):
        """The line under the area buttons, from what is chosen now."""
        if self.rect_wkt:
            u = QgsGeometry.fromWkt(self.rect_wkt)
            u.transform(self._tr(LL, UTM))
            inside = self._river().intersection(u)
            if inside.isEmpty():
                text = T("المستطيل لا يحوي النهر. ارسمه فوق الفرات.", "The rectangle holds no river. Draw it over the Euphrates.")
            else:
                km = f"{inside.length() / 1000:.0f}"
                text = T(f"المستطيل يقطع {km} كم من النهر تقريباً. يُحلَّل على قطاعات كاملة طولها 10 كم.",
                         f"The rectangle crosses about {km} km of river. Whole 10 km sections are analysed.")
        elif self.start_pt and self.end_pt:
            a, b = sorted((self._chain(self.start_pt), self._chain(self.end_pt)))
            km = f"{(b - a) / 1000:.0f}"
            text = T(f"المقطع المحدد: {km} كم تقريباً.", f"Chosen stretch: about {km} km.")
            if b - a > 40000:
                text += T(" المقطع طويل، سيأخذ وقتاً أطول.", " It is long, so the run takes longer.")
        else:
            text = T("تم تحديد نقطة. حدّد النقطة الثانية على النهر.", "One point is set. Set the second point on the river.")
        self.area_note.setText(text)

    def _headers(self, sensor):
        third = {"s1": T("المدار", "Orbit"), "s2": T("الغيوم ٪", "Cloud %")}.get(sensor, T("غيوم ٪ / مدار", "Cloud % / orbit"))
        return [T("الفترة", "Period"), T("التاريخ", "Date"), third, T("تغطية ٪", "Cover %")]

    @staticmethod
    def _cloud_note_for(sensor):
        return (T("الرادار لا تحجبه الغيوم. المدار رقم زاوية التصوير.", "Clouds do not block radar. The orbit number is the viewing angle.") if sensor == "s1"
                else T("الغيوم هي نسبة المشهد كله، لا منطقتك وحدها.", "Cloud is for the whole scene, not only your area."))

    @staticmethod
    def _assets_text(n):
        return T(f"طبقات المديرية: {n} مختارة", f"Own layers: {n} chosen") if n else T("طبقات المديرية (اختياري)", "Own layers (optional)")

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
            self.area_note.setText(T(f"النقطة تبعد {dist / 1000:.1f} كم عن النهر. انقر أقرب إلى الفرات.", f"That point is {dist / 1000:.1f} km from the river. Click closer to the Euphrates."))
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
        self._area_text()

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
        self._area_text()
        self._forget_check()

    def clear_area(self):
        self.start_pt = self.end_pt = self.rect_wkt = None
        for m in self.markers:
            self.canvas.scene().removeItem(m)
        self.markers = []
        self.line_band.reset(QgsWkbTypes.LineGeometry)
        self.rect_band.reset(QgsWkbTypes.PolygonGeometry)
        self.area_note.setText(T("اضغط «نقطة أولى» ثم انقر على النهر.", "Press Point 1, then click on the river."))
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
        self.area_note.setText(T("انقر الآن على النهر في الخريطة.", "Now click on the river in the map."))

    def _pick_rect(self):
        self.tool = QgsMapToolExtent(self.canvas)

        def drawn(rect):
            if not rect.isEmpty():
                self.set_rect(rect)
                self.canvas.unsetMapTool(self.tool)
        self.tool.extentChanged.connect(drawn)
        self.canvas.setMapTool(self.tool)
        self.area_note.setText(T("اسحب بالفأرة على الخريطة لرسم مستطيل فوق النهر.", "Drag on the map to draw a rectangle over the river."))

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
        self.d1.allow_today()                # otherwise a stale limit puts the end before the start
        self.d1.setDate(d.addDays(6))
        self._forget_check()

    def radar(self):
        return self.r_s1.isChecked()

    def sensor(self):
        return "s1" if self.r_s1.isChecked() else "s2" if self.r_s2.isChecked() else "auto"

    def _sensor_changed(self):
        radar = self.radar()
        self.sensor_note.setText(T("الرادار يرى خلال الغيوم، لكنه قد يحسب الأرض الملساء ماءً. يُقارَن بصور من المدار نفسه؛ "
                                   "والأفضل «تاريخ معين» (من «المزيد») قريب قبل الغمر، وتُؤخذ معه الصورتان اللتان قبله.",
                                   "Radar sees through clouds but can read smooth ground as water. It is compared with images of the same orbit; "
                                   "a chosen date (under More) just before the inundation is best, taken with the two passes before it.") if radar else "")
        self.table.setHorizontalHeaderLabels(self._headers(self.sensor()))
        self._forget_check()

    def _compare_changed(self, chosen):
        self.dc.setEnabled(chosen)
        self.dc_pick.setEnabled(chosen)
        self._compare_text()
        self._forget_check()

    def _compare_text(self):
        self.compare_line.setText(T("المقارنة: مع تاريخ تختاره.", "Compared with: a date you choose.") if self.r_date.isChecked()
                                  else T("المقارنة: مع المرجع الثابت (آب 2026).", "Compared with: the stored reference (August 2026)."))

    def _forget_check(self):
        self.table.setRowCount(0)
        self.dc_pick.clear()
        self.check_note.setText(self._cloud_note())

    def _cloud_note(self):
        return self._cloud_note_for(self.sensor())

    @staticmethod
    def _iso(d):
        return d.toString("yyyy-MM-dd")

    def _problem(self):
        """Why the choices cannot be used yet, or None."""
        if not self.has_area():
            return T("حدّد المنطقة أولاً: نقطتين على النهر، أو مستطيلاً فوقه.", "Choose the area first: two points on the river, or a rectangle over it.")
        days = self.d0.date().daysTo(self.d1.date()) + 1
        if days < 1:
            return T("تاريخ البداية بعد تاريخ النهاية.", "The start date is after the end date.")
        if days > MAX_EVENT_DAYS:
            return T(f"مدة الغمر أطول من {MAX_EVENT_DAYS} يوماً. قصّرها.", f"The period is longer than {MAX_EVENT_DAYS} days. Shorten it.")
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
                                         "sensor": self.sensor()},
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
            self.check_note.setText(T("يبحث عن الصور… (يحتاج إنترنت)", "Looking for images… (needs internet)"))
            self.proc.start(str(python_executable()), ["-m", "engine.run_cli", str(req_file)])
        except Exception as e:
            self.proc = None
            self.b_check.setEnabled(True)
            self.check_note.setText(T("تعذر تشغيل الفحص: ", "The check could not start: ") + str(e))

    def _check_failed_to_start(self, error):
        if error == QProcess.FailedToStart:
            self.proc = None
            self.b_check.setEnabled(True)
            self.check_note.setText(T("تعذر تشغيل محرك الفحص.", "The check engine could not start."))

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
            self.check_note.setText(T("فشل الفحص. تأكد من الإنترنت.\n", "The check failed. Is the internet on?\n") + detail)
            return
        self.show_dates(msg["dates"], msg.get("why"))

    def show_dates(self, dates, why=None):
        rows = [(T("الغمر", "Week"), r) for r in dates.get("event", [])] + [(T("المقارنة", "Compare"), r) for r in dates.get("compare", [])]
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
            a, b = f"\u2066{self._iso(self.d0.date())}\u2069", f"\u2066{self._iso(self.d1.date())}\u2069"
            notes.append(T(f"لا توجد صور بين {a} و {b}. تأكد من السنة، أو وسّع المدة.", f"No images between {a} and {b}. Check the year, or widen the period."))
        elif why:
            notes.append(why[1] if language() == "en" else why[0])
        elif self.radar():
            notes.append(T(f"أسبوع الغمر: {len(ev)} مرور رادار.", f"Inundation week: {len(ev)} radar passes."))
        elif min(cloud(r) for r in ev) > CLOUDY:
            notes.append(T("كل صور أسبوع الغمر غائمة كثيراً. النتيجة قد تكون ناقصة؛ جرّب مدة أطول.", "Every image of the week is very cloudy. The result may be incomplete; try a longer period."))
        else:
            best = min(ev, key=lambda r: (cloud(r), -r["cover_pct"]))
            notes.append(T(f"أسبوع الغمر: {len(ev)} تاريخ، أوضحها {best['date']}.", f"Inundation week: {len(ev)} dates, the clearest is {best['date']}."))
        if self.r_date.isChecked():
            cmp_ = dates.get("compare", [])
            chosen = self.dc.date()
            for r in cmp_:
                what = f"orbit {r.get('orbit')}" if r.get("cloud_pct") is None else f"cloud {r['cloud_pct']:.0f}%"
                self.dc_pick.addItem(f"{r['date']}   ·   {what}", r["date"])
            if cmp_:
                clear = [r for r in cmp_ if cloud(r) <= 20 and r["cover_pct"] >= 95] or [min(cmp_, key=cloud)]
                pick = min(clear, key=lambda r: abs(chosen.daysTo(QDate.fromString(r["date"], "yyyy-MM-dd"))))
                self.dc_pick.setCurrentIndex(self.dc_pick.findData(pick["date"]))
            else:
                notes.append(T("لا توجد صور قرب تاريخ المقارنة. غيّر التاريخ.", "No images near the comparison date. Change the date."))
        notes.append(self._cloud_note())
        self.check_note.setText("\n".join(notes))

    # ------------------------------------------------------------ run
    def parameters(self):
        def day(d):
            return QDateTime(d, QTime(0, 0))
        p = {F.E0: day(self.d0.date()), F.E1: day(self.d1.date()), F.OUT: self.folder.text().strip() or default_output_dir(),
             "OPEN_PDF": language() != "en",              # in English the panel opens the English report itself
             F.SENSOR: {"s2": 0, "s1": 1, "auto": 2}[self.sensor()]}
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
            problem = T("اضغط «افحص الصور» أولاً واختر صورة المقارنة.", "Press Check images first and choose the comparison image.")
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
            self.status.setText(pick(why))
            return
        fb = _Feedback()
        fb.said.connect(lambda t: self.activity.say(t))
        fb.told.connect(lambda e: self.activity.note(e))
        fb.failed.connect(self._failed)
        self.results, self._error = {}, ""
        self.result.clear()
        self.bar.setValue(0)
        self._busy(True)
        self._alg, self._context, self._fb, self._params = alg, context, fb, params
        self.task = QgsProcessingAlgRunnerTask(alg, params, context, fb)
        self.task.progressChanged.connect(lambda p: self.bar.setValue(int(p)))
        self.task.executed.connect(self._done)
        self.status.setText(T("يشتغل…", "Running…"))
        self.activity.start()
        QgsApplication.taskManager().addTask(self.task)

    # ------------------------------------------------------------ image cache
    def _cache_folder(self):
        return engine_module("paths").cache_dir()

    def _show_cache(self, said=""):
        try:
            storage, folder = engine_module("storage"), self._cache_folder()
            size, count = storage.cache_size(folder)
            text = T(f"الصور المنزّلة: {storage.human(size)} ({count} ملف)", f"Downloaded images: {storage.human(size)} ({count} files)") + f"\n\u2066{folder}\u2069"
            self.b_clear.setEnabled(count > 0 and self.task is None and self.proc is None)
        except Exception as e:
            text = T("تعذر قياس الكاش: ", "The cache could not be measured: ") + str(e)
        self.cache_note.setText(said + ("\n" if said else "") + text)

    def _ask_clear(self, size_text):
        box = QMessageBox(self.iface.mainWindow())
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(T("مسح كاش الصور", "Clear the image cache"))
        box.setText(T(f"سيُمسح {size_text} من الصور المنزّلة على هذا الحاسوب.\nالنتائج والتقارير لا تتأثر، "
                      "لكن التشغيل القادم قد ينزّل الصور من جديد.\n\nهل تريد المسح؟",
                      f"{size_text} of downloaded images will be deleted from this computer.\nResults and reports are not touched, "
                      "but a later run may download the images again.\n\nDelete them?"))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        box.button(QMessageBox.Yes).setText(T("نعم، امسح", "Yes, delete"))
        box.button(QMessageBox.No).setText(T("لا", "No"))
        return box.exec_() == QMessageBox.Yes

    def clear_cache(self):
        if self.task is not None or self.proc is not None:
            self.cache_note.setText(T("انتظر حتى ينتهي العمل الجاري.", "Wait until the current work has finished."))
            return
        storage, folder = engine_module("storage"), self._cache_folder()
        size, count = storage.cache_size(folder)
        if not count or not self._ask_clear(storage.human(size)):
            return
        freed, removed, kept = storage.clear_cache(folder)
        said = T(f"مُسح {storage.human(freed)}.", f"Deleted {storage.human(freed)}.")
        if kept:
            said += T(f" بقي {kept} ملفاً مفتوحاً في برنامج آخر.", f" {kept} files are open in another program and were kept.")
        self._show_cache(said)

    def _busy(self, on):
        self.b_clear.setEnabled(not on)
        self.b_import.setEnabled(not on)
        if on:
            self.b_export.setEnabled(False)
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
            self.status.setText(T("يُلغى…", "Cancelling…"))
            self.task.cancel()
        elif self.proc is not None and self.b_cancel.isEnabled():     # the optical comparison
            self.status.setText(T("يُلغى…", "Cancelling…"))
            self.proc.kill()

    def _done(self, successful, results):
        self.task = None
        self._busy(False)
        if not successful or not results or F.O_KM2 not in results:
            self.status.setText(pick(self._error) if self._error else T("لم يكتمل التشغيل (أُلغي أو تعذر). التفاصيل في سجل العمليات.", "The run did not finish (cancelled or failed). See the activity log."))
            self.activity.finish(False, why=self._error)
            return
        self.results = dict(results)
        self.activity.finish(True, results.get(F.O_RUN))
        try:
            from processing.gui.Postprocessing import handleAlgorithmResults
            handleAlgorithmResults(self._alg, self._context, self._fb)          # loads the result layers
        except Exception as e:
            self.status.setText(T("النتائج محفوظة لكن تعذر إضافتها للخريطة: ", "The results are saved but could not be added to the map: ") + str(e))
        self.bar.setValue(100)
        self.status.setText(T("اكتمل.", "Done."))
        self._radar_result = self._used_radar(results.get(F.O_RUN))
        self.tabs.setCurrentIndex(1)                     # to the outputs
        self._show_result(results)
        if language() == "en" and results.get(F.O_RUN):
            self._english("pdf")                         # the run opened nothing: open the English report

    def _used_radar(self, run_dir):
        """Which satellite the run really used (with «automatic» the engine decides)."""
        try:
            return json.loads((Path(run_dir) / "config.json").read_text(encoding="utf-8")).get("sensor") == "s1"
        except (OSError, ValueError, TypeError):
            return self._params.get(F.SENSOR) == 1

    def _show_result(self, results):
        """The result tab of a finished run (also after a change of language)."""
        self.result.setText(self.result_text(results, self._radar_result))
        self.b_confirm.setVisible(self._radar_result)
        self.b_confirm.setEnabled(self._radar_result and bool(results.get(F.O_RUN)))
        self.b_pdf.setEnabled(bool(results.get(F.O_PDF)))
        self.b_dir.setEnabled(bool(results.get(F.O_RUN)))
        self.b_dash.setEnabled(self._dashboard() is not None)
        self.b_map.setEnabled(bool(results.get(F.O_RUN)))
        self.b_review.setEnabled(bool(results.get(F.O_RUN)) and self.open_review is not None)
        self.b_export.setEnabled(bool(results.get(F.O_RUN)))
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
            self.status.setText(T("لا يوجد برنامج يفتح KML على هذا الحاسوب. أرسل الملف للموبايل:\n", "No program here opens KML. Send the file to a phone:\n") + path)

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
        self.b_assets.setText(self._assets_text(n))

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
            self._start_after_run(req_file, T("يعيد حساب الأولوية…", "Recalculating priority…"))
        except Exception as e:
            self.proc = None
            self._rank_done(T("تعذر حساب الأولوية: ", "Priority could not be calculated: ") + str(e))

    def confirm_radar(self):
        """Compare the current radar result with the first clear optical pictures after its date."""
        run_dir = self.results.get(F.O_RUN)
        if not run_dir or self.proc is not None or self.task is not None:
            return
        try:
            req_file = Path(tempfile.mkdtemp(prefix="efm_confirm_")) / "confirm.json"
            req_file.write_text(json.dumps({"confirm": str(run_dir)}, ensure_ascii=False), encoding="utf-8")
            self.activity.start(T("بدأت المقارنة بالصور البصرية.", "Comparing with optical images."))
            self._start_after_run(req_file, T("يقارن بالصور البصرية… قد ينزّل صوراً.", "Comparing with optical images… may download some."))
            self.b_cancel.setEnabled(True)
        except Exception as e:
            self.proc = None
            self._rank_done(T("تعذرت المقارنة: ", "The comparison failed: ") + str(e))

    # ------------------------------------------------------------ sending a result, and opening a received one
    def _exchange(self, request, message, done):
        try:
            req_file = Path(tempfile.mkdtemp(prefix="efm_exchange_")) / "exchange.json"
            req_file.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            self.b_import.setEnabled(False)
            self.b_export.setEnabled(False)
            self._start_after_run(req_file, message, done)
        except Exception as e:
            self.proc = None
            self._exchange_over(T("لم يكتمل: ", "It did not finish: ") + str(e))

    def _exchange_over(self, text):
        self._rank_done(text)
        self.b_import.setEnabled(True)
        self.b_export.setEnabled(bool(self.results.get(F.O_RUN)))

    def _answer(self):
        """The engine's last result or error after it has finished."""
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
        return msg or {"type": "error", "message": err[-300:]}

    def _ask_images(self, size_text):
        box = QMessageBox(self.iface.mainWindow())
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(T("تصدير النتيجة", "Export the result"))
        box.setText(T(f"تضمّ الصور المنزّلة لهذا التشغيل ({size_text})؟\n\nلا: يكفي للاطلاع (التقرير والداشبورد والطبقات).\n"
                      "نعم: الملف أكبر، ويقدر المستلم يعيد التشغيل بدون ما ينزّلها.",
                      f"Include the images this run downloaded ({size_text})?\n\nNo: enough to read it (report, dashboard, layers).\n"
                      "Yes: a larger file; the other computer can run it again without downloading them."))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.No)
        box.button(QMessageBox.Yes).setText(T("نعم، ضمّها", "Yes, include"))
        box.button(QMessageBox.No).setText(T("لا", "No"))
        box.button(QMessageBox.Cancel).setText(T("إلغاء", "Cancel"))
        answer = box.exec_()
        return None if answer == QMessageBox.Cancel else answer == QMessageBox.Yes

    def export_result(self):
        run = self.results.get(F.O_RUN)
        if not run or self.proc is not None or self.task is not None:
            return
        run = Path(run)
        target, _ = QFileDialog.getSaveFileName(self.iface.mainWindow(), T("احفظ الحزمة", "Save the package"),
                                                str(run.parent / (run.name + ".zip")), "Zip (*.zip)")
        if not target:
            return
        with_images = False
        try:
            exchange = engine_module("exchange")
            images = exchange.image_files(run, self._cache_folder())
            if images:
                with_images = self._ask_images(engine_module("storage").human(exchange.size_of(images)))
                if with_images is None:
                    return
        except Exception:
            pass                                             # without the images the export still works
        self._exchange({"export": {"run_dir": str(run), "target": target, "images": with_images}},
                       T("يجهّز الملف المضغوط…", "Packing the result…"), self._exported)

    def _exported(self, *_):
        msg = self._answer()
        if msg["type"] == "error":
            self._exchange_over(T("لم يكتمل التصدير.\n", "The export did not finish.\n") + msg.get("message", ""))
            return
        size = engine_module("storage").human(msg["bytes"])
        images = T(f"، مع {msg['images']} ملف صور", f", with {msg['images']} image files") if msg["images"] else ""
        self._exchange_over(T(f"جاهز ({size}{images}):\n", f"Ready ({size}{images}):\n") + "\u2066" + msg["path"] + "\u2069")
        self._open(str(Path(msg["path"]).parent))

    def import_result(self):
        if self.proc is not None or self.task is not None:
            return
        package, _ = QFileDialog.getOpenFileName(self.iface.mainWindow(), T("اختر الحزمة المستلمة", "Choose the received package"), "", "Zip (*.zip)")
        if not package:
            return
        results_dir = self.folder.text().strip() or default_output_dir()
        self._exchange({"receive": {"package": package, "results_dir": results_dir}}, T("يفتح الحزمة…", "Opening the package…"), self._received)

    def _received(self, *_):
        msg = self._answer()
        if msg["type"] == "error":
            self._exchange_over(T("تعذر فتح الحزمة.\n", "The package could not be opened.\n") + msg.get("message", ""))
            return
        try:
            self.show_run(msg["run_dir"])
        except Exception as e:
            self._exchange_over(T("استُلمت لكن تعذر عرضها: ", "Received, but it could not be shown: ") + str(e))
            return
        images = T(f" وأضيف {msg['images']} ملف صور للمخزّن.", f" {msg['images']} image files were added to the cache.") if msg["images"] else ""
        self._exchange_over(T("انفتحت النتيجة المستلمة.", "The received result is open.") + images)

    def show_run(self, run_dir):
        """A finished run from its folder: its layers on the map and its buttons on the results tab."""
        from . import styling
        run_dir = Path(run_dir)
        read = lambda name: json.loads((run_dir / name).read_text(encoding="utf-8"))
        cfg = read("config.json")
        csv_file = run_dir / "tables" / "section_statistics.csv"
        with open(csv_file, encoding="utf-8-sig", newline="") as f:
            total = next(r for r in csv.DictReader(f) if r["segment_id"] == "CORRIDOR")
        km2 = float(total["newly_inundated_area_km2_filled"])
        pdf = run_dir / "report" / "تقرير_الغمر.pdf"
        self.results = {F.O_RUN: str(run_dir), F.O_CSV: str(csv_file), F.O_KM2: km2, F.O_DUNAM: km2 * 400, F.O_PDF: str(pdf) if pdf.exists() else ""}
        self._radar_result = cfg.get("sensor") == "s1"
        event = cfg.get("event") or ["", ""]
        styling.add_to_project(run_dir, QgsProject.instance(), f"Inundation change {event[0]} to {event[1]}")
        group = QgsProject.instance().layerTreeRoot().findGroup(f"Inundation change {event[0]} to {event[1]}")
        layers = [n.layer() for n in group.findLayers() if n.layer() and n.layer().name() == "Study area"] if group else []
        if layers:
            box = QgsCoordinateTransform(layers[0].crs(), self.canvas.mapSettings().destinationCrs(), QgsProject.instance()).transformBoundingBox(layers[0].extent())
            self.canvas.setExtent(box)
            self.canvas.refresh()
        self.tabs.setCurrentIndex(1)
        self._show_result(self.results)

    # ------------------------------------------------------------ report and dashboard
    def _open_report(self):
        if language() == "en":
            self._english("pdf")
        else:
            self._open(self.results.get(F.O_PDF))

    def _open_dashboard(self):
        if language() == "en":
            self._english("dashboard")
        else:
            self._open(self._dashboard())

    def _english(self, wanted):
        """Write the English copy of the current result (nothing is downloaded), then open the report or the dashboard."""
        run_dir = self.results.get(F.O_RUN)
        if not run_dir or self.proc is not None or self.task is not None:
            return
        try:
            req_file = Path(tempfile.mkdtemp(prefix="efm_english_")) / "english.json"
            req_file.write_text(json.dumps({"english": str(run_dir)}, ensure_ascii=False), encoding="utf-8")
            self._wanted = wanted
            self._start_after_run(req_file, T("يجهّز النسخة الإنكليزية…", "Preparing the English report and dashboard…"), self._english_ready)
        except Exception as e:
            self.proc = None
            self._rank_done(T("تعذر تجهيز النسخة الإنكليزية: ", "The English copy could not be made: ") + str(e))

    def _english_ready(self, *_):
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
            self._rank_done(T("لم يكتمل.\n", "It did not finish.\n") + (msg["message"] if msg else err[-300:]))
            return
        try:
            from . import report_layout
            made = report_layout.export_english(QgsProject.instance(), Path(msg["run_dir"]), msg)
        except Exception as e:
            self._rank_done(T("تعذر إخراج PDF: ", "The PDF could not be made: ") + str(e))
            return
        if self._wanted == "dashboard":
            self._rank_done(T("فُتح الداشبورد الإنكليزي.", "The English dashboard is open."))
            self._open(msg["dashboard"])
        elif made["pdf"]:
            self._rank_done(T("فُتح التقرير الإنكليزي.", "The English report is open."))
            self._open(made["pdf"])
        else:
            self._rank_done(T("لم يُحدَّث ملف PDF. أغلقه إن كان مفتوحاً ثم أعد المحاولة.", "The PDF was not updated. Close it if it is open and try again."))

    def _start_after_run(self, req_file, message, done=None):
        root = engine_root()
        env = QProcessEnvironment()
        for k, val in subprocess_env(root).items():
            env.insert(k, val)
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(root))
        self._output, self._pending = b"", b""
        self.proc.readyReadStandardOutput.connect(self._progress_line)
        self.proc.finished.connect(self._activity_done)              # before `done`, which forgets the process
        self.proc.finished.connect(done or self._ranked)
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
        lines = (self._pending + chunk).split(b"\n")
        self._pending = lines.pop()                      # a line can arrive in two pieces
        for line in lines:
            try:
                m = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if m.get("type") == "state":
                self.activity.note(m)
            elif m.get("type") == "progress":
                self.activity.say(m.get("message", ""))
                if not self.activity.running:
                    self.status.setText(m.get("message", ""))

    def _activity_done(self, *_):
        if not self.activity.running or self.proc is None:
            return
        self._output += bytes(self.proc.readAllStandardOutput())
        self.activity.finish(b'"type": "result"' in self._output)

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
            self._rank_done(T("تعذر تشغيل المحرك.", "The engine could not start."))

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
            self._rank_done(T("لم يكتمل.\n", "It did not finish.\n") + (msg["message"] if msg else err[-300:]))
            return
        c = msg["counts"]
        text = T(f"الأولوية: {c['high']} عالية، {c['medium']} متوسطة، {c['low']} منخفضة.", f"Priority: {c['high']} high, {c['medium']} medium, {c['low']} low.")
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
                    text += T("\nلم يُحدَّث ملف PDF. أغلقه إن كان مفتوحاً ثم أعد المحاولة.", "\nThe PDF was not updated. Close it if it is open and try again.")
        except Exception as e:
            text += T("\nلم يُحدَّث ملف PDF: ", "\nThe PDF was not updated: ") + str(e)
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
            d = json.loads((Path(run_dir) / "report" / "confirm.json").read_text(encoding="utf-8"))
            if language() != "en":
                return d["text"]
            if not d.get("dates"):
                return "Radar result: no clear optical image after its date yet. Confirm again later."
            when = ", ".join(d["dates"])
            if d.get("seen_pct", 0) < 50:
                return f"Radar result: the images of {when} show only {d.get('seen_pct', 0):.0f}% of its area, not enough to confirm."
            return f"Radar compared with optical images ({when}): {d['seen_pct']:.0f}% of it seen without cloud, {d['water_pct']:.0f}% of that is water."
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    @staticmethod
    def result_text(results, radar=False):
        km2, dunam = f"{results[F.O_KM2]:.3f}", f"{results[F.O_DUNAM]:.0f}"
        text = T(f"المساحة المغمورة حديثاً: {km2} كم² ({dunam} دونم)", f"Newly inundated area: {km2} km² ({dunam} dunam)")
        try:
            with open(results[F.O_CSV], encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            sections = [r for r in rows if r["segment_id"] != "CORRIDOR"]
            missed = [r for r in sections if r.get("status") != "ok"]
            if missed:          # they are left out of the totals, so say it plainly
                km = sum(float(r["actual_length_km"]) for r in missed)
                what = T("صورة رادار" if radar else "صورة صافية", "radar image" if radar else "clear image")
                text += T(f"\nتنبيه: {len(missed)} من {len(sections)} قطاعات ({km:.0f} كم) ما بيها {what}، وهي خارج الحساب.",
                          f"\nWarning: {len(missed)} of {len(sections)} sections ({km:.0f} km) have no {what} and are not counted.")
            total = next(r for r in rows if r["segment_id"] == "CORRIDOR")
            seen = float(total["valid_coverage_pct_filled"])
            text += T(f"\nالرصد الواضح للقطاعات المحسوبة: {seen:.1f}٪", f"\nClearly observed, counted sections: {seen:.1f}%")
            if seen < 99.5:
                text += T(" (الرقم حد أدنى، جزء من المنطقة ما انشاف)", " (a minimum: part of the area was not seen)")
        except Exception:
            pass
        if radar:
            checked = InundationPanel._comparison(results.get(F.O_RUN))
            text += "\n" + (checked or T("نتيجة رادار: راجع البقع قبل اعتمادها (الأرض الملساء قد تظهر ماءً).", "Radar result: review the patches before approving (smooth ground can look like water)."))
        return text + T("\nتقدير من الصور، غير متحقق ميدانياً.", "\nEstimated from images, not field-verified.")

    # ------------------------------------------------------------ misc
    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, T("مجلد حفظ النتائج", "Results folder"), self.folder.text())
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
