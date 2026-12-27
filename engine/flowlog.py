"""Discharge figures the user types for a flood event, kept in a small log next to the results.

The tool does not measure discharge and does not calculate anything from these figures. It stores them with the flooded
area of the same run, so that after several events one can read "with this release, this much was flooded here".
The log (discharge_log.csv) lives in the output folder on the user's computer.
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Optional

NAME = "discharge_log.csv"
FIELDS = ["logged", "run_folder", "event_start", "event_end", "satellite", "haditha_release_m3s", "syria_inflow_m3s",
          "flow_date", "flow_source", "from_km", "to_km", "new_inundation_km2", "new_inundation_dunam", "observed_pct",
          "approved_km2", "reviewer"]


def clean(flow: Optional[dict]) -> Optional[dict]:
    """The entered figures only: positive numbers and non-empty text. None if no figure was given."""
    if not flow:
        return None
    out = {}
    for k in ("release_m3s", "syria_m3s"):
        try:
            v = float(flow.get(k))
        except (TypeError, ValueError):
            continue
        if v > 0:
            out[k] = v
    if not out:
        return None
    for k in ("date", "source"):
        if str(flow.get(k) or "").strip():
            out[k] = str(flow[k]).strip()
    return out


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:      # utf-8-sig so Excel shows Arabic text
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def record(out_dir, run_dir, cfg, table) -> Optional[Path]:
    """One row for a finished run that has discharge figures. Returns the log file (None if there is nothing to log)."""
    flow = clean(cfg.flow)
    if flow is None or table is None:
        return None
    c = table[table.segment_id == "CORRIDOR"].iloc[0]
    row = {"logged": datetime.now().strftime("%Y-%m-%d %H:%M"), "run_folder": str(run_dir),
           "event_start": cfg.event[0], "event_end": cfg.event[1], "satellite": "Sentinel-1" if cfg.sensor == "s1" else "Sentinel-2",
           "haditha_release_m3s": flow.get("release_m3s", ""), "syria_inflow_m3s": flow.get("syria_m3s", ""),
           "flow_date": flow.get("date", ""), "flow_source": flow.get("source", ""),
           "from_km": round(float(c["start_chainage_km"]), 1), "to_km": round(float(c["end_chainage_km"]), 1),
           "new_inundation_km2": round(float(c["newly_inundated_area_km2_filled"]), 4),
           "new_inundation_dunam": round(float(c["newly_inundated_area_dunam_filled"]), 1),
           "observed_pct": round(float(c["valid_coverage_pct_filled"]), 1), "approved_km2": "", "reviewer": ""}
    path = Path(out_dir) / NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, [r for r in _read(path) if r.get("run_folder") != row["run_folder"]] + [row])
    return path


def approve(out_dir, run_dir, approved_km2: float, reviewer: str) -> None:
    """Add the reviewed area to the run's row, if the run is in the log."""
    path = Path(out_dir) / NAME
    rows = _read(path)
    hit = [r for r in rows if Path(r.get("run_folder", "")) == Path(run_dir)]
    for r in hit:
        r["approved_km2"], r["reviewer"] = round(float(approved_km2), 4), reviewer
    if hit:
        _write(path, rows)
