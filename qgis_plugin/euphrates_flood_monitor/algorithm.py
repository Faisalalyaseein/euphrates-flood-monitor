"""QGIS Processing algorithm: inundation change along a river from Sentinel-2.

Thin wrapper only.
"""
from datetime import datetime, timedelta
from pathlib import Path

from qgis.core import (QgsProcessingParameterMultipleLayers, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsProcessing, QgsProject, QgsProcessingAlgorithm, QgsProcessingContext,
                       QgsProcessingException, QgsProcessingOutputFile, QgsProcessingOutputFolder,
                       QgsProcessingOutputHtml, QgsProcessingOutputNumber, QgsProcessingParameterBoolean,
                       QgsProcessingParameterDateTime, QgsProcessingParameterDefinition, QgsProcessingParameterEnum,
                       QgsProcessingParameterExtent, QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterFolderDestination, QgsProcessingParameterNumber,
                       QgsProcessingParameterPoint, QgsProcessingParameterString, QgsProcessingParameterVectorLayer, QgsVectorFileWriter,
                       QgsVectorLayer)
from qgis.PyQt.QtCore import QCoreApplication, QDate, QDateTime, QTime

from . import styling
from .engine_loader import engine_module, engine_root, python_executable, subprocess_env
from .i18n import T

METHODS = ["turbid", "ndwi", "mndwi", "awei_nsh", "awei_sh", "majority"]
METHOD_LABELS = ["Turbid-aware (default) | الافتراضي: يلتقط المياه العكرة", "NDWI only | NDWI فقط", "MNDWI (uses 20 m SWIR)",
                 "AWEI no-shadow", "AWEI shadow", "Majority vote (NDWI, MNDWI, AWEI)"]
STRETCH_MODES = ["Pick two points on the Euphrates (click them on the map) | اختر نقطتين على النهر",
                 "Draw the study area: a rectangle or a polygon over the river | ارسم منطقة الدراسة: مستطيل أو مضلع فوق النهر"]
BASELINE_SOURCES = ["auto", "reference", "download"]
SENSORS = ["s2", "s1", "auto"]
SENSOR_LABELS = ["Sentinel-2: optical picture, blocked by clouds | بصري: تحجبه الغيوم",
                 "Sentinel-1: radar, sees through clouds | رادار: يرى خلال الغيوم",
                 "Automatic: Sentinel-2 first, radar when clouds would hide the water | تلقائي: البصري أولاً"]
BASELINE_LABELS = ["Automatic: stored August reference if it fits, else download | تلقائي: المرجع المخزّن (آب)، وإلا تنزيل",
                   "Stored August reference only (fast) | المرجع المخزّن فقط (سريع)", "Download the baseline dates below (slower) | تنزيل صور فترة المقارنة (أبطأ)"]
MAX_EVENT_DAYS, MAX_STRETCH_KM = 31, 40


def _dt(y, m, d):
    return QDateTime(QDate(y, m, d), QTime(0, 0))


def _default_event():
    end = datetime.now().date() - timedelta(days=3)
    start = end - timedelta(days=30)
    return _dt(start.year, start.month, start.day), _dt(end.year, end.month, end.day)


def default_output_dir():
    """Next to the saved QGIS project if there is one, otherwise Documents."""
    home = QgsProject.instance().homePath()
    return str(Path(home) / "flood_results") if home else str(Path.home() / "Documents" / "Euphrates_Flood_Results")


AR_HELP = (
    '<div dir="rtl" style="text-align:right">'
    "<h3>ما هذه الأداة؟</h3>"
    "<p>تقارن صور القمر الصناعي Sentinel-2 (أو رادار Sentinel-1 للأيام الغائمة) في <b>فترة الغمر</b> بالحالة الطبيعية للنهر (المرجع)، وتحسب <b>المساحة التي غمرتها المياه حديثاً</b> "
    "وتعطيك تقريراً عربياً من صفحتين (PDF) وخرائط وجداول.</p>"
    "<h3>خطوات الاستخدام</h3><ol>"
    "<li><b>النهر جاهز على الخريطة</b> (طبقة «نهر الفرات»). لا تحتاج أي ملف.</li>"
    "<li>اختر <b>طريقة تحديد المنطقة</b>: نقطتان على النهر (بداية ونهاية)، أو ارسم <b>مستطيلاً/مضلعاً</b> حول منطقة الدراسة (يُؤخذ أعلى موضع يقطعه النهر كبداية وأسفل موضع كنهاية). النقطتان تُسحبان تلقائياً إلى خط النهر.</li>"
    "<li>اكتب <b>تاريخ بداية ونهاية الغمر</b> (حتى 31 يوماً). يُختار أنظف تاريخ تلقائياً.</li>"
    "<li>اختر <b>مجلد الحفظ</b> (يُقترح بجانب مشروعك المحفوظ)، ثم اضغط <b>تشغيل</b>.</li></ol>"
    "<h3>ماذا تحصل عليه؟</h3>"
    "<p>تقرير PDF عربي (صفحتان: الخريطة والأرقام، ثم المقارنة حسب التاريخ والدقة)، ملف قالب <b>.qpt</b> لتعديل التقرير، جداول Excel/CSV، طبقات GeoTIFF و GeoPackage، "
    "ومشروع QGIS جاهز.</p>"
    "<h3>ملاحظات مهمة</h3><ul>"
    "<li>المقارنة تتم مع <b>الخريطة المرجعية المخزّنة</b> لمياه النهر (آب 2026)، دون تنزيل صور جديدة. ولا مشكلة إن كان الغمر قبل تاريخ المرجع.</li>"
    "<li>الغيوم لا تُحسب يابسة. إذا كانت نسبة الرصد أقل من 100٪ فالرقم هو الحد الأدنى.</li>"
    "<li>تقيس الأداة مساحة المياه السطحية فقط، وليس العمق أو التصريف. أرقام التصريف التي تدخلها تُكتب في التقرير وسجل محلي، ولا يُحسب منها شيء.</li>"
    "<li><b>الرادار (Sentinel-1)</b> يرى خلال الغيوم، لكنه قد يحسب الأرض الملساء ماءً وقد لا يرى الماء تحت النخيل. راجع نتيجته قبل اعتمادها.</li>"
    "<li>لا حد لطول المقطع: يُحلَّل المقطع الطويل على أجزاء ثم تُدمج النتائج في تقرير واحد كامل.</li>"
    "<li>لقياس الدقة الفعلية أدخل (من الخيارات المتقدمة) <b>طبقة مضلعات مرجعية للغمر</b> مرسومة يدوياً.</li></ul></div>")


class FloodChangeAlgorithm(QgsProcessingAlgorithm):
    RIVER, START, END = "RIVER", "START", "END"
    B0, B1, E0, E1 = "BASELINE_START", "BASELINE_END", "EVENT_START", "EVENT_END"
    BUFFER, MINVALID, METHOD, IMPROVED, MAXBASE = "BUFFER", "MIN_VALID", "METHOD", "IMPROVED_MASK", "MAX_BASELINE_DATES"
    MAXEVENT = "MAX_EVENT_DATES"
    MODE, CLIP, OPENPDF = "STRETCH_MODE", "CLIP_TO_AREA", "OPEN_PDF"
    AOI_EXT, AOI_LAYER, BASEPOLY, VALID = "STUDY_EXTENT", "STUDY_LAYER", "BASELINE_POLYGONS", "VALIDATION_POLYGONS"
    ASSETS = "OWN_ASSET_LAYERS"
    BASESRC, CONFIRM, MASKS = "BASELINE_SOURCE", "CONFIRM_LONG", "EXCLUDE_GROUND"
    SENSOR, RELEASE, SYRIA, FLOWDATE, FLOWSRC = "SENSOR", "HADITHA_RELEASE", "SYRIA_INFLOW", "FLOW_DATE", "FLOW_SOURCE"
    LOAD, SAVEPROJ, TRUECOLOR, OUT, MAKEPDF = "LOAD_RESULTS", "SAVE_PROJECT", "TRUECOLOR", "OUTPUT_DIR", "MAKE_PDF"
    O_RUN, O_REPORT, O_CSV, O_QGZ, O_KM2, O_DUNAM, O_PDF = "RUN_FOLDER", "REPORT", "STATS_CSV", "PROJECT", "NEW_KM2", "NEW_DUNAM", "REPORT_PDF"

    def tr(self, s):
        return QCoreApplication.translate("EuphratesFloodMonitor", s)

    def createInstance(self):
        return FloodChangeAlgorithm()

    def name(self):
        return "floodchange"

    def displayName(self):
        return self.tr("2. Inundation change along a river (Sentinel-2 or Sentinel-1) | تحليل الغمر على النهر")

    def group(self):
        return self.tr("Inundation monitoring")

    def groupId(self):
        return "floodmonitoring"

    def shortHelpString(self):
        return AR_HELP + self.tr(
            "<hr><p><b>English.</b> Compares a <b>baseline</b> (stored August reference, or your own water polygons) with a "
            "<b>flood-event period</b> (at most 31 days) using Sentinel-2 (optical) or Sentinel-1 (radar, through clouds) and measures the newly inundated surface-water area. "
            "Choose the stretch by two points, or draw the study area (rectangle or polygon); results are clipped to it. "
            "Outputs: an Arabic two-page PDF report and editable layout template, HTML report, CSV/Excel, GeoTIFF, GeoPackage and a .qgz. "
            "Cloud and shadow pixels are 'unobserved', never dry land. It measures water extent only, not depth or discharge.</p>")

    def _add(self, p, ar, hint=None, advanced=False):
        """Label = English line + Arabic line; the Arabic hint is shown as the tooltip/help of the field."""
        p.setDescription(p.description() + "\n" + ar)
        if hint and hasattr(p, "setHelp"):
            p.setHelp(hint)
        if advanced:
            p.setFlags(p.flags() | QgsProcessingParameterDefinition.FlagAdvanced)
        self.addParameter(p)
        return p

    def initAlgorithm(self, config=None):
        A = self._add
        A(QgsProcessingParameterEnum(self.MODE, self.tr("How to choose the study area"), STRETCH_MODES, defaultValue=0), "طريقة تحديد منطقة الدراسة",
          "الأسهل: نقطتان على النهر. أو ارسم مستطيلاً/مضلعاً حول المنطقة التي تهمك.")
        A(QgsProcessingParameterPoint(self.START, self.tr("Upstream point: click it near the river"),
                                      optional=True), "نقطة البداية (أعلى النهر): اضغط قرب النهر",
          "اضغط زر الفأرة على الخريطة قرب النهر؛ تُنقل النقطة تلقائياً إلى خط النهر.")
        A(QgsProcessingParameterPoint(self.END, self.tr("Downstream point: click it near the river"),
                                      optional=True), "نقطة النهاية (أسفل النهر): اضغط قرب النهر",
          "أي طول مسموح. إن زاد عن 40 كم يُحلَّل المقطع على أجزاء (أبطأ) ويُدمج في تقرير واحد.")
        A(QgsProcessingParameterExtent(self.AOI_EXT, self.tr("Study area: draw a rectangle on the map"), optional=True),
          "منطقة الدراسة: ارسم مستطيلاً على الخريطة", "في طريقة «ارسم منطقة الدراسة»: اضغط على الأيقونة بجانب الحقل ثم «رسم على اللوحة» وارسم مستطيلاً حول المنطقة. "
          "النتائج تُقصّ على هذا المستطيل.")
        A(QgsProcessingParameterFeatureSource(self.AOI_LAYER, self.tr("Study area: or choose a polygon layer"), [QgsProcessing.TypeVectorPolygon], optional=True),
          "أو اختر طبقة مضلع (يُفضَّل على المستطيل إن وُجد)", "إن كانت لديك طبقة مضلع لمنطقة الدراسة اخترها هنا (يمكن تحديد عنصر منها فقط).")
        A(QgsProcessingParameterVectorLayer(self.RIVER, self.tr("Other river line layer (leave empty to use the bundled Euphrates)"),
                                            [QgsProcessing.TypeVectorLine], optional=True), "خط نهر آخر (اتركه فارغاً لاستخدام نهر الفرات الجاهز)",
          "اختياري: إن كان لديك خط وسطي آخر للنهر اخترْه هنا، وإلا يُستخدم نهر الفرات المرفق.")
        A(QgsProcessingParameterEnum(self.SENSOR, self.tr("Satellite"), SENSOR_LABELS, defaultValue=0), "القمر الصناعي",
          "إذا كان أسبوع الغمر غائماً اختر الرادار. للرادار تُقارَن كل صورة بصور من المدار نفسه (فترة المقارنة أدناه، الافتراضي آب 2026).")
        for key, label, ar, hint, d in (
                (self.B0, "Baseline period: start (if downloaded, or radar)", "بداية فترة المقارنة (عند التنزيل أو الرادار)", "تُستخدم إن اخترت تنزيل صور المقارنة، ومع الرادار دائماً.", _dt(2026, 8, 1)),
                (self.B1, "Baseline period: end", "نهاية فترة المقارنة", "", _dt(2026, 8, 31)),
                (self.E0, "Inundation period: start (window of at most 31 days)", "بداية الغمر (نافذة حتى 31 يوماً)", "تاريخ بدء الفترة التي تبحث فيها عن الغمر. يجوز أن تكون قبل تاريخ المرجع.", _default_event()[0]),
                (self.E1, "Inundation period: end", "نهاية الغمر", "لا تتجاوز الفترة 31 يوماً؛ يُختار أنظف تاريخ داخلها.", _default_event()[1])):
            A(QgsProcessingParameterDateTime(key, self.tr(label), type=QgsProcessingParameterDateTime.Date, defaultValue=d), ar, hint,
              advanced=key in (self.B0, self.B1))
        for key, label, ar, hint in (
                (self.RELEASE, "Haditha dam release, m3/s (optional)", "إطلاق سد حديثة م³/ثا (اختياري)", "رقم تدخله أنت من الجهة المختصة. يُكتب في التقرير وسجل التصريف، ولا يُحسب منه شيء."),
                (self.SYRIA, "Inflow from Syria, m3/s (optional)", "الوارد من سوريا م³/ثا (اختياري)", "حسب محطة القياس المعتمدة لديكم.")):
            A(QgsProcessingParameterNumber(key, self.tr(label), QgsProcessingParameterNumber.Double, None, True, 0.0, 100000.0), ar, hint)
        A(QgsProcessingParameterString(self.FLOWDATE, self.tr("Date of the discharge figures (optional)"), optional=True),
          "تاريخ رقم التصريف (اختياري)", "مثال: 2026-12-12")
        A(QgsProcessingParameterString(self.FLOWSRC, self.tr("Source of the discharge figures (optional)"), optional=True),
          "مصدر رقم التصريف (اختياري)", "من أين جاء الرقم، مثلاً اسم الدائرة أو المحطة.")
        A(QgsProcessingParameterNumber(self.BUFFER, self.tr("Corridor width on each side of the river (m)"),
                                       QgsProcessingParameterNumber.Double, 1000.0, minValue=50.0, maxValue=20000.0), "عرض الشريط على كل جانب من النهر (م)",
          "المنطقة التي تُحلَّل حول النهر. 1000 م مناسبة غالباً؛ وسّعها إذا امتد الغمر بعيداً.")
        A(QgsProcessingParameterBoolean(self.CONFIRM, self.tr("Ask me before a long run"), defaultValue=True), "اسألني قبل تشغيل مقطع طويل",
          "عند اختيار مقطع أطول من 40 كم تظهر رسالة بالطول والزمن المتوقع لتؤكد المتابعة.")
        A(QgsProcessingParameterBoolean(self.CLIP, self.tr("Clip the results to the drawn area (otherwise the whole river stretch is analysed)"), defaultValue=False),
          "قصّ النتائج على المنطقة المرسومة", "افتراضياً يُحلَّل مقطع النهر كاملاً بين موضعي القطع. فعّله لحساب الغمر داخل المستطيل/المضلع فقط.", advanced=True)
        A(QgsProcessingParameterNumber(self.MAXEVENT, self.tr("Inundation dates to compare (1 to 6)"), QgsProcessingParameterNumber.Integer, 3, minValue=1, maxValue=6),
          "عدد تواريخ الغمر للمقارنة (1 إلى 6)", "كلما زاد العدد زادت المقارنة بين التواريخ في التقرير لكن يطول التشغيل.")
        A(QgsProcessingParameterEnum(self.BASESRC, self.tr("Baseline source"), BASELINE_LABELS, defaultValue=0), "مصدر المقارنة (قبل الغمر)",
          "الافتراضي: الخريطة المرجعية المخزّنة لمياه النهر في آب. لا حاجة لتنزيل صور إضافية.", advanced=True)
        A(QgsProcessingParameterVectorLayer(self.BASEPOLY, self.tr("Your own baseline water polygons (optional)"), [QgsProcessing.TypeVectorPolygon], optional=True),
          "مضلعات مياه مرجعية من عندك (اختياري)", "إن كانت لديك مضلعات للمياه الطبيعية للنهر تُستخدم مباشرة كمرجع، دون تنزيل أي صور.", advanced=True)
        A(QgsProcessingParameterVectorLayer(self.VALID, self.tr("Reference inundation polygons to measure accuracy (optional)"), [QgsProcessing.TypeVectorPolygon], optional=True),
          "طبقة مرجعية للتحقق من الدقة (اختياري)", "مضلعات الغمر المرسومة يدوياً أو من مصدر آخر. تُقارَن بنتيجة الأداة ويُحسب الاسترجاع والدقة في التقرير.", advanced=True)
        A(QgsProcessingParameterMultipleLayers(self.ASSETS, self.tr("Own layers that matter: pumps, levees, roads, bridges (optional)"),
                                               QgsProcessing.TypeVectorAnyGeometry, optional=True),
          "طبقات المديرية: مضخات، سداد، طرق، جسور (اختياري)",
          "الموقع المغمور القريب من منشأة في هذه الطبقات يصير أولوية عالية. تُنسخ إلى مجلد النتيجة على حاسوبك.")
        A(QgsProcessingParameterBoolean(self.MASKS, self.tr("Leave out high ground, steep slopes and built-up land"), defaultValue=True),
          "استبعاد الأرض المرتفعة والمنحدرات والعمران", "يزيل مياهاً كاذبة (أسطح، خزانات، أرض داكنة) بعيدة عن النهر.", advanced=True)
        A(QgsProcessingParameterNumber(self.MINVALID, self.tr("Minimum valid coverage for a date to be used (%)"), QgsProcessingParameterNumber.Double, 10.0, minValue=0.0, maxValue=100.0),
          "أقل نسبة رصد صالح لاعتماد التاريخ (٪)", "", advanced=True)
        A(QgsProcessingParameterEnum(self.METHOD, self.tr("Water classification method"), METHOD_LABELS, defaultValue=0), "طريقة تصنيف المياه", "اتركها على الافتراضي.", advanced=True)
        A(QgsProcessingParameterBoolean(self.IMPROVED, self.tr("Improved cloud mask (grow by 3 pixels)"), defaultValue=False), "قناع غيوم موسّع", "", advanced=True)
        A(QgsProcessingParameterNumber(self.MAXBASE, self.tr("Baseline dates to download (0 = all; download mode only)"), QgsProcessingParameterNumber.Integer, 6, minValue=0, maxValue=60),
          "عدد تواريخ المقارنة عند التنزيل", "", advanced=True)
        A(QgsProcessingParameterBoolean(self.TRUECOLOR, self.tr("Export true-colour imagery (larger output)"), defaultValue=True), "تصدير صورة الألوان الطبيعية (حجم أكبر)", "", advanced=True)
        A(QgsProcessingParameterBoolean(self.MAKEPDF, self.tr("Create the Arabic PDF report and layout template"), defaultValue=True),
          "إنشاء تقرير PDF عربي وقالب التقرير", "يُضاف القالب إلى مدير التخطيطات في مشروعك لتعدّله وتصدّره من جديد.", advanced=True)
        A(QgsProcessingParameterBoolean(self.OPENPDF, self.tr("Open the Arabic PDF report when finished (the panel makes the English one)"), defaultValue=True),
          "افتح تقرير PDF العربي عند الانتهاء", "يُفتح التقرير مباشرة ببرنامج قراءة PDF لديك.", advanced=True)
        A(QgsProcessingParameterBoolean(self.LOAD, self.tr("Add results to the current project"), defaultValue=True), "إضافة النتائج إلى المشروع الحالي", "", advanced=True)
        A(QgsProcessingParameterBoolean(self.SAVEPROJ, self.tr("Also save a QGIS project (.qgz) in the results folder"), defaultValue=True), "حفظ مشروع QGIS مع النتائج", "", advanced=True)
        A(QgsProcessingParameterFolderDestination(self.OUT, self.tr("Output folder (a new run folder is created inside)"), defaultValue=default_output_dir()),
          "مجلد حفظ النتائج (يُنشأ فيه مجلد جديد لكل تشغيل)",
          "يُقترح مجلد «flood_results» بجانب مشروعك إن كان محفوظاً، وإلا مجلد المستندات. يمكنك تغييره. كل شيء يُحفظ داخل مجلد التشغيل: التقرير، الجداول، الخرائط، المشروع.")
        self.addOutput(QgsProcessingOutputFolder(self.O_RUN, self.tr("Run folder")))
        self.addOutput(QgsProcessingOutputHtml(self.O_REPORT, self.tr("HTML report")))
        self.addOutput(QgsProcessingOutputFile(self.O_PDF, self.tr("Arabic PDF report")))
        self.addOutput(QgsProcessingOutputFile(self.O_CSV, self.tr("Section statistics (CSV)")))
        self.addOutput(QgsProcessingOutputFile(self.O_QGZ, self.tr("QGIS project")))
        self.addOutput(QgsProcessingOutputNumber(self.O_KM2, self.tr("Newly inundated area, total (km2)")))
        self.addOutput(QgsProcessingOutputNumber(self.O_DUNAM, self.tr("Newly inundated area, total (dunam)")))

    # ------------------------------------------------------------ study area
    def _study_area_wkt(self, parameters, context):
        ll = QgsCoordinateReferenceSystem("EPSG:4326")
        src = self.parameterAsSource(parameters, self.AOI_LAYER, context)
        if src is not None:
            tr = QgsCoordinateTransform(src.sourceCrs(), ll, context.transformContext())
            geoms = []
            for f in src.getFeatures():
                g = QgsGeometry(f.geometry())
                if not g.isNull():
                    g.transform(tr)
                    geoms.append(g)
            if geoms:
                return QgsGeometry.unaryUnion(geoms).asWkt()
        ext = self.parameterAsExtent(parameters, self.AOI_EXT, context, ll)
        if ext is not None and not ext.isNull() and not ext.isEmpty():
            return QgsGeometry.fromRect(ext).asWkt()
        return None

    @staticmethod
    def _export_layer(layer, path, name, context):
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName, opts.layerName = "GPKG", name
        res = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(path), context.transformContext(), opts)
        if res[0] != QgsVectorFileWriter.NoError:
            raise QgsProcessingException("Could not read the layer: " + str(res[1]))

    @staticmethod
    def _point_set(parameters, key):
        v = parameters.get(key)
        return v is not None and str(v).strip() not in ("", "None", "NULL")

    ERRORS_AR = [
        ("No Sentinel-1 scenes found", "لا توجد صور رادار في هذه الفترة. وسّع فترة الغمر."),
        ("No baseline Sentinel-1 image", "لا توجد صورة رادار للمقارنة من المدار نفسه. اختر تاريخ مقارنة آخر."),
        ("No Sentinel-2 scenes found", "لا توجد صور Sentinel-2 في هذه الفترة. وسّع فترة الغمر أو غيّرها."),
        ("The inundation period is", "فترة الغمر أطول من 31 يوماً. اختر شهراً أو أقل."),
        ("is in the future", "التاريخ في المستقبل: لا توجد صور بعد. غيّر التاريخ."),
        ("do not touch the river corridor", "المستطيل لا يلامس النهر. ارسمه فوق النهر."),
        ("does not contain the river", "المستطيل لا يحوي النهر. ارسمه فوق نهر الفرات."),
        ("not connected along the mapped river", "النقطتان ليستا على المجرى الرئيسي نفسه. انقر قرب المجرى الرئيسي."),
        ("from the river", "إحدى النقطتين بعيدة عن النهر. انقر أقرب إلى الفرات."),
        ("engine stopped without a result", "توقف محرك التحليل. تأكد من الإنترنت ثم أعد التشغيل. إن نام الحاسوب أثناء العمل أعد التشغيل."),
        ("engine was not found", "لم يُعثر على محرك التحليل. أعد تشغيل Install_Tool.bat."),
    ]

    def _explain(self, msg):
        """English engine message plus an Arabic line when the cause is a known one."""
        for key, ar in self.ERRORS_AR:
            if key in msg:
                return ar + "\n" + msg
        return msg

    # ------------------------------------------------------------ ask before a long run
    def _estimate_km(self, parameters, context):
        """Approximate length in km that the chosen mode will analyse (None if unknown)."""
        mode = self.parameterAsEnum(parameters, self.MODE, context)
        ll, utm = QgsCoordinateReferenceSystem("EPSG:4326"), QgsCoordinateReferenceSystem("EPSG:32638")
        tr = QgsCoordinateTransform(ll, utm, context.transformContext())
        try:
            if mode == 0:
                a = tr.transform(self.parameterAsPoint(parameters, self.START, context, ll))
                b = tr.transform(self.parameterAsPoint(parameters, self.END, context, ll))
                return a.distance(b) / 1000.0 * 1.3
            if mode == 1:
                wkt = self._study_area_wkt(parameters, context)
                if wkt:
                    g = QgsGeometry.fromWkt(wkt)
                    g.transform(tr)
                    bb = g.boundingBox()
                    return max(bb.width(), bb.height()) / 1000.0
        except Exception:
            return None
        return None

    def prepareAlgorithm(self, parameters, context, feedback):
        """Main thread, before the run: for a long stretch, show the length and ask whether to go on."""
        from . import engine_loader
        if not getattr(engine_loader, "_READY", False):               # the Python packages the engine needs (checked once per session)
            from .requirements_dialog import ensure_requirements
            from qgis.PyQt.QtWidgets import QApplication
            if not ensure_requirements(QApplication.activeWindow()):        # offers to install what is missing
                feedback.reportError(engine_loader.install_hint(engine_loader.missing_packages()), False)
                return False
            engine_loader._READY = True
        try:
            if not self.parameterAsBool(parameters, self.CONFIRM, context):
                return True
            km = self._estimate_km(parameters, context)
            if km is None or km <= MAX_STRETCH_KM + 0.5:
                return True
            from qgis.PyQt.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance()
            if not isinstance(app, QApplication):
                return True
            n = int(km // 10) + 1
            mins = n * 1.5
            t = f"{mins / 60:.1f} ساعة" if mins >= 90 else f"{mins:.0f} دقيقة"
            mode = self.parameterAsEnum(parameters, self.MODE, context)
            what = T("المقطع الذي حددته طويل.", "The stretch you chose is long.")
            box = QMessageBox(QApplication.activeWindow())
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle(T("تحليل مقطع طويل", "Long stretch"))
            box.setText(what + "\n\n" + T(f"الطول التقريبي: {km:.0f} كم ({n} قطاعاً).\n"
                        "سيُحلَّل على أجزاء (40 كم لكل جزء) ثم يُدمج في تقرير عربي واحد كامل.\n"
                        f"الزمن المتوقع: نحو {t} (أسرع عند توفر الصور المخزّنة). لا تُغلق QGIS ولا تُدخل الحاسوب في السكون.\n\n"
                        "هل تريد المتابعة؟",
                        f"About {km:.0f} km ({n} sections).\n"
                        "It is analysed in parts of 40 km and merged into one Arabic report.\n"
                        f"Expected time: about {t.replace('دقيقة', 'minutes').replace('ساعة', 'hours')} (faster with stored images). "
                        "Keep QGIS open and the computer awake.\n\nContinue?"))
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            box.setDefaultButton(QMessageBox.No)
            box.button(QMessageBox.Yes).setText(T("نعم، تابع", "Yes, continue"))
            box.button(QMessageBox.No).setText(T("لا، ألغِ", "No, cancel"))
            if box.exec() != QMessageBox.Yes:
                feedback.reportError("Cancelled by the user before the run. | أُلغي التشغيل.", False)
                return False
        except Exception:
            return True
        return True

    # ------------------------------------------------------------ validation
    def checkParameterValues(self, parameters, context):
        d = lambda k: self.parameterAsDateTime(parameters, k, context).date()
        if d(self.E0) > d(self.E1):
            return False, self.tr("Event start date is after the event end date. | تاريخ بداية الغمر بعد تاريخ نهايته.")
        if (d(self.E1).toJulianDay() - d(self.E0).toJulianDay()) + 1 > MAX_EVENT_DAYS:
            return False, self.tr("The inundation period is longer than 31 days. Choose a window of one month at most. | فترة الغمر أطول من 31 يوماً؛ اختر شهراً أو أقل.")
        # The stored August reference may be older or newer than the flood: only a downloaded baseline must not overlap it.
        if self.parameterAsEnum(parameters, self.BASESRC, context) == 2:
            if d(self.B0) > d(self.B1):
                return False, self.tr("Baseline start date is after the baseline end date.")
            if d(self.B0) <= d(self.E1) and d(self.E0) <= d(self.B1):
                return False, self.tr("The downloaded baseline period overlaps the inundation period. | فترة المقارنة تتداخل مع فترة الغمر.")
        if SENSORS[self.parameterAsEnum(parameters, self.SENSOR, context)] != "s2" and self.parameterAsEnum(parameters, self.BASESRC, context) != 2:
            if d(self.B0) <= d(self.E1) and d(self.E0) <= d(self.B1):
                return False, self.tr("Radar needs comparison images outside the flood period: choose another comparison. | الرادار يحتاج صور مقارنة خارج فترة الغمر: اختر تاريخ مقارنة.")
        mode = self.parameterAsEnum(parameters, self.MODE, context)
        if mode == 0 and not (self._point_set(parameters, self.START) and self._point_set(parameters, self.END)):
            return False, self.tr("Click the two points on the river (upstream and downstream). | انقر النقطتين على النهر (البداية والنهاية).")
        if mode == 1 and not self._study_area_wkt(parameters, context):
            return False, self.tr("Draw the study area (a rectangle) or choose a polygon layer. | ارسم منطقة الدراسة (مستطيلاً) أو اختر طبقة مضلع.")
        return super().checkParameterValues(parameters, context)

    def _river_km(self, parameters, context, mode):
        """Where the chosen stretch lies along the whole river, in km, only to name the result folder. None if unknown.

        Runs in the tool's background thread, so it uses the context's transforms, not the project's. Every geometry is
        kept in a name while it is read: walking the points of a temporary geometry crashes QGIS."""
        try:
            path = engine_root() / "data" / "euphrates_iraq_route.gpkg"
            route = QgsVectorLayer(f"{path}|layername=river_route", "route", "ogr")
            utm, ll = QgsCoordinateReferenceSystem("EPSG:32638"), QgsCoordinateReferenceSystem("EPSG:4326")
            feature = next(route.getFeatures())
            line = QgsGeometry(feature.geometry())
            line.transform(QgsCoordinateTransform(route.crs(), utm, context.transformContext()))
            to_utm = QgsCoordinateTransform(ll, utm, context.transformContext())
            if mode == 0:
                places = [QgsGeometry.fromPointXY(self.parameterAsPoint(parameters, k, context, ll)) for k in (self.START, self.END)]
                for g in places:
                    g.transform(to_utm)
            else:
                area = QgsGeometry.fromWkt(self._study_area_wkt(parameters, context))
                area.transform(to_utm)
                inside = line.intersection(area)
                places = []
                for part in inside.asGeometryCollection():
                    points = part.asPolyline()
                    places += [QgsGeometry.fromPointXY(q) for q in points]
            km = [line.lineLocatePoint(g) / 1000.0 for g in places]
            km = [k for k in km if k >= 0]
            return (min(km), max(km)) if km else None
        except Exception:                        # a name without kilometres is still a good name
            return None

    def _flow(self, parameters, context):
        """The discharge figures as typed (None where empty); the engine drops them if no number was given."""
        num = lambda k: self.parameterAsDouble(parameters, k, context) if self._point_set(parameters, k) else None
        txt = lambda k: self.parameterAsString(parameters, k, context).strip() if self._point_set(parameters, k) else ""
        return {"release_m3s": num(self.RELEASE), "syria_m3s": num(self.SYRIA), "date": txt(self.FLOWDATE), "source": txt(self.FLOWSRC)}

    # ------------------------------------------------------------ run
    def processAlgorithm(self, parameters, context, feedback):
        import json
        import queue
        import subprocess
        import threading
        import time

        out_dir = Path(self.parameterAsString(parameters, self.OUT, context) or default_output_dir())
        out_dir.mkdir(parents=True, exist_ok=True)
        pd_ = lambda k: self.parameterAsDateTime(parameters, k, context).date().toString("yyyy-MM-dd")
        event = (pd_(self.E0), pd_(self.E1))
        mode = self.parameterAsEnum(parameters, self.MODE, context)
        own_river = mode == 0 and self.parameterAsVectorLayer(parameters, self.RIVER, context) is not None
        run_name = engine_module("storage").result_name(
            out_dir, event, SENSORS[self.parameterAsEnum(parameters, self.SENSOR, context)],
            None if own_river else self._river_km(parameters, context, mode))
        request = {
            "config": {
                "baseline": [pd_(self.B0), pd_(self.B1)], "event": list(event),
                "buffer_m": self.parameterAsDouble(parameters, self.BUFFER, context),
                "min_valid_cover_pct": self.parameterAsDouble(parameters, self.MINVALID, context),
                "baseline_source": BASELINE_SOURCES[self.parameterAsEnum(parameters, self.BASESRC, context)],
                "allow_long": True,
                "sensor": SENSORS[self.parameterAsEnum(parameters, self.SENSOR, context)],
                "flow": self._flow(parameters, context),
                "masks": {"use_terrain": self.parameterAsBool(parameters, self.MASKS, context),
                          "use_builtup": self.parameterAsBool(parameters, self.MASKS, context)},
                "max_dates_baseline": self.parameterAsInt(parameters, self.MAXBASE, context) or None,
                "max_dates_event": self.parameterAsInt(parameters, self.MAXEVENT, context),
                "export_truecolor": self.parameterAsBool(parameters, self.TRUECOLOR, context),
                "water": {"method": METHODS[self.parameterAsEnum(parameters, self.METHOD, context)]},
                "cloud": {"improved": self.parameterAsBool(parameters, self.IMPROVED, context)},
                "out_dir": str(out_dir), "run_name": run_name},
            "river": None,
            "scope": {"mode": "whole"},
            "long": True}                                  # a stretch longer than 40 km is run in parts and merged

        # custom river: export the QGIS layer to a file the engine process can read (the engine does the snapping)
        layer = self.parameterAsVectorLayer(parameters, self.RIVER, context)
        aoi = self._study_area_wkt(parameters, context)
        if aoi:
            request["config"]["aoi_wkt"] = aoi
        if mode == 1:
            layer = None
            request["scope"] = {"mode": "from_aoi", "aoi_wkt": aoi, "clip": self.parameterAsBool(parameters, self.CLIP, context)}
            request["config"]["route_path"] = str(engine_root() / "data" / "euphrates_iraq_route.gpkg")
            request["config"]["route_layer"] = "river_route"
            feedback.pushInfo("Study area given: the river stretch from its upper cut to its lower cut through the area is analysed.")
        for key, cfg_key, nm in ((self.BASEPOLY, "baseline_polygon", "baseline_input"), (self.VALID, "validation_path", "validation_input")):
            lyr = self.parameterAsVectorLayer(parameters, key, context)
            if lyr is not None:
                inp = out_dir / run_name / "input"
                inp.mkdir(parents=True, exist_ok=True)
                self._export_layer(lyr, inp / f"{nm}.gpkg", nm, context)
                request["config"][cfg_key] = str(inp / f"{nm}.gpkg")
                request["config"]["baseline_polygon_layer" if key == self.BASEPOLY else "validation_layer"] = nm
        mine = self.parameterAsLayerList(parameters, self.ASSETS, context)
        if mine:
            from . import own_layers
            try:
                request["config"]["assets"] = own_layers.export(mine, out_dir / run_name / "input", context)
            except OSError as e:
                raise QgsProcessingException(str(e))
        if mode == 0 and layer is None:
            ll = QgsCoordinateReferenceSystem("EPSG:4326")
            p0 = self.parameterAsPoint(parameters, self.START, context, ll)
            p1 = self.parameterAsPoint(parameters, self.END, context, ll)
            request["river"] = {"path": str(engine_root() / "data" / "euphrates_osm.gpkg"), "layer": None, "network": True,
                                "start": [p0.x(), p0.y()], "end": [p1.x(), p1.y()]}
        elif layer is not None:
            inp = out_dir / run_name / "input"
            inp.mkdir(parents=True, exist_ok=True)
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName, opts.layerName = "GPKG", "river_input"
            res = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(inp / "river_input.gpkg"), context.transformContext(), opts)
            if res[0] != QgsVectorFileWriter.NoError:
                raise QgsProcessingException(self.tr("Could not read the river layer: ") + str(res[1]))
            ll = QgsCoordinateReferenceSystem("EPSG:4326")
            p0 = self.parameterAsPoint(parameters, self.START, context, ll)
            p1 = self.parameterAsPoint(parameters, self.END, context, ll)
            request["river"] = {"path": str(inp / "river_input.gpkg"), "layer": "river_input", "network": True,
                                "start": [p0.x(), p0.y()], "end": [p1.x(), p1.y()]}
        (out_dir / "_tmp").mkdir(exist_ok=True)
        req_file = out_dir / "_tmp" / f"{run_name}_request.json"
        req_file.write_text(json.dumps(request, indent=2), encoding="utf-8")

        try:
            root = engine_root()
            cmd = [str(python_executable()), "-m", "engine.run_cli", str(req_file)]
            env = subprocess_env(root)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        feedback.pushInfo("Starting the analysis engine in a separate process (keeps QGIS responsive and stable).")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", creationflags=flags)
        q_out, q_err = queue.Queue(), []

        def pump(stream, sink):
            for line in iter(stream.readline, ""):
                sink.put(line) if isinstance(sink, queue.Queue) else sink.append(line)

        threading.Thread(target=pump, args=(proc.stdout, q_out), daemon=True).start()
        threading.Thread(target=pump, args=(proc.stderr, q_err), daemon=True).start()

        seen, final, error, done = set(), None, None, 0.0
        while True:
            if feedback.isCanceled():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                feedback.pushInfo(self.tr("Cancelled. The analysis was stopped and no outputs were completed for this run."))
                return {}
            try:
                line = q_out.get(timeout=0.25)
            except queue.Empty:
                if proc.poll() is not None and q_out.empty():
                    break
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("type") == "state":                  # stage, section and image counts, for the panel
                send = getattr(feedback, "state", None)
                if send:
                    send(msg)
                elif msg.get("kind") == "image":
                    feedback.pushInfo(f"image {msg['i']}/{msg['n']} ({msg['day']}): {msg['source']}")
            elif msg.get("type") == "progress":
                done = max(done, min(float(msg.get("fraction", 0)), 1.0))     # never steps back
                feedback.setProgress(int(done * 100))
                text = msg.get("message", "")
                feedback.setProgressText(text)
                if text.startswith("WARNING:"):
                    feedback.pushWarning(text[8:].strip())
                elif text not in seen and not text.startswith(("baseline: reading", "event: reading")):
                    seen.add(text)
                    feedback.pushInfo(text)
            elif msg.get("type") == "result":
                final = msg
            elif msg.get("type") == "error":
                error = msg.get("message")
        proc.wait()
        if error:
            raise QgsProcessingException(self._explain(error))
        if final is None:
            tail = "".join(q_err)[-1500:]
            raise QgsProcessingException(self._explain(self.tr("The analysis engine stopped without a result. Details: ") + tail))

        status = final["status"]
        for m in final.get("messages", []):
            (feedback.reportError(m, False) if status == "future" else feedback.pushWarning(m))
        if status == "future":
            return {self.O_RUN: final["run_dir"]}
        if status == "cancelled":
            return {}
        if status != "ok":
            raise QgsProcessingException(" ".join(final.get("messages", [])) or self.tr("No section could be analysed."))
        c = final["corridor"]
        feedback.pushInfo(f"Newly inundated (best date, cloud gaps filled): {c['newly_inundated_area_km2_filled']:.3f} km2 "
                          f"({c['newly_inundated_area_dunam_filled']:.0f} dunam); of which not near the threshold: "
                          f"{c['newly_inundated_confident_area_km2_filled']:.3f} km2. Covered in both periods: "
                          f"{c['valid_coverage_pct_filled']:.1f}%. Best single date only: {c['newly_inundated_area_km2']:.3f} km2 "
                          f"({c['valid_coverage_pct']:.1f}% covered).")
        feedback.pushInfo(f"النتيجة: المساحة المغمورة حديثاً {c['newly_inundated_area_km2_filled']:.3f} كم² ({c['newly_inundated_area_dunam_filled']:.0f} دونم)، "
                          f"نسبة الرصد الواضح {c['valid_coverage_pct_filled']:.1f}٪. التقرير العربي PDF في مجلد report داخل مجلد التشغيل.")
        for f in final.get("flags", []):
            feedback.pushWarning(f)
        run_dir = Path(final["run_dir"])
        self._run_dir, self._group = run_dir, f"Inundation change {event[0]} to {event[1]}"
        self._save_proj = self.parameterAsBool(parameters, self.SAVEPROJ, context)
        self._make_pdf = self.parameterAsBool(parameters, self.MAKEPDF, context)
        self._open_pdf = self.parameterAsBool(parameters, self.OPENPDF, context)
        for d in (final.get("extras") or {}).get("by_date", []):
            feedback.pushInfo(f"{d['date']}: new inundation {d['new_km2']:.3f} km2, inundation water {d['event_water_km2']:.3f} km2, observed {d['observed_pct']:.0f}%")
        acc = (final.get("extras") or {}).get("accuracy")
        if acc:
            feedback.pushInfo(f"Estimated range (+/- half a pixel on the boundary): {acc['low_km2']:.3f} to {acc['high_km2']:.3f} km2.")
        self._outputs = {self.O_RUN: str(run_dir), self.O_REPORT: final["files"]["report"],
                         self.O_CSV: str(run_dir / "tables" / "section_statistics.csv"),
                         self.O_KM2: c["newly_inundated_area_km2_filled"], self.O_DUNAM: c["newly_inundated_area_dunam_filled"]}
        if self.parameterAsBool(parameters, self.LOAD, context):
            for spec in styling.layer_specs(run_dir):
                det = QgsProcessingContext.LayerDetails(spec["title"], context.project(), spec["key"])
                det.layerSortKey = int(spec["rank"])         # load order = drawing order (rank 0 = bottom)
                det.setPostProcessor(styling.keep(styling.FloodStylePostProcessor(spec, self._group)))
                context.addLayerToLoadOnCompletion(spec["source"], det)
        return dict(self._outputs)

    def postProcessAlgorithm(self, context, feedback):
        """Main thread: write the stand-alone project (QgsProject must not be created off the main thread)."""
        out = dict(getattr(self, "_outputs", {}))
        summ = Path(getattr(self, "_run_dir", "") or ".") / "report" / "summary.json"
        if getattr(self, "_make_pdf", False) and summ.exists():
            try:
                from . import report_layout
                r = report_layout.add_and_export(context.project() or QgsProject.instance(), self._run_dir, summ, feedback.pushInfo)
                if r.get("pdf"):
                    out[self.O_PDF] = r["pdf"]
                    if getattr(self, "_open_pdf", False):
                        from qgis.PyQt.QtCore import QUrl
                        from qgis.PyQt.QtGui import QDesktopServices
                        QDesktopServices.openUrl(QUrl.fromLocalFile(r["pdf"]))
                feedback.pushInfo(f"Report layout '{r['layout']}' added to the project (Project > Layout Manager); template: {r['template']}")
            except Exception as e:  # the analysis outputs stay valid without the PDF
                feedback.pushWarning(f"Could not create the PDF report: {e}")
        if getattr(self, "_save_proj", False) and getattr(self, "_run_dir", None):
            try:
                out[self.O_QGZ] = styling.write_project(self._run_dir, Path(self._run_dir) / "flood_change.qgz", self._group)
                feedback.pushInfo(f"QGIS project saved: {out[self.O_QGZ]}")
            except Exception as e:  # a failed project file must not lose the analysis
                feedback.pushWarning(f"Could not write the .qgz project: {e}")
        return out
