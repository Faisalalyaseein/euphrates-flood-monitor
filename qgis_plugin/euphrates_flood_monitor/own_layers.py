"""The Directorate's own layers (pumps, levees, roads, bridges) that the priority levels may use.

The user picks them from the open project. They stay on this computer: the engine copies them into the run's folder.
"""
from pathlib import Path

from qgis.core import QgsProcessingContext, QgsProject, QgsVectorFileWriter, QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QVBoxLayout

from .engine_loader import engine_root
from .i18n import T, direction

OWN_FILES = ("flood_change.gpkg", "review.gpkg", "approved.gpkg", "priority_sites.gpkg")


def candidates(project=None):
    """Vector layers of the project that are not made by this tool."""
    project = project or QgsProject.instance()
    data = str(engine_root() / "data").replace("\\", "/").lower()
    out = []
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not layer.isSpatial():
            continue
        source = layer.source().replace("\\", "/")
        if layer.customProperty("efm/print_map") or source.lower().startswith(data) or any(n in source for n in OWN_FILES):
            continue
        out.append(layer)
    return sorted(out, key=lambda l: l.name())


class LayersDialog(QDialog):
    def __init__(self, parent, chosen):
        super().__init__(parent)
        self.setWindowTitle(T("طبقات المديرية", "Own layers"))
        self.setLayoutDirection(direction())
        self.resize(380, 340)
        v = QVBoxLayout(self)
        note = QLabel(T("اختر طبقات المنشآت المهمة (مضخات، سداد، طرق، جسور). الموقع الذي يصل الغمر إلى قربها يصير أولوية عالية. "
                        "تُنسخ الطبقات إلى مجلد النتيجة على هذا الحاسوب.",
                        "Choose your important layers (pumps, levees, roads, bridges). A place where inundation comes near them becomes high priority. "
                        "The layers are copied into the result folder on this computer."))
        note.setWordWrap(True)
        v.addWidget(note)
        self.list = QListWidget()
        for layer in candidates():
            item = QListWidgetItem(layer.name())
            item.setData(Qt.UserRole, layer.id())
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if layer.id() in chosen else Qt.Unchecked)
            self.list.addItem(item)
        v.addWidget(self.list)
        if not self.list.count():
            v.addWidget(QLabel(T("لا توجد طبقات في المشروع. أضف طبقاتك إلى QGIS ثم افتح هذه النافذة.", "The project has no layers. Add yours to QGIS and open this window again.")))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(T("موافق", "OK"))
        buttons.button(QDialogButtonBox.Cancel).setText(T("إلغاء", "Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

    def chosen(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


def export(layers, folder, context=None):
    """Write each layer to its own GeoPackage for the engine. Returns the engine's "assets" list."""
    context = context or QgsProcessingContext()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i, layer in enumerate(layers, 1):
        path = folder / f"asset_{i}.gpkg"
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName, opts.layerName = "GPKG", f"asset_{i}"
        res = QgsVectorFileWriter.writeAsVectorFormatV3(layer, str(path), QgsProject.instance().transformContext(), opts)
        if res[0] != QgsVectorFileWriter.NoError:
            raise OSError(f"تعذر قراءة الطبقة «{layer.name()}»: {res[1]}")
        out.append({"path": str(path), "layer": f"asset_{i}", "name": layer.name()})
    return out
