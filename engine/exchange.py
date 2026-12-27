"""Send a result to another computer and open one that was received.

The export is one zip: the result folder (what the report, dashboard, layers and review need) and, if asked for, the
downloaded images the run was made from, so the other computer can run it again without downloading them. The import
takes only the kinds of file such a package holds and never writes outside the two folders it is given."""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path, PurePosixPath

try:
    from . import __version__
except ImportError:                                  # loaded on its own inside QGIS, only to look at sizes
    __version__ = ""

FORMAT = "efm-result-1"
MANIFEST = "efm_export.json"
KEEP = {".json", ".csv", ".tif", ".gpkg", ".pdf", ".html", ".png", ".qml", ".qpt", ".qgz", ".txt", ".md", ".kml", ".kmz"}
STORED = {".tif", ".png", ".pdf", ".qgz", ".kmz"}                       # already compressed
IMAGE = re.compile(r"^(s1|s2)/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+\.(tif|json)$")
MAX_BYTES = 30_000_000_000
NOTE = """حزمة نتيجة من أداة غمر نهر الفرات
افتحها من الأداة: تبويب «النتائج» ثم «افتح نتيجة مستلمة».
أو فك الضغط وافتح الملف result/report/dashboard.html بالمتصفح.
النتيجة تقدير من صور الأقمار، غير متحقق ميدانياً.

A result from the Euphrates Inundation Monitor
Open it in the tool: Results tab, then "Open a received result".
Or unzip it and open result/report/dashboard.html in a browser.
An estimate from satellite images, not field-verified.
"""


def result_files(run_dir: Path) -> list:
    """(file, name inside the zip) for everything another computer needs."""
    run_dir = Path(run_dir)
    keep_parts = not (run_dir / "report" / "inputs.json").exists()      # older long runs rebuild their report from these
    out = []
    for f in sorted(run_dir.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in KEEP:
            continue
        rel = f.relative_to(run_dir)
        if "_tmp" in rel.parts or f.name.endswith(".part.tif"):
            continue
        if rel.parts[0] == "parts" and not (keep_parts and f.name == "part_extras.json"):
            continue
        out.append((f, "result/" + rel.as_posix()))
    return out


def image_files(run_dir: Path, cache_dir) -> list:
    """(file, name inside the zip) for the cached images this run read, when it recorded them."""
    try:
        names = (Path(run_dir) / "cache_files.txt").read_text(encoding="utf-8").split("\n")
    except OSError:
        return []
    cache = Path(cache_dir)
    return [(cache / n, "cache/" + n) for n in names if IMAGE.match(n) and (cache / n).is_file()]


def size_of(files: list) -> int:
    return sum(f.stat().st_size for f, _ in files)


def export(run_dir, target, cache_dir=None, with_images: bool = False) -> dict:
    run_dir, target = Path(run_dir), Path(target)
    if not (run_dir / "config.json").exists():
        raise ValueError("This folder is not a finished result (no config.json).")
    files = result_files(run_dir)
    images = image_files(run_dir, cache_dir) if with_images and cache_dir else []
    manifest = {"format": FORMAT, "run": run_dir.name, "version": __version__, "images": len(images)}
    part = target.with_name(target.name + ".part")
    try:
        with zipfile.ZipFile(part, "w", allowZip64=True) as z:
            z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False), zipfile.ZIP_DEFLATED)
            z.writestr("اقرأني - READ ME.txt", NOTE, zipfile.ZIP_DEFLATED)
            for f, name in files + images:
                z.write(f, name, zipfile.ZIP_STORED if f.suffix.lower() in STORED else zipfile.ZIP_DEFLATED)
        part.replace(target)
    finally:
        if part.exists():
            part.unlink()
    return {"path": str(target), "files": len(files), "images": len(images), "bytes": target.stat().st_size}


def _safe(name: str) -> bool:
    p = PurePosixPath(name)
    return not ("\\" in name or ":" in name or p.is_absolute() or ".." in p.parts)


def _write(z: zipfile.ZipFile, info, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with z.open(info) as src, open(part, "wb") as dst:
        while True:
            block = src.read(1 << 20)
            if not block:
                break
            dst.write(block)
    part.replace(path)


def receive(package, results_dir, cache_dir=None) -> dict:
    """Unpack a received package into a new folder of `results_dir`. Images already on this computer are kept as they are."""
    try:
        z = zipfile.ZipFile(package)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError(f"This is not a result package: {e}")
    with z:
        try:
            manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
        except (KeyError, ValueError):
            raise ValueError("This zip is not a result package of this tool.")
        if manifest.get("format") != FORMAT:
            raise ValueError("This package was made by a different version of the tool.")
        infos = [i for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in infos) > MAX_BYTES:
            raise ValueError("The package is too large.")
        if not all(_safe(i.filename) for i in infos):
            raise ValueError("The package holds file names that are not allowed, so nothing was unpacked.")
        name = re.sub(r"[^\w\-. ]", "_", str(manifest.get("run") or "received")).strip(". ") or "received"
        root = Path(results_dir)
        run_dir, k = root / name, 2
        while run_dir.exists():
            run_dir, k = root / f"{name}_{k}", k + 1
        files = images = 0
        for i in infos:
            if i.filename.startswith("result/") and PurePosixPath(i.filename).suffix.lower() in KEEP:
                _write(z, i, run_dir / i.filename[len("result/"):])
                files += 1
            elif i.filename.startswith("cache/") and cache_dir and IMAGE.match(i.filename[len("cache/"):]):
                target = Path(cache_dir) / i.filename[len("cache/"):]
                if not target.exists():
                    _write(z, i, target)
                    images += 1
    if not (run_dir / "config.json").exists():
        raise ValueError("The package holds no finished result.")
    return {"run_dir": str(run_dir), "files": files, "images": images}
