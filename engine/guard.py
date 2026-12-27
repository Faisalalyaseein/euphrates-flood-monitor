"""A download that hangs must not leave the person waiting for ever.

A read of one image cannot be stopped from inside the program, so the analysis runs in a child process. The child
watches its own reads; one that does not finish within the limit ends the child with the code STALL, and the parent
starts it again. Images already downloaded are on disk, so the new child continues instead of starting over. The child
also ends by itself if the parent is stopped (the Cancel button), so nothing is left downloading in the background.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from typing import Callable, Optional

STALL = 75                      # exit code of a child that gave up on a hanging read
LIMIT_S = 300.0                 # one band of one section normally takes seconds, a slow line a minute or two
MAX_TRIES = 4

_active: dict = {}
_lock = threading.Lock()


@contextmanager
def reading(label: str):
    """Marks a network read as running, so the watcher can see how long it has been."""
    key = object()
    with _lock:
        _active[key] = (time.monotonic(), label)
    try:
        yield
    finally:
        with _lock:
            _active.pop(key, None)


def overdue(limit: float, now: Optional[float] = None) -> Optional[str]:
    """Label of the oldest read that has been running longer than `limit` seconds, else None."""
    now = time.monotonic() if now is None else now
    with _lock:
        late = sorted((t, label) for t, label in _active.values() if now - t > limit)
    return late[0][1] if late else None


def limit_seconds() -> float:
    try:
        return float(os.environ.get("EFM_READ_LIMIT_S") or LIMIT_S)
    except ValueError:
        return LIMIT_S


def start_watch(emit: Callable[..., None], limit: Optional[float] = None, every: float = 2.0, leave: Callable = os._exit):
    """Child side: end the process when a read is overdue."""
    limit = limit_seconds() if limit is None else limit

    def loop():
        while True:
            time.sleep(every)
            label = overdue(limit)
            if label:
                emit(type="progress", message=f"WARNING: reading {label} has not finished in {limit / 60:.0f} minutes.")
                sys.stdout.flush()
                leave(STALL)
                return

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


def watch_parent(pid: int):
    """Child side: end when the parent process is gone."""
    def loop():
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            h = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE: only wait for it, nothing else
            if not h:
                return
            k32.WaitForSingleObject(h, 0xFFFFFFFF)
        else:                                                    # pragma: no cover (not used on the Directorate's PCs)
            while os.getppid() == pid:
                time.sleep(2)
        os._exit(1)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


def supervise(cmd: list, emit: Callable[..., None], env: Optional[dict] = None, max_tries: int = MAX_TRIES) -> int:
    """Parent side: run `cmd` as a child that writes to our own output, and start it again after a hanging download."""
    env = dict(os.environ if env is None else env)
    env["EFM_CHILD"] = "1"
    env["EFM_PARENT"] = str(os.getpid())
    env.setdefault("EFM_STAMP", time.strftime("%Y%m%d_%H%M%S"))  # the same result folder on every try
    for n in range(1, max_tries + 1):
        sys.stdout.flush()
        rc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=sys.stdout.fileno(),
                              stderr=sys.stderr.fileno()).wait()
        if rc != STALL:
            return rc
        if n < max_tries:
            emit(type="progress", message=f"توقف التنزيل. أعيد المحاولة ({n + 1} من {max_tries})، وما نزل محفوظ. "
                                          "The download hung; trying again.")
    emit(type="error", message="التنزيل توقف عدة مرات. تأكد من الإنترنت ثم شغّل من جديد؛ الصور التي نزلت محفوظة. "
                               "The download hung several times. Check the internet connection and run again.")
    return 2
