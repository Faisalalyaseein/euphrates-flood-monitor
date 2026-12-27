"""A hanging download ends the child, the parent starts it again, and Cancel leaves nothing behind."""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from engine import guard

ROOT = Path(__file__).resolve().parents[1]


def _env(**extra):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(extra)
    return env


def test_overdue_names_only_reads_that_are_too_old():
    with guard.reading("B03 2026-12-11"):
        assert guard.overdue(60) is None
        assert guard.overdue(60, now=time.monotonic() + 61) == "B03 2026-12-11"
    assert guard.overdue(0, now=time.monotonic() + 61) is None


def test_a_real_hanging_download_ends_the_process_with_the_stall_code(tmp_path):
    """A server that accepts and never answers: the read must be given up although GDAL itself is still waiting."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    held = []
    threading.Thread(target=lambda: [held.append(server.accept()) for _ in range(8)], daemon=True).start()
    code = f'''
from osgeo import gdal
from engine import guard
gdal.SetConfigOption("GDAL_HTTP_TIMEOUT", "600")
guard.start_watch(lambda **k: print(k["message"], flush=True), limit=4, every=0.5)
with guard.reading("test image"):
    gdal.Warp("", "/vsicurl/http://127.0.0.1:{server.getsockname()[1]}/x.tif", format="MEM")
print("returned")
'''
    t0 = time.time()
    p = subprocess.run([sys.executable, "-c", code], env=_env(), capture_output=True, text=True, timeout=120)
    server.close()
    assert p.returncode == guard.STALL, p.stdout + p.stderr
    assert "test image" in p.stdout and "returned" not in p.stdout
    assert time.time() - t0 < 60


def _child(tmp_path, stalls):
    """A child that stalls `stalls` times, then succeeds; it records the result folder stamp it was given."""
    script = tmp_path / "child.py"
    script.write_text(f'''
import os, sys
from pathlib import Path
log = Path(r"{tmp_path / "tries.txt"}")
n = len(log.read_text().split()) if log.exists() else 0
with log.open("a") as f:
    f.write(os.environ["EFM_STAMP"] + " ")
sys.exit({guard.STALL} if n < {stalls} else 0)
''', encoding="utf-8")
    return [sys.executable, str(script)]


def _supervise(tmp_path, stalls):
    """Run the parent in its own process, because it writes to the real output handles."""
    cmd = _child(tmp_path, stalls)
    code = f"import sys; from engine import guard; sys.exit(guard.supervise({cmd!r}, lambda **k: print(k['type'], flush=True)))"
    p = subprocess.run([sys.executable, "-c", code], env=_env(), capture_output=True, text=True, timeout=120)
    return p, (tmp_path / "tries.txt").read_text().split()


def test_the_parent_tries_again_in_the_same_result_folder(tmp_path):
    p, stamps = _supervise(tmp_path, 2)
    assert p.returncode == 0, p.stderr
    assert len(stamps) == 3 and len(set(stamps)) == 1
    assert p.stdout.split() == ["progress", "progress"]


def test_the_parent_gives_up_with_a_clear_error(tmp_path):
    p, stamps = _supervise(tmp_path, 99)
    assert p.returncode == 2 and len(stamps) == guard.MAX_TRIES
    assert p.stdout.split()[-1] == "error"


def test_the_child_ends_when_the_parent_is_stopped(tmp_path):
    beat = tmp_path / "beat.txt"
    child = tmp_path / "child.py"
    child.write_text(f'''
import os, time
from engine import guard
guard.watch_parent(int(os.environ["EFM_PARENT"]))
while True:
    open(r"{beat}", "w").write(str(time.time()))
    time.sleep(0.2)
''', encoding="utf-8")
    code = f"from engine import guard; guard.supervise([r'{sys.executable}', r'{child}'], lambda **k: None)"
    parent = subprocess.Popen([sys.executable, "-c", code], env=_env())
    end = time.time() + 60
    while not beat.exists() and time.time() < end:
        time.sleep(0.2)
    assert beat.exists()
    parent.kill()                                  # what the Cancel button does
    parent.wait(timeout=30)
    time.sleep(2)
    stopped_at = beat.stat().st_mtime
    time.sleep(1.5)
    assert beat.stat().st_mtime == stopped_at
