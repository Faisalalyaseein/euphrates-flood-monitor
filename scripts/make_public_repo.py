"""Copies the files that are safe to publish into a clean folder (no git history), ready to push to GitHub.

  python scripts\\make_public_repo.py [destination]      default: ..\\_github\\euphrates-flood-monitor

No partner data, no outputs, no cache, no Python packages (the release zip carries those), no Word guides (logos, work e-mail).
The destination is deleted and rebuilt each time.
"""
import os
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dest = Path(sys.argv[1]) if len(sys.argv) > 1 else root.parent / "_github" / "euphrates-flood-monitor"

DIRS = ["engine", "qgis_plugin", "tests", "styles"]
FILES = ["README.md", "LICENSE", "NOTICE.md", "requirements.txt", "Install_Tool.bat", "pytest.ini", "Start_Euphrates_Flood.qgz",
         "data/euphrates_osm.gpkg", "data/euphrates_iraq_route.gpkg",
         "scripts/install_qgis_plugin.ps1", "scripts/run_qgis_python.ps1", "scripts/build_reference.py", "scripts/make_start_project.py",
         "scripts/make_package.py", "scripts/make_public_repo.py"]
SKIP = {"__pycache__", ".pytest_cache"}

if dest.exists():
    shutil.rmtree(dest)
dest.mkdir(parents=True)
for d in DIRS:
    for dp, dirs, files in os.walk(root / d):
        dirs[:] = [x for x in dirs if x not in SKIP]
        for f in files:
            if f.endswith(".pyc"):
                continue
            src = Path(dp) / f
            tgt = dest / src.relative_to(root)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, tgt)
for f in FILES:
    tgt = dest / f
    tgt.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / f, tgt)
shutil.copy2(root / ".gitignore.public", dest / ".gitignore")
n = sum(1 for _ in dest.rglob("*") if _.is_file())
mb = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()) / 1e6
print(f"{n} files, {mb:.1f} MB in {dest}")
