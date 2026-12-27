"""The map on the first page of the report: a real QGIS map with the event picture, district names, the new inundation,
the numbered places and a scale bar. It can be edited in the Layout Manager like the rest of the page.
"""
from qgis.core import (QgsCoordinateReferenceSystem, QgsLayoutItemMap, QgsLayoutItemScaleBar, QgsLayoutPoint, QgsLayoutSize,
                       QgsRectangle, QgsUnitTypes)
from qgis.PyQt.QtGui import QColor

from . import map_print
from .map_math import nice_scale, nice_step

MM = QgsUnitTypes.LayoutMillimeters


def add(b, project, folder, x, y, width, height, english=False):
    """Put the map on page 1 and return the legend that goes with it. `folder` is the report or review folder."""
    run_dir = folder.parent
    approved = folder.name == "review"
    layers, _ = map_print.result_layers(run_dir, approved_only=approved)
    ext = map_print.extent_of(layers)
    if ext.isEmpty():
        return None
    ext = QgsRectangle(ext)
    ext.scale(1.06)
    sites = (map_print.priority_data(run_dir).get("sites") or [])
    marks = []
    if sites:
        from .map_strip import site_layers
        marks = site_layers(sites, 10, 0.62, near=max(ext.width(), ext.height()) / 30)
    if english:
        from .boundaries import boundary_layers
        names = {"حدود المحافظات", "حدود الأقضية"}
        swapped = boundary_layers(True)
        at = next((i for i, l in enumerate(layers) if l.name() in names), len(layers))
        layers = [l for l in layers if l.name() not in names]
        layers[at:at] = swapped
    layers = marks + layers
    map_print._keep(project, layers, run_dir, tag=f"report-{folder.name}-{'en' if english else 'ar'}")

    layout = b.l
    item = QgsLayoutItemMap(layout)
    item.attemptMove(QgsLayoutPoint(x, y, MM))              # full width: the same place on a mirrored page
    item.attemptResize(QgsLayoutSize(width, height, MM))
    item.setCrs(QgsCoordinateReferenceSystem("EPSG:32638"))
    item.setLayers(layers)
    item.setKeepLayerSet(True)
    item.setBackgroundColor(QColor("#eef2f6"))
    layout.addLayoutItem(item)
    item.zoomToExtent(ext)
    item.setScale(nice_scale(item.scale()))
    item.setFrameEnabled(True)
    shown = item.extent()

    bar_m = nice_step(shown.width())
    bar_w = bar_m / shown.width() * width
    b.rect(x + 2, y + height - 12, bar_w + 20, 10.5, 0, "#ffffff")
    bar = QgsLayoutItemScaleBar(layout)
    bar.setStyle("Single Box")
    bar.setLinkedMap(item)
    km = bar_m >= 1000
    bar.setUnits(QgsUnitTypes.DistanceKilometers if km else QgsUnitTypes.DistanceMeters)
    bar.setUnitLabel("km" if km else "m")
    bar.setNumberOfSegmentsLeft(0)
    bar.setNumberOfSegments(2)
    bar.setUnitsPerSegment(bar_m / 2 / (1000 if km else 1))
    bar.setFont(map_print._font(7))
    bar.setHeight(1.8)
    px = x + 4 if not english else 210.0 - (x + 2) - (bar_w + 20) + 2
    bar.attemptMove(QgsLayoutPoint(px, y + height - 11, MM))
    layout.addLayoutItem(bar)
    map_print.north_arrow(b, x + width - 11, y + 2, 0.7)

    word = lambda ar, en: en if english else ar
    legend = [(word("غمر جديد", "New inundation"), "#e65014"), (word("مياه المقارنة", "Water before"), "#1f78b4"),
              (word("خط النهر", "River line"), "#14289f"), (word("حدود الأقضية", "District boundaries"), "#374151")]
    if sites:
        legend.append((word("مواقع مرقمة", "Numbered places"), "#b91c1c"))
    return legend
