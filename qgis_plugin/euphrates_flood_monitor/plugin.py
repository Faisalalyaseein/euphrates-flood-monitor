from qgis.core import QgsApplication
from qgis.PyQt.QtWidgets import QAction, QMessageBox

from .provider import FloodProvider
from .river_layer import add_bundled_layers, build_start_project


class EuphratesFloodPlugin:
    """Menu entries only. Nothing is added to a project automatically."""

    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.actions = []

    def initProcessing(self):
        self.provider = FloodProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def _add(self, text, slot):
        a = QAction(text, self.iface.mainWindow())
        a.triggered.connect(slot)
        self.iface.addPluginToMenu("Euphrates Flood Monitor", a)
        self.actions.append(a)

    def initGui(self):
        self.initProcessing()
        self._add("Flood change analysis... | تحليل الغمر", self.open_dialog)
        self._add("Check the stretch (no imagery)... | فحص المقطع", lambda: self._run("euphratesflood:stretchpreview"))
        self._add("Start a new flood project (river, basemap, towns) | ابدأ مشروعاً جديداً", self.start_project)
        self._add("Add the Euphrates river to the map | أضف نهر الفرات إلى الخريطة", self.add_river)
        self._add("Check requirements | فحص المتطلبات", self.check_requirements)

    def start_project(self):
        self.iface.newProject()                # asks to save the current project first
        ext = build_start_project()
        if ext is not None:
            self.iface.mapCanvas().setExtent(ext)
        self.iface.mapCanvas().refresh()

    def add_river(self):
        add_bundled_layers()
        self.iface.mapCanvas().zoomToFullExtent()
        self.iface.mapCanvas().refresh()

    def check_requirements(self):
        from .requirements_dialog import ensure_requirements
        from . import engine_loader
        if ensure_requirements(self.iface.mainWindow()):
            engine_loader._READY = True
            QMessageBox.information(self.iface.mainWindow(), "Euphrates Flood Monitor", "Everything the tool needs is installed. | كل المتطلبات موجودة.")

    def _run(self, alg_id):
        from qgis import processing
        processing.execAlgorithmDialog(alg_id)

    def open_dialog(self):
        self._run("euphratesflood:floodchange")

    def unload(self):
        for a in self.actions:
            self.iface.removePluginMenu("Euphrates Flood Monitor", a)
        self.actions = []
        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)
