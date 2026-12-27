"""The English copy of a finished run's report and dashboard, made on request from what the run saved.

Nothing is analysed or downloaded again, and the Arabic files are not touched. Writes report/summary_en.json,
report/Inundation_report_EN.html and report/dashboard_en.html; after a review also review/summary_en.json and
review/Inundation_report_approved_EN.html. QGIS turns the summaries into PDF files.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import confirm, dashboard, lang, pipeline as P, priority, report_ar, review

OLD_RUN = ("This result was saved by an older version of the tool. Run the analysis again (the images are already stored) "
           "to get the English report.")


def _json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def inputs(run_dir: Path) -> dict:
    """What the summary was made from: saved since 5.6.0; a long run of an older version has it part by part."""
    saved = _json(run_dir / "report" / "inputs.json")
    if saved:
        return saved
    parts = [p for p in (_json(f) for f in sorted((run_dir / "parts").glob("part_*/part_extras.json"))) if p]
    if not parts:
        raise ValueError(OLD_RUN)
    from . import long_run
    meta = _json(run_dir / "metadata.json")
    return {"extras": long_run.merge_extras(parts, len(parts)), "msgs": meta.get("messages", []), "seconds": meta.get("runtime_seconds", 0)}


def _places(run_dir: Path, sub: str, radar: bool):
    data = _json(run_dir / sub / "priority.json")
    return priority.for_report(priority.translated(data, radar)) if data else None


def _write(folder: Path, s: dict, page: str) -> str:
    (folder / "summary_en.json").write_text(json.dumps(s, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    report_ar.write_html(folder / page, s)
    return str(folder / "summary_en.json")


def build(run_dir) -> dict:
    run_dir = Path(run_dir)
    report = run_dir / "report"
    arabic = _json(report / "summary.json")
    if not arabic:
        raise ValueError("This folder is not a finished run (no report/summary.json).")
    cfg = P.AnalysisConfig.from_dict(_json(run_dir / "config.json"))
    kept = inputs(run_dir)
    tab = pd.read_csv(run_dir / "tables" / "section_statistics.csv", encoding="utf-8-sig")
    images = {k: str(report / Path(v).name) for k, v in (arabic.get("images") or {}).items()}
    radar = cfg.sensor == "s1"
    record = _json(run_dir / "review" / "review.json")
    out = {"run_dir": str(run_dir), "approved_summary": ""}
    with lang.use("en"):
        msgs = list(kept.get("msgs") or [])
        s = report_ar._legend_missed(report_ar.build_summary(cfg, tab, kept["extras"], {}, msgs, images, kept.get("seconds", 0), run_dir))
        s["generated"], s["engine_version"] = arabic.get("generated", s["generated"]), arabic.get("engine_version", s["engine_version"])
        checked = confirm.load(run_dir) if radar else None
        if checked:                                          # the same line the first page of the Arabic report carries
            s["read"] = [x for x in s["read"] if not x.startswith("This is a radar result")] + [confirm.sentence(checked)]
        places = _places(run_dir, "report", radar)
        if places:
            s["priority"] = places
        out["summary"] = _write(report, s, "Inundation_report_EN.html")
        if record:
            folder = run_dir / "review"
            done = review.approved_summary(s, record, record.get("reviewer") or "-", record.get("approved_at") or s["generated"])
            done["images"] = {**s["images"], **{k: str(folder / Path(v).name) for k, v in (_json(folder / "summary.json").get("images") or {}).items()
                                               if (folder / Path(v).name).exists()}}
            ranked = _places(run_dir, "review", radar)
            done.pop("priority", None)                       # never the automatic list under an approved figure
            if ranked:
                done["priority"] = ranked
            out["approved_summary"] = _write(folder, done, "Inundation_report_approved_EN.html")
    out["dashboard"] = str(dashboard.build(run_dir, "en"))
    return out


def run(req: dict) -> dict:
    return {"type": "result", "status": "english_ready", **build(req["english"])}
