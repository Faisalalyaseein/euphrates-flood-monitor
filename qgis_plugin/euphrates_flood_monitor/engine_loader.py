"""Finds the analysis engine and starts it as a separate process.

The plugin contains NO satellite or flood logic, and it does not import the engine into the QGIS process:
pyproj/GDAL called from a Processing worker thread crashed QGIS (access violation in pyproj while the main
thread was also using PROJ), so the engine runs as `python -m engine.run_cli request.json` in its own process,
with the same Python that ships with QGIS.

Where the engine folder is, in this order:
  1. the environment variable EUPHRATES_FLOOD_ROOT
  2. inside the plugin folder itself (the zip release: engine, data, styles and reference travel with the plugin)
  3. engine_root.txt next to this file (a developer checkout, written by scripts/install_qgis_plugin.ps1)
  4. the folder two levels above this plugin (running straight from the project folder)
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

# packages the engine needs from the Python of QGIS (a standard QGIS installation has all of them)
REQUIRED = [("osgeo", "GDAL (part of QGIS)"), ("numpy", "numpy"), ("scipy", "scipy"), ("pandas", "pandas"), ("shapely", "shapely"),
            ("pyproj", "pyproj"), ("geopandas", "geopandas"), ("openpyxl", "openpyxl"), ("matplotlib", "matplotlib")]


def engine_root() -> Path:
    here = Path(__file__).resolve().parent
    candidates = [os.environ.get("EUPHRATES_FLOOD_ROOT"), str(here)]
    f = here / "engine_root.txt"
    if f.exists():
        candidates.append(f.read_text(encoding="utf-8-sig").strip())   # -sig: Windows PowerShell writes a BOM
    candidates.append(str(here.parents[1]))
    for c in candidates:
        if c and (Path(c) / "engine" / "run_cli.py").exists():
            return Path(c)
    raise RuntimeError(
        "Euphrates Inundation Monitor: the analysis engine was not found. Reinstall the plugin from the zip file "
        "(Plugins > Manage and Install Plugins > Install from ZIP).")


def engine_module(name: str):
    """One of the engine's small standard-library files (paths, storage), loaded inside QGIS."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"efm_{name}", engine_root() / "engine" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def qgis_install_root() -> Path:
    """e.g. C:\\Program Files\\QGIS 3.44.10 (the folder that has bin, apps and share). Windows installer layout."""
    from qgis.core import QgsApplication
    return Path(QgsApplication.prefixPath()).resolve().parents[1]


def python_executable() -> Path:
    """The Python that goes with this QGIS (sys.executable is qgis-bin.exe on Windows, not Python)."""
    if os.name == "nt":
        try:
            q = qgis_install_root()
            for p in sorted((q / "apps").glob("Python3*/python.exe"), reverse=True):
                return p
        except Exception:
            pass
        for base in (sys.base_exec_prefix, sys.base_prefix, sys.exec_prefix):
            p = Path(base) / "python.exe"
            if p.exists():
                return p
    else:
        if Path(sys.executable).name.lower().startswith("python"):
            return Path(sys.executable)
        for base in (sys.base_exec_prefix, sys.base_prefix, sys.exec_prefix):
            for name in ("python3", "python"):
                p = Path(base) / "bin" / name
                if p.exists():
                    return p
        w = shutil.which("python3") or shutil.which("python")
        if w:
            return Path(w)
    raise RuntimeError("Could not find the Python that ships with QGIS.")


def subprocess_env(root: Path) -> dict:
    env = dict(os.environ)
    if os.name == "nt":
        q = qgis_install_root()
        py = python_executable()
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


def popen_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def missing_packages() -> list:
    """Names of the required packages that the engine's Python cannot import (empty list = ready). Takes about a second."""
    code = ("import importlib,json;m=[]\n"
            "for n in %r:\n"
            "    try: importlib.import_module(n)\n"
            "    except Exception: m.append(n)\n"
            "print(json.dumps(m))" % ([n for n, _ in REQUIRED],))
    try:
        r = subprocess.run([str(python_executable()), "-c", code], env=subprocess_env(engine_root()), capture_output=True, text=True,
                           timeout=120, creationflags=popen_flags())
        import json
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:
        return [f"(could not check: {e})"]


def install_hint(missing: list) -> str:
    pk = [dict(REQUIRED).get(m, m) for m in missing if not m.startswith("(")]
    pip = " ".join(m.replace("osgeo", "gdal") for m in missing if not m.startswith("(") and m != "osgeo")
    if os.name == "nt":
        how = f'Open the "OSGeo4W Shell" (Start menu, QGIS folder) and run:  python -m pip install {pip}'
    else:
        how = f"In a terminal run:  python3 -m pip install --user {pip}"
    return ("Some Python packages that the analysis needs are missing from this QGIS: " + ", ".join(pk) + ".\n" + how +
            "\nThen restart QGIS. (A standard QGIS 3.44 installation for Windows already includes them.)")


# ---------------------------------------------------------------- installing what is missing (pip, for the user only)
PIP_NAMES = {"numpy": "numpy", "scipy": "scipy", "pandas": "pandas", "shapely": "shapely", "pyproj": "pyproj",
             "geopandas": "geopandas", "openpyxl": "openpyxl", "matplotlib": "matplotlib"}


def installable(missing: list) -> list:
    return [PIP_NAMES[m] for m in missing if m in PIP_NAMES]


def pip_steps(missing: list) -> list:
    """Commands (lists) to run in order: make sure pip exists, then install only the missing packages for this user.
    --user keeps QGIS's own packages untouched and needs no administrator rights; pip chooses versions that fit this Python."""
    py = str(python_executable())
    return [[py, "-m", "ensurepip", "--user"],
            [py, "-m", "pip", "install", "--user", "--prefer-binary", "--disable-pip-version-check"] + installable(missing)]
