"""A small window that installs the missing Python packages with pip and shows what happens. Runs pip in the background (QGIS stays responsive)."""
from qgis.PyQt.QtCore import QProcess, QProcessEnvironment
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout

from . import engine_loader as EL


class InstallDialog(QDialog):
    def __init__(self, missing, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Euphrates Inundation Monitor: installing requirements | تثبيت المتطلبات")
        self.resize(720, 420)
        self.missing, self.ok = missing, False
        lay = QVBoxLayout(self)
        self.label = QLabel("Installing: " + ", ".join(EL.installable(missing)) + "\nلا تغلق هذه النافذة، قد تستغرق بضع دقائق. | Please wait, this can take a few minutes.")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)
        self.buttons.setEnabled(False)
        for w in (self.label, self.log, self.buttons):
            lay.addWidget(w)
        self.steps = EL.pip_steps(missing)
        self.proc = None
        self._next()

    def _env(self):
        env = QProcessEnvironment()
        for k, v in EL.subprocess_env(EL.engine_root()).items():
            env.insert(k, v)
        env.remove("PYTHONPATH")                 # the engine path is not needed (or wanted) when running pip
        return env

    def _next(self):
        if not self.steps:
            self._finish()
            return
        cmd = self.steps.pop(0)
        self.log.appendPlainText("> " + " ".join(cmd[1:]))
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(self._env())
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        try:
            self.proc.setCreateProcessArgumentsModifier(lambda a: setattr(a, "flags", a.flags | 0x08000000))   # no console window on Windows
        except Exception:
            pass
        self.proc.readyReadStandardOutput.connect(lambda: self.log.appendPlainText(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").rstrip()))
        self.proc.finished.connect(lambda code, _s, first=not self.steps: self._done(code, first))
        self.proc.start(cmd[0], cmd[1:])

    def _done(self, code, last):
        if code != 0 and last:                   # ensurepip may fail harmlessly (pip is already there); the install step must succeed
            self.log.appendPlainText(f"Failed (exit code {code}).")
            self._finish(False)
            return
        self._next()

    def _finish(self, ok=True):
        still = EL.missing_packages() if ok else self.missing
        self.ok = not still
        self.log.appendPlainText("\nDone. Everything is installed. | تم التثبيت." if self.ok else
                                 "\nSome packages are still missing: " + ", ".join(still) + "\n" + EL.install_hint(still))
        self.buttons.setEnabled(True)


def ensure_requirements(parent=None, ask=True) -> bool:
    """True when everything is installed (offering to install what is missing). Call on the main thread."""
    miss = EL.missing_packages()
    if not miss:
        return True
    fixable = EL.installable(miss)
    if not fixable or any(m == "osgeo" for m in miss):
        QMessageBox.warning(parent, "Euphrates Inundation Monitor", EL.install_hint(miss))
        return False
    if ask:
        r = QMessageBox.question(parent, "Euphrates Inundation Monitor",
                                 "Some Python packages are missing: " + ", ".join(fixable) + ".\nInstall them now (internet needed, a few minutes)?\n\n"
                                 "ينقص QGIS بعض المكتبات. هل تريد تثبيتها الآن؟ (يحتاج إنترنت)", QMessageBox.Yes | QMessageBox.No)
        if r != QMessageBox.Yes:
            return False
    d = InstallDialog(miss, parent)
    d.exec()
    return d.ok
