"""Where the engine keeps its files. The plugin folder can be read-only or replaced on update, so the cache lives in the user's folders."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cache_dir() -> str:
    """Downloaded imagery windows. EFM_CACHE overrides; a cache folder next to the engine (a developer checkout) is kept in use."""
    env = os.environ.get("EFM_CACHE")
    if env:
        return env
    dev = ROOT / "cache"
    if (dev / "s2").exists():
        return str(dev)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return str(base / "EuphratesFloodMonitor" / "cache")
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return str(base / "euphrates_flood_monitor")


def runs_dir() -> str:
    """Default output folder when none is given (the QGIS tool always gives one)."""
    return str(Path.home() / "Documents" / "Euphrates_Flood_Results")
