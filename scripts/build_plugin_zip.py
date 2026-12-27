"""Builds the plugin zip that installs on any QGIS with Plugins > Manage and Install Plugins > Install from ZIP.

  python scripts\\build_plugin_zip.py [output folder] [--public]       default: ..\\_send
--public leaves the partners' logos out: this is the zip that goes to GitHub.

The zip holds one folder, euphrates_flood_monitor, with everything the tool needs: the QGIS plugin, the analysis engine (engine/),
the river line (data/), the style, and the stored August reference (reference/, only if it has been built). It also writes plugins.xml, the
index that lets QGIS add this as a plugin repository (Settings > Add repository) and update the plugin by itself.
"""
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
ARGS = [a for a in sys.argv[1:] if a != "--public"]
PUBLIC = "--public" in sys.argv
out_dir = Path(ARGS[0]) if ARGS else root.parent / "_send"
out_dir.mkdir(parents=True, exist_ok=True)
plug = root / "qgis_plugin" / "euphrates_flood_monitor"
meta = (plug / "metadata.txt").read_text(encoding="utf-8")
ver = re.search(r"^version=(.+)$", meta, re.M).group(1).strip()
NAME = "euphrates_flood_monitor"
SKIP = {"__pycache__", ".pytest_cache"}
REPO = "https://github.com/Faisalalyaseein/euphrates-flood-monitor"


def add_tree(z, src: Path, dst: str):
    for dp, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for f in files:
            if f.endswith(".pyc") or f == "engine_root.txt" or (PUBLIC and f.startswith("logo-")):
                continue
            q = Path(dp) / f
            z.write(q, f"{NAME}/{dst}/{q.relative_to(src).as_posix()}".replace("//", "/"))


zp = out_dir / f"{NAME}-{ver}.zip"
with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    add_tree(z, plug, "")
    add_tree(z, root / "engine", "engine")
    for f in ("euphrates_osm.gpkg", "euphrates_iraq_route.gpkg", "priority_rules.json", "admin_boundaries.gpkg", "landmarks.json"):
        z.write(root / "data" / f, f"{NAME}/data/{f}")
    add_tree(z, root / "styles", "styles")
    ref = root / "reference"
    if (ref / "baseline_water.tif").exists() and (ref / "reference.json").exists():
        for f in ("baseline_water.tif", "reference.json"):
            z.write(ref / f, f"{NAME}/reference/{f}")
    else:
        print("No finished reference: the plugin will download the August images instead (slower).")
    for f in ("LICENSE", "NOTICE.md"):
        z.write(root / f, f"{NAME}/{f}")

about = re.search(r"^description=(.+)$", meta, re.M).group(1).strip()
xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<plugins>
  <pyqgis_plugin name="Euphrates Inundation Monitor" version="{ver}">
    <description><![CDATA[{about}]]></description>
    <about><![CDATA[Sentinel-2 or Sentinel-1 radar, review of the result, priority places, PDF report and dashboard in Arabic or English, printable maps. Everything the tool needs is inside the plugin. Estimates from satellite images, not field-verified.]]></about>
    <version>{ver}</version>
    <qgis_minimum_version>3.34</qgis_minimum_version>
    <homepage>{REPO}</homepage>
    <file_name>{zp.name}</file_name>
    <author_name>Faisal Alaa</author_name>
    <download_url>{REPO}/releases/download/v{ver}/{zp.name}</download_url>
    <uploaded_by>Faisalalyaseein</uploaded_by>
    <experimental>False</experimental>
    <deprecated>False</deprecated>
    <tracker>{REPO}/issues</tracker>
    <repository>{REPO}</repository>
    <tags>flood,sentinel-2,water,processing,euphrates</tags>
    <icon>icon.svg</icon>
    <server>False</server>
  </pyqgis_plugin>
</plugins>
"""
(out_dir / "plugins.xml").write_text(xml, encoding="utf-8")
(root / "plugins.xml").write_text(xml, encoding="utf-8")        # the copy in the repository: its raw address is the plugin repository URL
with zipfile.ZipFile(zp) as z:
    bad, n = z.testzip(), len(z.namelist())
print(f"{zp.name}: {n} files, {zp.stat().st_size / 1e6:.1f} MB, integrity_first_bad={bad}")
print("plugins.xml written next to it")
