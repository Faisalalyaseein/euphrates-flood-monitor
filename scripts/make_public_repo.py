"""Copies the files that are safe to publish into a clean folder (no git history), ready to push to GitHub.

  python scripts\\make_public_repo.py [destination]      default: ..\\_github\\euphrates-flood-monitor

No partner data, no outputs, no cache, no Python packages (the release zip carries those). docs/release holds the Arabic guide, diagram and a sample report (the guide and diagram carry partner logos and a work e-mail: check before making the repository public).
The destination (except its .git folder) is emptied and rebuilt each time.
"""
import os
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dest = Path(sys.argv[1]) if len(sys.argv) > 1 else root.parent / "_github" / "euphrates-flood-monitor"

DIRS = ["engine", "qgis_plugin", "tests", "styles", "docs/release"]
FILES = ["README.md", "LICENSE", "NOTICE.md", "plugins.xml", "pytest.ini",
         "data/euphrates_osm.gpkg", "data/euphrates_iraq_route.gpkg", "data/priority_rules.json", "data/admin_boundaries.gpkg", "data/landmarks.json",
         "scripts/run_qgis_python.ps1", "scripts/build_plugin_zip.py", "scripts/build_reference.py", "scripts/make_public_repo.py"]
SKIP = {"__pycache__", ".pytest_cache"}

def _rm(path):
    import stat
    os.chmod(path, stat.S_IWRITE)
    os.remove(path)


if dest.exists():                       # keep .git (the history of the published repository); replace everything else
    for item in dest.iterdir():
        if item.name == ".git":
            continue
        if item.is_dir():
            shutil.rmtree(item, onexc=lambda f, p, e: (_rm(p)))
        else:
            item.unlink()
dest.mkdir(parents=True, exist_ok=True)
for d in DIRS:
    for dp, dirs, files in os.walk(root / d):
        dirs[:] = [x for x in dirs if x not in SKIP]
        for f in files:
            if f.endswith(".pyc"):
                continue
            if Path(dp) == root / "engine" / "web" / "brand" and f.startswith("logo-"):
                continue                       # partners' logos are not published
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
