"""The manager's page, the WhatsApp text and the field KML."""
import csv
import json
import xml.dom.minidom

from engine import brief


def _site(rank, level, lat, lon):
    return {"rank": rank, "level": level, "lat": lat, "lon": lon, "km": 10.0 + rank, "area_dunam": 20.0, "reasons": ["مساحة <كبيرة>"],
            "confidence": "تحتاج تأكيد", "confidence_reasons": ["رادار فقط"]}


def _run(root, name, event, km2, sites, sensor="s1"):
    run = root / name
    (run / "report").mkdir(parents=True)
    (run / "tables").mkdir()
    (run / "config.json").write_text(json.dumps({"event": event, "sensor": sensor}), encoding="utf-8")
    for table in ("corridor_summary.csv", "section_statistics.csv"):
        with open(run / "tables" / table, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["segment_id", "start_chainage_km", "end_chainage_km", "newly_inundated_area_km2_filled"])
            w.writerow(["CORRIDOR", 220, 410, km2])
    (run / "report" / "summary.json").write_text(json.dumps({"title": "t", "warning": "", "generated": "g"}), encoding="utf-8")
    counts = {lv: sum(s["level"] == lv for s in sites) for lv in ("high", "medium", "low")}
    (run / "report" / "priority.json").write_text(json.dumps({"counts": counts, "sites": sites}), encoding="utf-8")
    return run


def test_change_since_the_previous_period(tmp_path):
    _run(tmp_path, "old", ["2026-11-20", "2026-11-26"], 0.5, [_site(1, "high", 33.50, 43.00), _site(2, "low", 33.70, 42.80)])
    run = _run(tmp_path, "new", ["2026-12-10", "2026-12-16"], 1.0, [_site(1, "high", 33.5001, 43.0001), _site(2, "medium", 33.60, 43.10)])
    made = brief.build(run)
    assert set(made) == {"brief", "message", "kml"}
    text = (run / "report" / brief.MESSAGE).read_text(encoding="utf-8")
    assert "زاد 200 دونم" in text and "جديدة 1، باقية 1، لم تعد ظاهرة 1" in text
    assert "https://www.google.com/maps?q=33.50010,43.00010" in text and "لم تُقارن بعد" in text
    page = (run / "report" / brief.BRIEF).read_text(encoding="utf-8")
    assert brief.RADAR_WARNING in text and brief.RADAR_WARNING in page
    assert "400" in page and "(جديد)" in page and "مساحة &lt;كبيرة&gt;" in page and 'contenteditable="true"' in page
    doc = xml.dom.minidom.parse(str(run / "report" / brief.KML))
    assert len(doc.getElementsByTagName("Placemark")) == 2


def test_the_radar_warning_goes_when_the_optical_pictures_support_it(tmp_path):
    run = _run(tmp_path, "checked", ["2026-12-10", "2026-12-16"], 1.0, [_site(1, "high", 33.5, 43.0)])
    (run / "report" / "confirm.json").write_text(json.dumps(
        {"dates": ["2026-12-21"], "seen_pct": 100.0, "water_pct": 91.0}), encoding="utf-8")
    brief.build(run)
    text = (run / "report" / brief.MESSAGE).read_text(encoding="utf-8")
    assert "2026-12-21" in text and "91٪" in text and brief.RADAR_WARNING not in text


def test_no_earlier_period_and_an_unfinished_folder(tmp_path):
    run = _run(tmp_path, "only", ["2026-12-10", "2026-12-16"], 1.0, [])
    _run(tmp_path, "same_period", ["2026-12-10", "2026-12-16"], 2.0, [])       # not "previous"
    brief.build(run)
    assert "لا توجد نتيجة لفترة أسبق" in (run / "report" / brief.MESSAGE).read_text(encoding="utf-8")
    assert brief.build(tmp_path / "nothing") == {}
