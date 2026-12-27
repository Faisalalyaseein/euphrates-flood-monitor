"""The dashboard page is built from the files of a finished run, without any image."""
import json

import pytest

from engine import dashboard

COLS = "segment_id,start_chainage_km,end_chainage_km,actual_length_km,newly_inundated_area_km2_filled,valid_coverage_pct_filled,status\n"


def _run(root, name, total=0.5):
    run = root / name
    (run / "report").mkdir(parents=True)
    (run / "tables").mkdir()
    (run / "config.json").write_text(json.dumps({"event": ["2026-12-10", "2026-12-16"], "sensor": "s1"}), encoding="utf-8")
    (run / "report" / "summary.json").write_text(json.dumps(
        {"title": "تقرير", "warning": "10 كم لم تُرصد", "meta": [["التصريف", "<b>1000</b>"]], "legend": [["غمر", "#e65014"]],
         "date_table_head": ["التاريخ", "غمر", "ماء", "رصد"], "date_table": [["2026-12-12", "0.40", "7", "100"]],
         "notes": ["ملاحظة"], "generated": "x", "engine_version": "3"}), encoding="utf-8")
    body = COLS + f"A,230,240,10,{total},100,ok\nB,240,250,10,,0,no_imagery\n"
    (run / "tables" / "section_statistics.csv").write_text(body + f"CORRIDOR,230,250,20,{total},99,ok\n", encoding="utf-8")
    (run / "tables" / "corridor_summary.csv").write_text(COLS + f"CORRIDOR,230,250,20,{total},99,ok\n", encoding="utf-8")
    return run


def test_page_shows_the_figures_the_gap_and_escapes_typed_text(tmp_path):
    page = dashboard.build(_run(tmp_path, "run1")).read_text(encoding="utf-8")
    assert 'dir="rtl"' in page and "0.500 كم²" in page and "200" in page          # km2 and dunam
    assert "لم يُرصد" in page and "10 كم لم تُرصد" in page and "&lt;b&gt;1000" in page
    assert "تشغيلات سابقة" not in page and "http" not in page                    # one run only; nothing from outside


def test_approved_figure_leads_and_earlier_runs_are_listed(tmp_path):
    _run(tmp_path, "run0", total=0.1)
    run = _run(tmp_path, "run1")
    (run / "review").mkdir()
    (run / "review" / "review.json").write_text(json.dumps({"approved_m2": 250000.0, "reviewer": "F"}), encoding="utf-8")
    page = dashboard.build(run).read_text(encoding="utf-8")
    assert page.index("المعتمد بعد المراجعة") < page.index("النتيجة الآلية قبل المراجعة")
    assert "0.250 كم²" in page and "تشغيلات سابقة" in page and "0.100" in page


def test_an_unfinished_folder_is_refused(tmp_path):
    with pytest.raises(FileNotFoundError):
        dashboard.build(tmp_path)
