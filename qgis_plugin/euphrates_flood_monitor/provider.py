from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from pathlib import Path


class FloodProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        from .algorithm import FloodChangeAlgorithm
        from .preview import StretchPreviewAlgorithm
        from .river_layer import AddRiverAlgorithm
        self.addAlgorithm(AddRiverAlgorithm())
        self.addAlgorithm(StretchPreviewAlgorithm())
        self.addAlgorithm(FloodChangeAlgorithm())

    def id(self):
        return "euphratesflood"

    def name(self):
        return "Euphrates Inundation Monitor"

    def longName(self):
        return "Euphrates Inundation Monitor (Sentinel-2 inundation change)"

    def icon(self):
        p = Path(__file__).with_name("icon.svg")
        return QIcon(str(p)) if p.exists() else super().icon()
