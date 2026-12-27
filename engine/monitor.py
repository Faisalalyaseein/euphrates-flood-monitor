"""What the engine is doing right now, for the panel: the stage, the section, the image and where it came from.

Every event is a dictionary handed to the function given to connect(); with none, nothing is sent. The cache files a
run touched are remembered too, so a result can be exported with the images it was made from."""
from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path

_send = None
_state: dict = {}


def connect(send=None) -> None:
    global _send
    _send = send
    _state.clear()
    _state.update(downloads=0, net=0, cache=0, failed=0, files={}, sections=[], total=0, stage=None)


def _emit(**event) -> None:
    if _send:
        _send(event)


def total_sections(n: int) -> None:
    """A long run says how many sections there are in all its parts."""
    _state["total"] = int(n)


def section(name: str, of: int) -> None:
    if name not in _state["sections"]:
        _state["sections"].append(name)
    stage("search")
    _emit(kind="section", n=_state["sections"].index(name) + 1, of=_state["total"] or int(of), name=name)


def stage(key: str) -> None:
    """search, images, analysis, report or confirm."""
    if key != _state.get("stage"):
        _state["stage"] = key
        _emit(kind="stage", stage=key)


def used(path) -> None:
    """A cache file this run read, kept as s2/<grid>/<file>."""
    _state["files"]["/".join(Path(path).parts[-3:])] = True


def downloaded(path) -> None:
    _state["downloads"] += 1
    used(path)


def cache_files() -> list:
    return sorted(_state["files"])


def totals() -> dict:
    return {k: _state[k] for k in ("net", "cache", "failed")}


@contextmanager
def image(i: int, n: int, day, sensor: str):
    """Around the reading of one image: says which of how many, then whether it came over the internet."""
    stage("images")
    before, started = _state["downloads"], time.time()
    _emit(kind="image_start", i=i, n=n, day=str(day), sensor=sensor)
    ok = False
    try:
        yield
        ok = True
    finally:
        source = "failed" if not ok else "net" if _state["downloads"] > before else "cache"
        _state[source] += 1
        _emit(kind="image", i=i, n=n, day=str(day), sensor=sensor, source=source, seconds=round(time.time() - started, 1), **totals())
        if i >= n:
            stage("analysis")


connect()
