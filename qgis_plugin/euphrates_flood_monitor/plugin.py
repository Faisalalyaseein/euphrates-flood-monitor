from qgis.core import QgsApplication
from qgis.PyQt.QtWidgets import QAction

from .provider import FloodProvider
from .river_layer import add_bundled_layers


class EuphratesFloodPlugin:
    """Menu entries only. Nothing is added to a project automatically."""

    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.action = None
        self.action_layers = None
        self.action_preview = None

    def initProcessing(self):
        self.provider = FloodProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()
        self.action = QAction("Flood change analysis... | تحليل الغمر", self.iface.mainWindow())
        self.action.triggered.connect(self.open_dialog)
        self.iface.addPluginToMenu("Euphrates Flood Monitor", self.action)
        self.action_preview = QAction("Check the stretch (no imagery)... | فحص المقطع", self.iface.mainWindow())
        self.action_preview.triggered.connect(lambda: self._run("euphratesflood:stretchpreview"))
        self.iface.addPluginToMenu("Euphrates Flood Monitor", self.action_preview)
        self.action_layers = QAction("Add the Euphrates river to the map | أضف نهر الفرات إلى الخريطة", self.iface.mainWindow())
        self.action_layers.triggered.connect(self.add_river)
        self.iface.addPluginToMenu("Euphrates Flood Monitor", self.action_layers)

    def add_river(self):
        add_bundled_layers()
        self.iface.mapCanvas().zoomToFullExtent()
        self.iface.mapCanvas().refresh()

    def _run(self, alg_id):
        from qgis import processing
        processing.execAlgorithmDialog(alg_id)

    def open_dialog(self):
        self._run("euphratesflood:floodchange")

    def unload(self):
        for a in (self.action, self.action_preview, self.action_layers):
            if a:
                self.iface.removePluginMenu("Euphrates Flood Monitor", a)
        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)
