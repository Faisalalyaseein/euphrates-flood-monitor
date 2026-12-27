"""District and governorate outlines for the printed map and the report (OCHA COD-AB, see engine/admin.py).

Qt draws the labels, so the Arabic names are shaped correctly.
"""
from qgis.core import (QgsFillSymbol, QgsPalLayerSettings, QgsSimpleFillSymbolLayer, QgsSingleSymbolRenderer, QgsTextBufferSettings,
                       QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase

from .engine_loader import engine_root

CREDIT_AR = "حدود الأقضية: OCHA COD-AB 2019، تقريبية"
CREDIT_EN = "District boundaries: OCHA COD-AB 2019, approximate"


def _outline(colour, width, style=Qt.SolidLine):
    return QgsSimpleFillSymbolLayer(QColor(0, 0, 0, 0), Qt.NoBrush, QColor(colour), style, width)


def _layer(name, title, under, over):
    path = engine_root() / "data" / "admin_boundaries.gpkg"
    layer = QgsVectorLayer(f"{path}|layername={name}", title, "ogr")
    if not layer.isValid():
        return None
    symbol = QgsFillSymbol([under, over])              # a white line under a dark one reads on any picture
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    return layer


def _family(english):
    """A font this computer really has: a missing one falls back to unreadable shapes on some systems."""
    have = set(QFontDatabase().families())
    wanted = ("Segoe UI",) if english else ("Cairo", "Segoe UI", "Tahoma")
    return next((f for f in wanted if f in have), "Arial")


def _label(layer, expression, size, colour, family):
    settings = QgsPalLayerSettings()
    settings.fieldName, settings.isExpression = expression, True
    settings.centroidWhole, settings.centroidInside = False, True          # inside the part of the district that is on the map
    fmt = QgsTextFormat()
    font = QFont(family)
    font.setBold(True)
    fmt.setFont(font)
    fmt.setSize(size)
    fmt.setColor(QColor(colour))
    halo = QgsTextBufferSettings()
    halo.setEnabled(True)
    halo.setSize(1.0)
    halo.setColor(QColor("white"))
    fmt.setBuffer(halo)
    settings.setFormat(fmt)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)


def boundary_layers(english=False, size=8.0) -> list:
    """Top to bottom: governorate outlines, then districts with their names. Empty when the file is missing."""
    gov = _layer("governorates", "Governorates" if english else "حدود المحافظات",
                 _outline("#ffffff", 1.4), _outline("#1f2937", 0.7))
    districts = _layer("districts", "Districts" if english else "حدود الأقضية",
                       _outline("#ffffff", 0.9), _outline("#374151", 0.35, Qt.DashLine))
    if districts is not None:
        _label(districts, "\"name_en\" || ' district'" if english else "'قضاء ' || \"name_ar\"", size, "#111827",
               _family(english))
    return [x for x in (gov, districts) if x is not None]
