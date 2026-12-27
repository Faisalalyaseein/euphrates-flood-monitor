"""Keeping the disk tidy: the size of the download cache, emptying it, the duplicate files of a merged long run, and
names for result folders that say what is inside.

Standard library only: the QGIS panel loads this file by its path. Nothing here runs without being asked, except
drop_duplicates, which the engine calls after a long run has been merged completely.
"""
from __future__ import annotations

from pathlib import Path

CACHE_FOLDERS = ("s2", "s1", "anc")          # what the engine itself writes; nothing else in the folder is touched
CACHE_TYPES = (".tif", ".json", ".tmp")
TMP = "_tmp"                                 # request files and previews, inside the results folder


def _cache_files(folder):
    for sub in CACHE_FOLDERS:
        base = Path(folder) / sub
        if base.is_dir():
            for p in base.rglob("*"):
                if p.suffix.lower() in CACHE_TYPES and p.is_file() and not p.is_symlink():
                    yield p


def cache_size(folder) -> tuple:
    """(bytes, files) of the downloaded images."""
    total = count = 0
    for p in _cache_files(folder):
        try:
            total += p.stat().st_size
            count += 1
        except OSError:
            pass
    return total, count


def clear_cache(folder) -> tuple:
    """Delete the downloaded images (they are downloaded again when needed). (bytes freed, files removed, files kept)."""
    freed = removed = kept = 0
    for p in list(_cache_files(folder)):
        try:
            size = p.stat().st_size
            p.unlink()
            freed, removed = freed + size, removed + 1
        except OSError:                      # open in another program
            kept += 1
    for sub in CACHE_FOLDERS:
        base = Path(folder) / sub
        if base.is_dir():
            _drop_empty(base)
    return freed, removed, kept


def _drop_empty(folder: Path) -> None:
    for d in sorted((p for p in folder.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()                        # only succeeds when empty
        except OSError:
            pass


def human(size: float) -> str:
    for unit, step in (("GB", 1024 ** 3), ("MB", 1024 ** 2)):
        if size >= step:
            return f"{size / step:.1f} {unit}"
    return f"{size / 1024:.0f} KB"


def drop_duplicates(run_dir) -> int:
    """After a long run was merged: remove the parts' copies of what the merged folder now holds. Returns bytes freed.

    The small records of each part (settings, image ids, tables) stay. A raster is removed only when a merged raster of
    the same name exists."""
    run = Path(run_dir)
    merged_vectors = (run / "vectors" / "flood_change.gpkg").exists()
    freed = 0
    for part in sorted((run / "parts").glob("part_*")):
        doomed = []
        for f in (part / "rasters").glob("*"):
            name = f.name[:-len(".aux.xml")] if f.name.endswith(".aux.xml") else f.name
            if (run / "rasters" / name).exists():
                doomed.append(f)
        if merged_vectors:
            doomed += list((part / "vectors").glob("*"))
        if (run / "report").is_dir():
            doomed += list((part / "report").rglob("*"))
        if (run / "styles").is_dir():
            doomed += list((part / "styles").rglob("*"))
        for f in doomed:
            try:
                if f.is_file():
                    size = f.stat().st_size
                    f.unlink()
                    freed += size
            except OSError:
                pass
        _drop_empty(part)
    return freed


def result_name(out_dir, event: tuple, sensor: str, km: tuple = None) -> str:
    """flood_20261210_20261216_km220-410_radar, with _2, _3 … when that name is taken (a folder is never reused)."""
    base = f"flood_{event[0].replace('-', '')}_{event[1].replace('-', '')}"
    if km:
        base += f"_km{round(min(km))}-{round(max(km))}"
    base += {"s1": "_radar", "s2": "_optical"}.get(sensor, "_auto")
    name, n = base, 1
    while (Path(out_dir) / name).exists() or (Path(out_dir) / TMP / f"{name}_request.json").exists():
        n += 1
        name = f"{base}_{n}"
    return name
