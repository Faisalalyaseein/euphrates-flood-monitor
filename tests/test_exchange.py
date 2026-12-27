"""A result goes to another computer and back: the same files, the images only when asked, and nothing outside."""
import json
import zipfile

import pytest

from engine import exchange, monitor


def _run(root):
    run = root / "out" / "flood_x"
    for rel, text in {"config.json": "{}", "report/dashboard.html": "<p>", "report/summary.json": "{}", "report/inputs.json": "{}",
                      "tables/section_statistics.csv": "a", "parts/part_001/part_extras.json": "{}", "_tmp/request.json": "{}",
                      "notes.exe": "x", "cache_files.txt": "s1/grid_a/scene_vv.tif\ns1/grid_a/missing.tif\n../../evil.tif"}.items():
        (run / rel).parent.mkdir(parents=True, exist_ok=True)
        (run / rel).write_text(text, encoding="utf-8")
    cache = root / "cache"
    (cache / "s1" / "grid_a").mkdir(parents=True)
    (cache / "s1" / "grid_a" / "scene_vv.tif").write_bytes(b"image")
    return run, cache


def test_result_travels_without_the_images_unless_asked(tmp_path):
    run, cache = _run(tmp_path)
    small = exchange.export(run, tmp_path / "small.zip", cache)
    big = exchange.export(run, tmp_path / "big.zip", cache, with_images=True)
    assert small["images"] == 0 and big["images"] == 1
    names = zipfile.ZipFile(tmp_path / "small.zip").namelist()
    assert "result/report/dashboard.html" in names and not [n for n in names if "parts/" in n or "_tmp" in n or n.endswith(".exe") or "cache/" in n]

    other = tmp_path / "other"
    got = exchange.receive(tmp_path / "big.zip", other / "results", other / "cache")
    assert got["images"] == 1 and (other / "cache" / "s1" / "grid_a" / "scene_vv.tif").read_bytes() == b"image"
    assert (other / "results" / "flood_x" / "report" / "dashboard.html").exists()
    again = exchange.receive(tmp_path / "big.zip", other / "results", other / "cache")     # never over an existing result
    assert again["run_dir"].endswith("flood_x_2") and again["images"] == 0


def test_a_package_that_reaches_outside_is_refused(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr(exchange.MANIFEST, json.dumps({"format": exchange.FORMAT, "run": "../x"}))
        z.writestr("result/../../out.txt", "x")
    with pytest.raises(ValueError, match="not allowed"):
        exchange.receive(bad, tmp_path / "results")
    assert not (tmp_path / "out.txt").exists()
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("a.txt", "x")
    with pytest.raises(ValueError, match="not a result package"):
        exchange.receive(plain, tmp_path / "results")


def test_the_counter_says_where_each_image_came_from(tmp_path):
    seen = []
    monitor.connect(seen.append)
    try:
        monitor.total_sections(3)
        monitor.section("A", 1)
        with monitor.image(1, 2, "2026-12-12", "s1"):
            monitor.used(tmp_path / "s1" / "g" / "a.tif")
        with monitor.image(2, 2, "2026-12-13", "s1"):
            monitor.downloaded(tmp_path / "s1" / "g" / "b.tif")
    finally:
        files = monitor.cache_files()
        monitor.connect()
    done = [e for e in seen if e["kind"] == "image"]
    assert [e["source"] for e in done] == ["cache", "net"] and done[-1]["net"] == 1 and done[-1]["cache"] == 1
    assert next(e for e in seen if e["kind"] == "section")["of"] == 3
    assert [e["stage"] for e in seen if e["kind"] == "stage"] == ["search", "images", "analysis"]
    assert files == ["s1/g/a.tif", "s1/g/b.tif"]


def test_stored_map_is_judged_along_the_river():
    np = pytest.importorskip("numpy")
    from engine import reference as REF
    near = np.zeros((10, 100), bool)
    near[4:6] = True                                     # the strip along the river
    valid = np.zeros_like(near)
    valid[3:7] = True                                    # data in the valley only: the high ground is «no data»
    assert valid.mean() < 0.5 and REF.covers(valid, near)
    assert not REF.covers(np.zeros_like(near), near)     # a river outside the stored map
    assert not REF.covers(valid, np.zeros_like(near))


def test_satellite_choice_prefers_optical_unless_it_would_miss_the_flood():
    from engine import choose
    opt = [{"date": "2026-12-08", "cloud_pct": 70.0, "cover_pct": 100.0}, {"date": "2026-12-11", "cloud_pct": 12.0, "cover_pct": 100.0}]
    rad = [{"date": "2026-12-12"}, {"date": "2026-12-13"}]
    assert choose.decide(opt, rad) == ("s1", "older")            # the clear picture is older than what radar saw
    assert choose.decide(opt + [{"date": "2026-12-14", "cloud_pct": 3.0, "cover_pct": 100.0}], rad) == ("s2", "clear")
    assert choose.decide(opt[:1], rad) == ("s1", "cloudy")
    assert choose.decide(opt, []) == ("s2", "clear")
    note = {"requested": "auto", "chosen": "s1", "code": "older", "optical": opt, "radar": rad}
    assert "2026-12-11" in choose.sentence(note) and "older" in choose.sentence(note, True)


def test_a_stretch_is_described_by_its_ends_and_the_dams_around_it():
    from engine import place
    route = place._iraq()

    def said(a, b):
        return place.describe(route, a, b, b - a)

    above = said(100, 180)                                   # between the border and Haditha dam
    assert "الحدود السورية" in above["position"] and "قبل سد حديثة" in above["position"]
    across = said(200, 260)                                  # over the dam
    assert "ويمر بـسد حديثة" in across["position"]
    below = said(221.5, 403.7)                               # dam to barrage
    assert below["title"] == "نهر الفرات من سد حديثة إلى سدة الرمادي"
    assert below["position"] == "بعد سد حديثة وقبل سدة الرمادي"
    assert below["start"]["river_km"] < below["end"]["river_km"]
    assert round(below["start"]["lat"], 2) == 34.20 and below["districts"][0] == "حديثة"
