"""The Euphrates river (and the stored August baseline) as map layers, added only when the user asks.

Nothing is added automatically when QGIS starts: the tool works without the layer (the two points snap to the
river line on their own). The layer is a visual aid for clicking the points, so it comes from the menu entry
"Add the Euphrates river to the map", from the toolbox tool "0. Add the Euphrates river", or from the ready-made start project.
"""
from qgis.core import (QgsBookmark, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsLineSymbol, QgsProcessingAlgorithm,
                       QgsProcessingParameterBoolean, QgsProject, QgsRasterLayer, QgsReferencedRectangle, QgsRectangle,
                       QgsSingleSymbolRenderer, QgsVectorLayer)
from qgis.PyQt.QtCore import QCoreApplication

from .engine_loader import engine_root

RIVER_NAME = "Euphrates river | نهر الفرات (OpenStreetMap)"
BASE_NAME = "Stored baseline water (August) | مياه المرجع المخزّنة"
_TAG = "efm_bundled"


def _style_river(layer):
    layer.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({"color": "#1565c0", "width": "0.9", "capstyle": "round"})))


def add_bundled_layers(project=None, set_crs=True, with_baseline=False):
    """Add the river line (once per project). With set_crs, an EMPTY project is switched to EPSG:32638 (UTM 38N), the system
    the tool analyses in: web basemaps are drawn wrongly in the EPSG:4326 default of a new project.
    Returns the names added."""
    project = project or QgsProject.instance()
    root = engine_root()
    if set_crs and not project.mapLayers():
        project.setCrs(QgsCoordinateReferenceSystem("EPSG:32638"))
    have = {l.customProperty(_TAG) for l in project.mapLayers().values()}
    added, tree = [], project.layerTreeRoot()
    ref = root / "reference" / "baseline_water.tif"
    if with_baseline and "baseline" not in have and ref.exists():
        r = QgsRasterLayer(str(ref), BASE_NAME)
        qml = root / "styles" / "binary_water.qml"
        if r.isValid():
            if qml.exists():
                r.loadNamedStyle(str(qml))
            r.setCustomProperty(_TAG, "baseline")
            project.addMapLayer(r, False)
            tree.insertLayer(0, r).setItemVisibilityChecked(False)
            added.append(BASE_NAME)
    osm = root / "data" / "euphrates_osm.gpkg"
    if "river" not in have and osm.exists():
        v = QgsVectorLayer(str(osm), RIVER_NAME, "ogr")
        if v.isValid():
            _style_river(v)
            v.setCustomProperty(_TAG, "river")
            project.addMapLayer(v, False)
            tree.insertLayer(0, v)
            added.append(RIVER_NAME)
    return added


class AddRiverAlgorithm(QgsProcessingAlgorithm):
    CRS, BASE = "SET_CRS", "WITH_BASELINE"

    def tr(self, s):
        return QCoreApplication.translate("EuphratesFloodMonitor", s)

    def createInstance(self):
        return AddRiverAlgorithm()

    def name(self):
        return "addriver"

    def displayName(self):
        return self.tr("0. Add the Euphrates river to the map | أضف نهر الفرات إلى الخريطة")

    def group(self):
        return self.tr("Inundation monitoring")

    def groupId(self):
        return "floodmonitoring"

    def flags(self):
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading        # touches the project: main thread

    def shortHelpString(self):
        return ('<div dir="rtl" style="text-align:right"><p>تضيف خط نهر الفرات إلى الخريطة لتنقر عليه عند اختيار النقطتين. '
                "الأداة تعمل دون هذه الطبقة (تُسحب النقطتان إلى النهر تلقائياً)، فهي للمساعدة البصرية فقط.</p></div>"
                "<p>Adds the Euphrates line to the map so you can click on it when choosing the two points. The analysis tool works without it "
                "(points snap to the river on their own).</p>")

    def initAlgorithm(self, config=None):
        p = QgsProcessingParameterBoolean(self.CRS, self.tr("Set the project coordinate system to UTM 38N when the project is empty (recommended)\n"
                                                           "اضبط نظام إحداثيات المشروع على UTM 38N إن كان فارغاً (مُوصى به)"), defaultValue=True)
        if hasattr(p, "setHelp"):
            p.setHelp("خرائط الأساس مثل Esri تُرسم بشكل صحيح في هذا النظام، وتنطبق على النهر.")
        self.addParameter(p)
        self.addParameter(QgsProcessingParameterBoolean(self.BASE, self.tr("Also add the stored August baseline water (if built)\n"
                                                                           "أضف أيضاً مياه المرجع المخزّنة (إن وُجدت)"), defaultValue=False))

    def processAlgorithm(self, parameters, context, feedback):
        added = add_bundled_layers(context.project() or QgsProject.instance(), self.parameterAsBool(parameters, self.CRS, context),
                                   self.parameterAsBool(parameters, self.BASE, context))
        feedback.pushInfo("Added: " + ", ".join(added) if added else "The river is already in the project.")
        return {}


# ---------------------------------------------------------------- a ready-made start project (replaces a separate .qgz file)
IMAGERY_URI = ("type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}&zmax=19&zmin=0")
TOWNS = [("Al-Qaim | القائم", 41.0, 34.38), ("Ana | عانة", 41.98, 34.47), ("Haditha | حديثة", 42.36, 34.14),
         ("Heet | هيت", 42.83, 33.64), ("Ramadi | الرمادي", 43.26, 33.43), ("Fallujah | الفلوجة", 43.78, 33.35)]
BOX = 0.18          # half width of a bookmark in degrees (about 20 km). The town positions are approximate: for navigation only.


def build_start_project(project=None):
    """Fill a (new, empty) project: UTM 38N, satellite basemap, the river, the stored August water (hidden), town bookmarks."""
    project = project or QgsProject.instance()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:32638"))
    project.setTitle("Euphrates inundation analysis | تحليل الغمر على نهر الفرات")
    root = engine_root()
    tree = project.layerTreeRoot()
    ima = QgsRasterLayer(IMAGERY_URI, "Imagery (Esri) | صور الأقمار", "wms")
    project.addMapLayer(ima, False)
    tree.addLayer(ima)
    add_bundled_layers(project, set_crs=False, with_baseline=True)
    ll = QgsCoordinateReferenceSystem("EPSG:4326")
    for name, x, y in TOWNS:
        b = QgsBookmark()
        b.setName(name)
        b.setGroup("Towns | المدن")
        b.setExtent(QgsReferencedRectangle(QgsRectangle(x - BOX, y - BOX, x + BOX, y + BOX), ll))
        project.bookmarkManager().addBookmark(b)
    for lyr in project.mapLayers().values():
        if lyr.customProperty(_TAG) == "river":
            ext = QgsCoordinateTransform(lyr.crs(), project.crs(), project).transformBoundingBox(lyr.extent())
            project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(ext, project.crs()))
            return ext
    return None
