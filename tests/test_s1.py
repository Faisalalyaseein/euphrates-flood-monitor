"""Radar (Sentinel-1) classification and the discharge log, on small made-up arrays."""
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd

from engine import flowlog, s1

LAND, WATER = -9.0, -22.0


def _res(base, events):
    res = s1.Result()
    res.baseline = {145: (np.array(base, np.float32), [date(2026, 12, 6)], ["b"])}
    res.event = [s1.Pass(d, 145, "ascending", [f"e{i}"], np.array(v, np.float32)) for i, (d, v) in enumerate(events)]
    return res


def test_new_water_needs_a_clear_drop_and_wind_is_not_recession():
    #      river   flood   marginal  smooth sand  wind on river (small brightening)
    base = [[WATER, LAND, -15.0, WATER, -17.0]]
    ev = [[WATER, WATER, -16.5, WATER, -15.0]]
    obs, base_obs, bw, bv, bn = s1.classify(_res(base, [(date(2026, 12, 12), ev)]))
    water = obs[0].water[0].tolist()
    assert water == [True, True, False, True, True]        # marginal is not new; the slightly brighter river stays water
    assert bw[0].tolist() == [True, False, False, True, True]
    assert bn[0].tolist() == [1, 1, 1, 1, 1] and len(base_obs) == 1


def test_stored_water_the_radar_misses_never_becomes_new_inundation():
    base, ev = [[LAND, LAND]], [[WATER, WATER]]
    known = np.array([[True, False]])
    obs, _, bw, _, _ = s1.classify(_res(base, [(date(2026, 12, 12), ev)]), known_water=known, known_valid=np.array([[True, True]]))
    assert bw[0].tolist() == [True, False] and obs[0].water[0].tolist() == [True, True]


def test_two_passes_on_one_day_are_one_observation_and_gaps_are_not_land():
    nan = np.nan
    res = _res([[LAND, LAND]], [(date(2026, 12, 12), [[WATER, nan]]), (date(2026, 12, 12), [[nan, nan]])])
    obs = s1.classify(res)[0]
    assert len(obs) == 1 and obs[0].valid[0].tolist() == [True, False] and obs[0].water[0].tolist() == [True, False]
    assert obs[0].scene_ids == ["e0", "e1"]


def test_baseline_dates_single_day_takes_the_last_three_passes_up_to_it():
    scenes = [SimpleNamespace(obs_date=date(2026, 11, d)) for d in (6, 12, 18, 24, 30)]
    cfg = s1.S1Config()
    assert s1.baseline_dates(scenes, date(2026, 11, 26), date(2026, 11, 26), cfg) == [date(2026, 11, d) for d in (12, 18, 24)]
    spread = s1.baseline_dates(scenes, date(2026, 11, 1), date(2026, 11, 30), cfg)
    assert len(spread) == 4 and spread[0] == date(2026, 11, 6) and spread[-1] == date(2026, 11, 30)


def test_filter_keeps_gaps_and_gives_decibels():
    a = np.full((9, 9), 0.01, np.float32)
    a[4, 4] = 1.0                       # one speckle spike
    a[0, 0] = np.nan
    db = s1.to_db(a, 5)
    assert np.isnan(db[0, 0]) and abs(db[4, 4] + 20.0) < 0.01


def _table(km2):
    return pd.DataFrame([{"segment_id": "CORRIDOR", "start_chainage_km": 230.0, "end_chainage_km": 260.0,
                          "newly_inundated_area_km2_filled": km2, "newly_inundated_area_dunam_filled": km2 * 400,
                          "valid_coverage_pct_filled": 100.0}])


def test_discharge_log_only_with_a_number_and_one_row_per_run(tmp_path):
    cfg = SimpleNamespace(flow={"release_m3s": None, "source": "x"}, event=("2026-12-10", "2026-12-16"), sensor="s1")
    assert flowlog.record(tmp_path, tmp_path / "run1", cfg, _table(0.1)) is None
    cfg.flow = {"release_m3s": 1000, "syria_m3s": 0, "date": "2026-12-12", "source": "دائرة السدود"}
    path = flowlog.record(tmp_path, tmp_path / "run1", cfg, _table(0.1))
    flowlog.record(tmp_path, tmp_path / "run1", cfg, _table(0.2))          # the same run again replaces its row
    flowlog.record(tmp_path, tmp_path / "run2", cfg, _table(0.3))
    flowlog.approve(tmp_path, tmp_path / "run2", 0.25, "F")
    rows = pd.read_csv(path, encoding="utf-8-sig")
    assert rows.new_inundation_km2.tolist() == [0.2, 0.3] and rows.haditha_release_m3s.tolist() == [1000, 1000]
    assert rows.syria_inflow_m3s.isna().all() and rows.flow_source.tolist() == ["دائرة السدود"] * 2
    assert rows.approved_km2.tolist()[1] == 0.25 and pd.isna(rows.approved_km2.tolist()[0])
