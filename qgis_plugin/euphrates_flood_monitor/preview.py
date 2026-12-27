"""Quick check of a stretch before the long run: two clicked points are moved onto the Euphrates line and the river
line between them is drawn, with its length and whether it is within the 40 km speed limit. Takes a few seconds
and downloads no imagery."""
import json
import subprocess
from pathlib import Path

from qgis.core import (QgsProcessingAlgorithm, QgsProcessingContext, QgsProcessingException,
                       QgsProcessingParameterBoolean, QgsProcessingParameterFolderDestination,
                       QgsProcessingParameterPoint, QgsProcessingOutputNumber, QgsProcessingParameterVectorLayer,
                       QgsProcessing, QgsCoordinateReferenceSystem, QgsVectorFileWriter, QgsVectorLayer,
                       QgsProcessingLayerPostProcessorInterface, QgsProject, QgsLineSymbol, QgsMarkerSymbol)
from qgis.PyQt.QtCore import QCoreApplication

from .engine_loader import engine_root, python_executable, subprocess_env

_keep = []


class _Style(QgsProcessingLayerPostProcessorInterface):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind

    def postProcessLayer(self, layer, context, feedback):
        if self.kind == "line":
            layer.renderer().setSymbol(QgsLineSymbol.createSimple({"color": "#d7191c", "width": "1.4"}))
        else:
            layer.renderer().setSymbol(QgsMarkerSymbol.createSimple(
                {"color": "#ffffff", "outline_color": "#d7191c", "outline_width": "0.8", "size": "3.5"}))
        layer.triggerRepaint()


class StretchPreviewAlgorithm(QgsProcessingAlgorithm):
    START, END, RIVER, LONG, OUT, LEN = "START", "END", "RIVER", "ALLOW_LONG", "OUTPUT_DIR", "LENGTH_KM"

    def tr(self, s):
        return QCoreApplication.translate("EuphratesFloodMonitor", s)

    def createInstance(self):
        return StretchPreviewAlgorithm()

    def name(self):
        return "stretchpreview"

    def displayName(self):
        return self.tr("1. Check the stretch (preview, no imagery) | فحص المقطع قبل التحليل")

    def group(self):
        return self.tr("Inundation monitoring")

    def groupId(self):
        return "floodmonitoring"

    def shortHelpString(self):
        return self.tr("<p>Click two points near the Euphrates. Each is moved onto the river line, and the river between them is "
                       "drawn in red with its length. Use it before the main tool to see exactly which stretch will be analysed. "
                       "A stretch up to 40 km runs fast; a longer one needs the long-stretch option in the main tool.</p>"
                       '<div dir="rtl" style="text-align:right"><p><b>بالعربي:</b> اضغط نقطتين قرب النهر (بداية ونهاية). تُنقلان إلى خط النهر ويُرسم المقطع بينهما بالأحمر مع طوله، '
                       "دون تنزيل أي صور. استخدمها قبل التحليل الرئيسي لتتأكد من المقطع.</p></div>")

    def initAlgorithm(self, config=None):
        from .algorithm import default_output_dir
        self.addParameter(QgsProcessingParameterPoint(self.START, self.tr("Upstream point (click near the river)\nنقطة البداية: اضغط قرب النهر"),
                                                      defaultValue="42.35598,34.20681 [EPSG:4326]"))
        self.addParameter(QgsProcessingParameterPoint(self.END, self.tr("Downstream point (click near the river)\nنقطة النهاية: اضغط قرب النهر"),
                                                      defaultValue="42.46127,34.01958 [EPSG:4326]"))
        self.addParameter(QgsProcessingParameterVectorLayer(self.RIVER, self.tr("Other river line layer (leave empty for the bundled Euphrates)\nخط نهر آخر (اتركه فارغاً لنهر الفرات الجاهز)"),
                                                            [QgsProcessing.TypeVectorLine], optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.LONG, self.tr("Allow a stretch longer than 40 km\nالسماح بمقطع أطول من 40 كم"), defaultValue=False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUT, self.tr("Folder for the preview files\nمجلد ملفات الفحص"), defaultValue=default_output_dir()))
        self.addOutput(QgsProcessingOutputNumber(self.LEN, self.tr("Stretch length (km)")))

    def prepareAlgorithm(self, parameters, context, feedback):
        from . import engine_loader
        if not getattr(engine_loader, "_READY", False):
            from .requirements_dialog import ensure_requirements
            from qgis.PyQt.QtWidgets import QApplication
            if not ensure_requirements(QApplication.activeWindow()):
                feedback.reportError(engine_loader.install_hint(engine_loader.missing_packages()), False)
                return False
            engine_loader._READY = True
        return True

    def processAlgorithm(self, parameters, context, feedback):
        out = Path(self.parameterAsString(parameters, self.OUT, context))
        tmp = out / "_tmp"                        # previews are temporary: kept apart from the results
        tmp.mkdir(parents=True, exist_ok=True)
        ll = QgsCoordinateReferenceSystem("EPSG:4326")
        p0, p1 = (self.parameterAsPoint(parameters, k, context, ll) for k in (self.START, self.END))
        rv = {"path": str(engine_root() / "data" / "euphrates_osm.gpkg"), "layer": None, "network": True,
              "start": [p0.x(), p0.y()], "end": [p1.x(), p1.y()]}
        layer = self.parameterAsVectorLayer(parameters, self.RIVER, context)
        if layer is not None:
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName, opts.layerName = "GPKG", "river_input"
            f = tmp / "river_input.gpkg"
            res = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(f), context.transformContext(), opts)
            if res[0] != QgsVectorFileWriter.NoError:
                raise QgsProcessingException(self.tr("Could not read the river layer: ") + str(res[1]))
            rv.update(path=str(f), layer="river_input")
        req = {"config": {"out_dir": str(tmp), "allow_long": self.parameterAsBool(parameters, self.LONG, context)},
               "river": rv, "scope": {"mode": "whole"}, "preview": True}
        rf = tmp / "preview_request.json"
        rf.write_text(json.dumps(req, indent=2), encoding="utf-8")
        try:
            root = engine_root()
            cmd = [str(python_executable()), "-m", "engine.run_cli", str(rf)]
            env = subprocess_env(root)
        except RuntimeError as e:
            raise QgsProcessingException(str(e))
        p = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=300)
        final = error = None
        for line in p.stdout.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") == "result":
                final = m
            elif m.get("type") == "error":
                error = m.get("message")
        if error:
            raise QgsProcessingException(error)
        if final is None:
            raise QgsProcessingException(self.tr("The preview stopped without a result. Details: ") + p.stderr[-1200:])
        for msg in final["messages"]:
            (feedback.pushInfo if final["within_limit"] else feedback.pushWarning)(msg)
        src = final["files"]["stretch"]
        for lname, title, kind in (("stretch_line", "Selected stretch", "line"), ("stretch_points", "Snapped start and end", "point")):
            det = QgsProcessingContext.LayerDetails(title, context.project(), lname)
            pp = _Style(kind)
            _keep.append(pp)
            det.setPostProcessor(pp)
            context.addLayerToLoadOnCompletion(f"{src}|layername={lname}", det)
        return {self.LEN: final["length_km"]}
