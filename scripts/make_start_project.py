"""Builds Start_Euphrates_Flood.qgz in the tool folder: the ready-made project staff open to start.

  run_qgis_python.ps1 scripts\\make_start_project.py        (needs the QGIS python; set PYTHONPATH to QGIS's python folder, see below)

It holds the Euphrates line, the stored August baseline (hidden, if it was built), an Esri imagery basemap, bookmarks for the main towns and
the right coordinate system (UTM 38N). Paths are relative to the project file, so the tool folder can be moved or copied.
The town bookmarks are approximate, for navigation only.
"""
import os
import sys
from pathlib import Path

from qgis.core import (Qgis, QgsApplication, QgsBookmark, QgsCoordinateReferenceSystem, QgsLineSymbol, QgsProject, QgsRasterLayer,
                       QgsReferencedRectangle, QgsRectangle, QgsSingleSymbolRenderer, QgsVectorLayer)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "Start_Euphrates_Flood.qgz"
TOWNS = [("Al-Qaim | القائم", 41.0, 34.38), ("Ana | عانة", 41.98, 34.47), ("Haditha | حديثة", 42.36, 34.14),
         ("Heet | هيت", 42.83, 33.64), ("Ramadi | الرمادي", 43.26, 33.43), ("Fallujah | الفلوجة", 43.78, 33.35)]
BOX = 0.18                                  # half width of a bookmark in degrees (about 20 km)


def main():
    app = QgsApplication([], False)
    app.initQgis()
    p = QgsProject()
    p.setCrs(QgsCoordinateReferenceSystem("EPSG:32638"))
    p.setTitle("Euphrates Flood Tool | أداة الغمر على نهر الفرات")
    p.setFilePathStorage(Qgis.FilePathType.Relative)
    root = p.layerTreeRoot()

    ima = QgsRasterLayer("type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}&zmax=19&zmin=0",
                         "Imagery (Esri) | صور الأقمار", "wms")
    p.addMapLayer(ima, False)
    root.addLayer(ima)

    base = ROOT / "reference" / "baseline_water.tif"
    if base.exists():
        r = QgsRasterLayer(str(base), "Stored baseline water (August) | مياه المرجع المخزّنة")
        qml = ROOT / "styles" / "binary_water.qml"
        if r.isValid():
            if qml.exists():
                r.loadNamedStyle(str(qml))
            p.addMapLayer(r, False)
            root.insertLayer(0, r).setItemVisibilityChecked(False)

    v = QgsVectorLayer(str(ROOT / "data" / "euphrates_osm.gpkg"), "Euphrates river | نهر الفرات (OpenStreetMap)", "ogr")
    assert v.isValid(), "river layer not found"
    v.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({"color": "#1565c0", "width": "0.9", "capstyle": "round"})))
    p.addMapLayer(v, False)
    root.insertLayer(0, v)

    ll = QgsCoordinateReferenceSystem("EPSG:4326")
    for name, x, y in TOWNS:
        b = QgsBookmark()
        b.setName(name)
        b.setGroup("Towns | المدن")
        b.setExtent(QgsReferencedRectangle(QgsRectangle(x - BOX, y - BOX, x + BOX, y + BOX), ll))
        p.bookmarkManager().addBookmark(b)

    from qgis.core import QgsCoordinateTransform
    ext = QgsCoordinateTransform(v.crs(), p.crs(), p).transformBoundingBox(v.extent())
    p.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(ext, p.crs()))
    ok = p.write(str(OUT))
    print("written" if ok else "FAILED", OUT)
    app.exitQgis()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
