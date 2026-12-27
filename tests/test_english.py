"""The English copy of the report's words and of the dashboard; the Arabic one is the default."""
import json
import re

import pytest

from engine import confirm, dashboard, english, lang, priority

from test_dashboard import _run

ARABIC = re.compile("[\u0600-\u06ff]")


def test_english_only_inside_the_block():
    assert lang.T("نعم", "yes") == "نعم"
    with lang.use("en"):
        assert lang.T("نعم", "yes") == "yes"
    assert lang.T("نعم", "yes") == "نعم"


def test_radar_line_and_priority_words_follow_the_language():
    data = {"dates": ["2026-12-21"], "seen_pct": 90.0, "water_pct": 80.0}
    site = {"area_dunam": 60, "farm_dunam": 30, "builtup_m": 20, "dates_wet": 1, "assets": [{"name": "Pump 1", "m": 0}]}
    rules = priority.load_rules()
    arabic = priority.judge(dict(site), rules, True)
    with lang.use("en"):
        assert not ARABIC.search(confirm.sentence(data)) and not ARABIC.search(confirm.sentence(None))
        en = priority.judge(dict(site), rules, True)
        assert not ARABIC.search(json.dumps([en["reasons"], en["confidence"], en["confidence_reasons"], en["level_ar"]], ensure_ascii=False))
        assert not ARABIC.search("".join(priority.rules_text(rules)))
    assert ARABIC.search(confirm.sentence(data)) and arabic["level"] == en["level"] and len(arabic["reasons"]) == len(en["reasons"])


def test_english_dashboard_is_a_separate_left_to_right_page(tmp_path):
    run = _run(tmp_path, "run1")
    arabic = dashboard.build(run)
    (run / "report" / "summary_en.json").write_text(json.dumps(
        {"title": "Report", "warning": "", "meta": [], "legend": [], "date_table_head": ["Date", "New", "Water", "Seen"],
         "date_table": [["2026-12-12", "0.40", "7", "100"]], "notes": [], "generated": "x", "engine_version": "5"}), encoding="utf-8")
    page = dashboard.build(run, "en").read_text(encoding="utf-8")
    assert 'dir="ltr"' in page and "0.500 km²" in page and "Not observed" in page
    assert 'dir="rtl"' in arabic.read_text(encoding="utf-8")                     # the Arabic page is still there
    shown = re.sub(r'<style.*?</style>|href="[^"]*"', "", page, flags=re.S)      # the brief and field file keep their Arabic names
    assert not ARABIC.search(shown)


def test_an_old_result_without_saved_inputs_says_so(tmp_path):
    with pytest.raises(ValueError, match="older version"):
        english.inputs(tmp_path)
