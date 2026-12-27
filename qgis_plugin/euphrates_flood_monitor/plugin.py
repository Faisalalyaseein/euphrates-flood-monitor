from pathlib import Path

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox

from .provider import FloodProvider
from .river_layer import add_bundled_layers, build_start_project


class EuphratesFloodPlugin:
    """Menu entries only. Nothing is added to a project automatically."""

    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.actions = []
        self.panel = self.button = self.review = None

    def initProcessing(self):
        self.provider = FloodProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def _add(self, text, slot):
        a = QAction(text, self.iface.mainWindow())
        a.triggered.connect(slot)
        self.iface.addPluginToMenu("Euphrates Inundation Monitor", a)
        self.actions.append(a)

    def initGui(self):
        self.initProcessing()
        self._add("Inundation panel | لوحة تحليل الغمر", self.show_panel)
        self.button = QAction(QIcon(str(Path(__file__).with_name("icon.svg"))), "Inundation panel | لوحة تحليل الغمر", self.iface.mainWindow())
        self.button.triggered.connect(self.show_panel)
        self.iface.addToolBarIcon(self.button)
        self._add("Review and correct a result | مراجعة النتيجة وتصحيحها", lambda: self.show_review())
        self._add("Print a map of a result (A3/A4)... | طباعة خريطة", self.print_map)
        self._add("Advanced options... | خيارات متقدمة", self.open_dialog)
        self._add("Check the stretch (no imagery)... | فحص المقطع", lambda: self._run("euphratesflood:stretchpreview"))
        self._add("Start a new inundation project (river, basemap, towns) | ابدأ مشروعاً جديداً", self.start_project)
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
            QMessageBox.information(self.iface.mainWindow(), "Euphrates Inundation Monitor", "Everything the tool needs is installed. | كل المتطلبات موجودة.")

    def _run(self, alg_id):
        from qgis import processing
        processing.execAlgorithmDialog(alg_id)

    def show_panel(self):
        if self.panel is None:
            from .panel import InundationPanel
            self.panel = InundationPanel(self.iface, self.open_dialog, self.iface.mainWindow(), self.show_review, self._drop_review)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.panel)
        self.panel.show()
        self.panel.raise_()

    def _drop_review(self):
        """The language changed: the review screen is built again the next time it is opened."""
        if self.review:
            self.review.cleanup()
            self.iface.removeDockWidget(self.review)
            self.review.deleteLater()
            self.review = None

    def show_review(self, run_dir=None):
        if self.review is None:
            from .review_dock import ReviewDock
            self.review = ReviewDock(self.iface, self.iface.mainWindow())
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.review)
            if self.panel is not None:
                self.iface.mainWindow().tabifyDockWidget(self.panel, self.review)
        self.review.show()
        self.review.raise_()
        if run_dir:
            self.review.open_run(run_dir)

    def print_map(self):
        from qgis.PyQt.QtWidgets import QFileDialog
        from .algorithm import default_output_dir
        from . import map_print
        d = QFileDialog.getExistingDirectory(self.iface.mainWindow(), "اختر مجلد النتيجة (يبدأ عادة بـ flood_)", default_output_dir())
        if d:
            map_print.print_from_qgis(self.iface, d)

    def open_dialog(self):
        self._run("euphratesflood:floodchange")

    def unload(self):
        for a in self.actions:
            self.iface.removePluginMenu("Euphrates Inundation Monitor", a)
        self.actions = []
        if self.button:
            self.iface.removeToolBarIcon(self.button)
            self.button = None
        if self.panel:
            self.panel.cleanup()
            self.iface.removeDockWidget(self.panel)
            self.panel.deleteLater()
            self.panel = None
        if self.review:
            self.review.cleanup()
            self.iface.removeDockWidget(self.review)
            self.review.deleteLater()
            self.review = None
        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)
