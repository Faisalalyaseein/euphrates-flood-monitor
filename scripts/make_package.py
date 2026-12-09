"""Builds the files to hand over.

  run_qgis_python.ps1 scripts\\make_package.py [YYYY-MM-DD]

Writes to ..\\_send:
  RiverFlood_Tool_<date>.zip        the tool (engine, QGIS plugin, bundled river data, Python packages, installer, README). Holds no partner data, but docs/release has the guide and diagram
                                    (partner logos, work e-mail). This is the file for the GitHub release.
  RiverFlood_Reference_<date>.zip   the stored August water of the whole river (only if the reference build has finished). Unzip into the tool folder.
  RiverFlood_HandoverDocs_<date>.zip  the Arabic guide and the diagram. Not for the public release: they carry partner logos and a work e-mail.
"""
import os
import sys
import zipfile
from datetime import date
from pathlib import Path

root = Path(__file__).resolve().parents[1]
stamp = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
out_dir = root.parent / "_send"
out_dir.mkdir(exist_ok=True)
TOP = "RiverFlood_Tool"

INCLUDE_DIRS = ["engine", "qgis_plugin", "deps", "tests", "styles", "docs/release"]
INCLUDE_FILES = ["README.md", "LICENSE", "NOTICE.md", "requirements.txt", "Install_Tool.bat", "pytest.ini", "Start_Euphrates_Flood.qgz",
                 "data/euphrates_osm.gpkg", "data/euphrates_iraq_route.gpkg",
                 "scripts/install_qgis_plugin.ps1", "scripts/run_qgis_python.ps1", "scripts/build_reference.py", "scripts/make_start_project.py"]
HANDOVER = ["docs/دليل_استخدام_أداة_الغمر_QGIS_v4.docx", "docs/Diagram_Inputs_Processing_Outputs_AR.pdf"]
SKIP = {"__pycache__", ".pytest_cache"}


def add(z, rel: str):
    p = root / rel
    if p.is_dir():
        for dp, dirs, files in os.walk(p):
            dirs[:] = [d for d in dirs if d not in SKIP]
            for f in files:
                if f.endswith(".pyc"):
                    continue
                q = Path(dp) / f
                z.write(q, Path(TOP) / q.relative_to(root))
    elif p.exists():
        z.write(p, Path(TOP) / rel)
    else:
        raise SystemExit(f"missing: {rel}")


tool = out_dir / f"RiverFlood_Tool_{stamp}.zip"
with zipfile.ZipFile(tool, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for r in INCLUDE_DIRS + INCLUDE_FILES:
        add(z, r)
    z.writestr(f"{TOP}/cache/.keep", "downloaded imagery windows are cached here\n")
files = [tool]

ref_dir = root / "reference"
if (ref_dir / "baseline_water.tif").exists() and (ref_dir / "reference.json").exists():
    refzip = out_dir / f"RiverFlood_Reference_{stamp}.zip"          # unzip into the RiverFlood_Tool folder
    with zipfile.ZipFile(refzip, "w", zipfile.ZIP_STORED) as z:
        for name in ("baseline_water.tif", "reference.json"):
            z.write(ref_dir / name, Path(TOP) / "reference" / name)
    files.append(refzip)
else:
    print("No finished reference yet: the tool zip works without it (it downloads the August images instead; slower).")

docs = out_dir / f"RiverFlood_HandoverDocs_{stamp}.zip"
with zipfile.ZipFile(docs, "w", zipfile.ZIP_DEFLATED) as z:
    for r in HANDOVER:
        z.write(root / r, Path("RiverFlood_HandoverDocs") / Path(r).name)
files.append(docs)

for f in files:
    with zipfile.ZipFile(f) as z:
        bad = z.testzip()
        n = len(z.namelist())
    print(f"{f.name}: {n} files, {f.stat().st_size / 1e6:.1f} MB, integrity_first_bad={bad}")
