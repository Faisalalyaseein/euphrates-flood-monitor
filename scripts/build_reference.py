"""Build the stored baseline reference (dry-season water mask) once, so flood runs do not download August images.

  run_qgis_python.ps1 scripts\\build_reference.py [--baseline 2026-08-01 2026-08-31] [--first EUPH_000_010 --last EUPH_050_060]

Uses a 2,000 m buffer (the widest a run may use) and all sections of the route unless --first/--last are given.
Rebuild when the river bed changes or yearly.

The build takes a long time (about a minute per 10 km section) and a network read can hang, so this script supervises
itself: it starts the real build as a child process, and if the child shows no progress for 10 minutes or fails it is
killed and started again. Every finished section is saved (reference\\_checkpoints), so a restart continues where it stopped.
Run it again at any time to resume.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STALL_S = 600


def parse():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", nargs=2, default=["2026-08-01", "2026-08-31"])
    ap.add_argument("--buffer", type=float, default=2000.0)
    ap.add_argument("--max-dates", type=int, default=6)
    ap.add_argument("--out")
    ap.add_argument("--route", default="data/euphrates_iraq_route.gpkg", help="route to cover (default: the whole Euphrates in Iraq)")
    ap.add_argument("--child", action="store_true", help="internal: run the build itself")
    return ap.parse_args()


def child(a):
    from osgeo import gdal  # noqa: F401  must precede geopandas (PROJ DLL)
    from engine import pipeline as P
    cfg = P.AnalysisConfig(baseline=tuple(a.baseline), buffer_m=a.buffer, max_dates_baseline=a.max_dates,
                           route_path=a.route, route_layer="river_route")
    tif = P.build_reference_baseline(cfg, progress=lambda m, f: print(f"[{f:4.0%}] {m}", flush=True), out_dir=a.out)
    print("reference written:", tif, flush=True)
    return 0


def supervise(a):
    out = Path(a.out) if a.out else ROOT / "reference"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "build.log"
    args = [sys.executable, "-W", "ignore", str(Path(__file__).resolve()), "--child", "--baseline", *a.baseline, "--buffer", str(a.buffer),
            "--max-dates", str(a.max_dates), "--route", a.route] + (["--out", a.out] if a.out else [])
    for attempt in range(1, 40):
        print(f"[supervisor] start {attempt}", flush=True)
        with open(log, "ab") as lf:
            proc = subprocess.Popen(args, cwd=str(ROOT), stdout=lf, stderr=subprocess.STDOUT)
            last = time.time()
            size = log.stat().st_size
            while proc.poll() is None:
                time.sleep(20)
                s = log.stat().st_size
                if s != size:
                    size, last = s, time.time()
                elif time.time() - last > STALL_S:
                    print("[supervisor] no progress for 10 minutes, restarting", flush=True)
                    proc.kill()
                    break
        if proc.returncode == 0 and "reference written" in log.read_text(encoding="utf-8", errors="replace")[-400:]:
            print("[supervisor] done", flush=True)
            return 0
        time.sleep(5)
    return 1


if __name__ == "__main__":
    a = parse()
    sys.exit(child(a) if a.child else supervise(a))
