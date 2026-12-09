"""Finds the shared analysis engine and starts it as a separate process.

The plugin contains NO satellite or flood logic, and it does not import the engine into the QGIS process:
pyproj/GDAL called from a Processing worker thread crashed QGIS (access violation in pyproj while the main
thread was also using PROJ). The engine runs as `python -m engine.run_cli request.json` in its own process,
using the same Python that ships with QGIS.

Where the engine folder is, in this order:
  1. the environment variable EUPHRATES_FLOOD_ROOT
  2. engine_root.txt next to this file (written by scripts/install_qgis_plugin.ps1)
  3. the folder two levels above this plugin (works when run straight from the project folder)
"""
import os
import sys
from pathlib import Path

_DEFAULT = ""


def engine_root() -> Path:
    here = Path(__file__).resolve().parent
    candidates = [os.environ.get("EUPHRATES_FLOOD_ROOT")]
    f = here / "engine_root.txt"
    if f.exists():
        candidates.append(f.read_text(encoding="utf-8-sig").strip())   # -sig: Windows PowerShell writes a BOM
    candidates += [str(here.parents[1]), _DEFAULT]
    for c in candidates:
        if c and (Path(c) / "engine" / "run_cli.py").exists():
            return Path(c)
    raise RuntimeError(
        "Euphrates Flood Monitor: the analysis engine was not found. Set the environment variable "
        "EUPHRATES_FLOOD_ROOT to the project folder (the one that contains 'engine' and 'data'), "
        "or write that folder path into engine_root.txt next to the plugin files.")


def qgis_install_root() -> Path:
    """e.g. C:\\Program Files\\QGIS 3.44.10 (the folder that has bin, apps and share)."""
    from qgis.core import QgsApplication
    return Path(QgsApplication.prefixPath()).resolve().parents[1]


def python_executable() -> Path:
    q = qgis_install_root()
    for p in sorted((q / "apps").glob("Python3*/python.exe"), reverse=True):
        return p
    p = Path(sys.base_prefix) / "python.exe"
    if p.exists():
        return p
    raise RuntimeError("Could not find the Python that ships with QGIS (looked in " + str(q / "apps") + ").")


def subprocess_env(root: Path) -> dict:
    q = qgis_install_root()
    py = python_executable()
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(q / "bin"), str(q / "apps" / "qgis-ltr" / "bin"), str(q / "apps" / "qgis" / "bin"), str(py.parent),
                                   str(py.parent / "Scripts"), env.get("PATH", "")])
    env["PYTHONHOME"] = str(py.parent)
    env["PROJ_LIB"] = env["PROJ_DATA"] = str(q / "share" / "proj")
    env["GDAL_DATA"] = str(q / "apps" / "gdal" / "share" / "gdal")
    env["PYTHONPATH"] = os.pathsep.join([str(root / "deps"), str(root)])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    for k in ("QGIS_PREFIX_PATH", "PYTHONSTARTUP"):
        env.pop(k, None)
    return env
