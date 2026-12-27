"""The radar figure is compared with optical pictures taken after it, never before."""
from datetime import date
from types import SimpleNamespace as S

from engine import confirm, priority


def test_only_clear_dates_on_or_after_the_radar_date_earliest_first():
    scenes = [S(obs_date=date(2026, 12, 11), cloud_pct=5), S(obs_date=date(2026, 12, 16), cloud_pct=91),
              S(obs_date=date(2026, 12, 23), cloud_pct=0), S(obs_date=date(2026, 12, 21), cloud_pct=1),
              S(obs_date=date(2026, 12, 26), cloud_pct=10)]
    assert confirm.clear_dates(scenes, date(2026, 12, 13)) == [date(2026, 12, 21), date(2026, 12, 23)]


def test_verdicts():
    assert confirm.verdict(100, 91) == "confirmed"
    assert confirm.verdict(100, 30) == "partly"
    assert confirm.verdict(100, 0) == "not_shown"
    assert confirm.verdict(10, 90) == "unseen"
    assert confirm.verdict(None, None) == "unseen"


def test_the_warning_stays_until_the_optical_pictures_support_the_figure():
    assert confirm.needs_warning(None)
    assert confirm.needs_warning({"dates": []})
    assert confirm.needs_warning({"dates": ["2026-12-21"], "seen_pct": 100, "water_pct": 20})
    assert not confirm.needs_warning({"dates": ["2026-12-21"], "seen_pct": 100, "water_pct": 92})
    assert "2026-12-21" in confirm.sentence({"dates": ["2026-12-21"], "seen_pct": 100, "water_pct": 92})


def test_a_radar_place_says_what_the_optical_picture_showed():
    rules = priority.load_rules()
    base = {"area_dunam": 60.0, "farm_dunam": 0.0, "builtup_m": None, "dates_wet": 1, "river_m": 50, "assets": []}
    assert priority.judge(dict(base), rules, radar=True)["confidence_reasons"][0] == "رادار فقط"
    seen = dict(base, optical_seen_pct=100.0, optical_water_pct=90.0, optical_dates="2026-12-21")
    j = priority.judge(seen, rules, radar=True)
    assert j["confidence"] == "يؤكده البصري" and j["level"] == "high"
    dry = priority.judge(dict(seen, optical_water_pct=0.0), rules, radar=True)
    assert dry["confidence"] == "لم يظهر في البصري" and dry["level"] == "high"      # importance is not confidence
    cloudy = priority.judge(dict(base, optical_seen_pct=0.0, optical_water_pct=0.0, optical_dates=""), rules, radar=True)
    assert "لا صورة بصرية صافية بعد" in cloudy["confidence_reasons"]
