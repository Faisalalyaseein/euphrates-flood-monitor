"""Layer list, symbology and grouping for results. Used for both the layers loaded into the current project
and the optional stand-alone .qgz, so they look the same."""
import json
from pathlib import Path

from qgis.core import (QgsLayerTreeLayer, QgsPalLayerSettings, QgsProcessingLayerPostProcessorInterface,
                       QgsProject, QgsRasterLayer, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtGui import QColor

# (source kind, layer name in gpkg or tif, display name, qml, visible), listed bottom to top
LAYERS = [
    ("raster", "truecolor_baseline.tif", "Baseline true colour", None, False),
    ("raster", "truecolor_event.tif", "Event true colour", None, True),
    ("raster", "change_classes_max.tif", "Change classes (maximum observed, composite)", "change_classes.qml", False),
    ("raster", "change_classes_best.tif", "Change classes (best-observed date)", "change_classes.qml", False),
    ("raster", "change_classes_filled.tif", "Change classes (best date, cloud gaps filled)", "change_classes.qml", True),
    ("vector", "baseline_water", "Baseline water", "water_baseline.qml", False),
    ("vector", "event_water_best", "Event water (best-observed)", "water_event.qml", False),
    ("vector", "excluded_areas", "Excluded from analysis (high ground, steep slope, built-up)", "excluded.qml", False),
    ("vector", "unobserved_best", "Unobserved (cloud, shadow, no data)", "unobserved.qml", False),
    ("vector", "recession_best", "Water recession (best-observed)", "recession.qml", False),
    ("vector", "new_inundation_max", "New inundation (maximum observed, composite)", "new_inundation.qml", False),
    ("vector", "new_inundation_best", "New inundation (best-observed)", "new_inundation.qml", False),
    ("vector", "new_inundation_filled", "New inundation (best date, cloud gaps filled)", "new_inundation.qml", True),
    ("vector", "study_area", "Study area", "study_area.qml", True),
    ("vector", "sections", "10 km sections (click for statistics)", "sections.qml", True),
    ("vector", "corridor", "Analysis corridor (buffer)", "corridor.qml", True),
    ("vector", "river_route", "River centerline", "river_route.qml", True),
]


def layer_specs(run_dir):
    """Layers that actually exist in this run, as dicts."""
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))
    have_vec = set(meta.get("vector_layers", []))
    gpkg = run_dir / "vectors" / "flood_change.gpkg"
    out = []
    for rank, (kind, name, title, qml, visible) in enumerate(LAYERS):
        if kind == "raster":
            p = run_dir / "rasters" / name
            if not p.exists():
                continue
            src = str(p)
        else:
            if name not in have_vec:
                continue
            src = f"{gpkg}|layername={name}"
        out.append({"kind": kind, "source": src, "title": title, "qml": str(run_dir / "styles" / qml) if qml else None,
                    "visible": visible, "key": name, "rank": rank})
    return out


def style_layer(layer, spec):
    """Apply the QML (if any) and, for sections, id labels."""
    if spec["qml"] and Path(spec["qml"]).exists():
        layer.loadNamedStyle(spec["qml"])
    if spec["key"] == "sections" and isinstance(layer, QgsVectorLayer):
        s = QgsPalLayerSettings()
        s.fieldName = "segment_id"
        fmt = QgsTextFormat()
        fmt.setSize(8)
        fmt.setColor(QColor(30, 30, 30))
        s.setFormat(fmt)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(s))
        layer.setLabelsEnabled(True)
    layer.triggerRepaint()


_KEEP = {}   # post-processors must stay referenced or QGIS crashes when it calls them


class FloodStylePostProcessor(QgsProcessingLayerPostProcessorInterface):
    """Runs on the main thread after a result layer was added to the project: styles it, moves it into the
    result group and sets its default visibility. Drawing order comes from LayerDetails.layerSortKey (layers
    load in rank order, each new one on top). Two things that were tried and must NOT come back, because in the
    QGIS window they made the loaded layers vanish from the project (or crashed QGIS): re-sorting the group's
    nodes here (removeAllChildren, insertChildNodes), and LayerDetails.groupName."""

    def __init__(self, spec, group_name):
        super().__init__()
        self.spec, self.group_name = spec, group_name

    def postProcessLayer(self, layer, context, feedback):
        style_layer(layer, self.spec)
        project = context.project() or QgsProject.instance()
        root = project.layerTreeRoot()
        node = root.findLayer(layer.id())
        if node is not None:
            group = root.findGroup(self.group_name) or root.insertGroup(0, self.group_name)
            if node.parent() is not group:
                rank = int(self.spec["rank"])
                above = sum(1 for ch in group.children()
                            if isinstance(ch, QgsLayerTreeLayer) and int(ch.customProperty("efm_rank", -1)) > rank)
                clone = node.clone()
                clone.setCustomProperty("efm_rank", rank)
                group.insertChildNode(above, clone)    # insert at its place; no other node is touched
                node.parent().removeChildNode(node)
                node = clone
            node.setItemVisibilityChecked(bool(self.spec["visible"]))
        layer.setName(self.spec["title"])

def keep(post_processor):
    _KEEP[id(post_processor)] = post_processor
    return post_processor


def add_to_project(run_dir, project, group_name):
    """Show a finished run's layers in the open project (used for a result received from another computer)."""
    root = project.layerTreeRoot()
    group = root.insertGroup(0, group_name)
    added = 0
    for spec in layer_specs(run_dir):
        lyr = (QgsRasterLayer(spec["source"], spec["title"]) if spec["kind"] == "raster"
               else QgsVectorLayer(spec["source"], spec["title"], "ogr"))
        if not lyr.isValid():
            continue
        style_layer(lyr, spec)
        project.addMapLayer(lyr, False)
        node = QgsLayerTreeLayer(lyr)
        group.insertChildNode(0, node)
        node.setItemVisibilityChecked(bool(spec["visible"]))
        added += 1
    if not added:
        root.removeChildNode(group)
    return added


def write_project(run_dir, qgz_path, group_name, crs_authid="EPSG:32638"):
    """Stand-alone .qgz with the same layers, styles and groups, using relative paths."""
    from qgis.core import Qgis, QgsCoordinateReferenceSystem
    run_dir = Path(run_dir)
    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem(crs_authid))
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    group = project.layerTreeRoot().addGroup(group_name)
    for spec in layer_specs(run_dir):
        lyr = (QgsRasterLayer(spec["source"], spec["title"]) if spec["kind"] == "raster"
               else QgsVectorLayer(spec["source"], spec["title"], "ogr"))
        if not lyr.isValid():
            continue
        style_layer(lyr, spec)
        project.addMapLayer(lyr, False)
        node = QgsLayerTreeLayer(lyr)
        group.insertChildNode(0, node)
        node.setItemVisibilityChecked(bool(spec["visible"]))
    project.write(str(qgz_path))
    return str(qgz_path)

