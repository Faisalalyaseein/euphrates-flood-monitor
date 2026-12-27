"""For the manager and the field teams, made from a finished run:

report/موقف_المدير.html   one page: the figures, the change since the previous run, the places to visit
report/رسالة_واتساب.txt   the same in a short message ready to send
report/مواقع_الغمر.kml     the places (and the inundated patches) for a phone map or Google Earth

Nothing is downloaded and nothing is sent: the person decides what to forward.
"""
from __future__ import annotations

import html
import math
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from . import confirm, place, theme
from .dashboard import CSS, SHAPE, _json, _priority_data, _rows, _num, _pick, run_facts

BRIEF, MESSAGE, KML = "موقف_المدير.html", "رسالة_واتساب.txt", "مواقع_الغمر.kml"
TOP = 5
# added to the optical comparison line when it does not (yet) support the radar figure
RADAR_WARNING = "لا يُعتمد الرقم قبل التأكيد أو الكشف الميداني."
NEAR_M = 300.0                      # a place this close to one of the previous run is the same place
KML_COLOR = {"high": "ff1c1cb9", "medium": "ff0677d9", "low": "ff8b7464"}      # KML writes colours as aabbggrr


def maps_link(s: dict) -> str:
    return f"https://www.google.com/maps?q={s['lat']:.5f},{s['lon']:.5f}"


def _metres(a: dict, b: dict) -> float:
    dy = (a["lat"] - b["lat"]) * 111_000.0
    dx = (a["lon"] - b["lon"]) * 111_000.0 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


def previous_run(run_dir: Path, now: dict):
    """The latest run of an earlier period over the same stretch, in the same results folder. None if there is none."""
    try:
        folders = [d for d in run_dir.parent.iterdir() if d.is_dir() and d != run_dir]
    except OSError:
        return None
    found = []
    for d in folders:
        f = run_facts(d)
        if not f or f["from_km"] is None or now["from_km"] is None:
            continue
        if abs(f["from_km"] - now["from_km"]) > 1 or abs(f["to_km"] - now["to_km"]) > 1:
            continue
        if f["event"][1] < now["event"][0]:                    # a period that ended before this one began
            found.append((f["event"][1], f["mtime"], f, d))
    if not found:
        return None
    _, _, facts, folder = max(found, key=lambda x: (x[0], x[1]))
    return facts | {"path": folder}


def change_since(run_dir: Path, now: dict, sites: list, dunam: float) -> dict:
    before = previous_run(run_dir, now)
    if before is None:
        return {"line": "لا توجد نتيجة لفترة أسبق على المقطع نفسه، فلا مقارنة بعد.", "new": None}
    km2 = before["approved_km2"] if before["approved_km2"] is not None else before["new_km2"]
    old_dunam = (km2 or 0) * 400
    diff = dunam - old_dunam
    word = "زاد" if diff > 0.5 else "نقص" if diff < -0.5 else "لم يتغير"
    amount = f" {abs(diff):,.0f} دونم" if word != "لم يتغير" else ""
    line = (f"مقارنة بفترة {before['event'][0]} إلى {before['event'][1]}: الغمر {word}{amount} "
            f"(كان {old_dunam:,.0f}، صار {dunam:,.0f}).")
    old = _priority_data(before["path"], _json(before["path"] / "review" / "review.json")).get("sites")
    new = None
    if old is not None:
        fresh = [s for s in sites if all(_metres(s, o) > NEAR_M for o in old)]
        gone = [o for o in old if all(_metres(o, s) > NEAR_M for s in sites)]
        new = {(s["lat"], s["lon"]) for s in fresh}
        line += f" مواقع جديدة {len(fresh)}، باقية {len(sites) - len(fresh)}، لم تعد ظاهرة {len(gone)}."
    if before["sensor"] != now["sensor"]:
        line += " القمر مختلف بين الفترتين، فالمقارنة تقريبية."
    return {"line": line, "new": new}


def _stretch(s: dict, a, b) -> str:
    spot = s.get("place")
    if spot:
        return f"{spot['title']}، بطول {spot['length_km']:g} كم" + (f"، {spot['position']}" if spot["position"] else "")
    return "" if a is None else f"من الكيلومتر {a:g} إلى {b:g} من نقطة البداية"


def gather(run_dir: Path) -> dict | None:
    s = _json(run_dir / "report" / "summary.json")
    now = run_facts(run_dir)
    total = next((r for r in _rows(run_dir / "tables" / "section_statistics.csv") if r.get("segment_id") == "CORRIDOR"), None)
    if not s or now is None or total is None:
        return None
    review = _json(run_dir / "review" / "review.json")
    data = _priority_data(run_dir, review)
    sites = data.get("sites") or []
    if review.get("approved_m2") is not None:
        km2 = review["approved_m2"] / 1e6
    else:
        km2 = _pick(total, "newly_inundated_area_km2_filled", "newly_inundated_area_km2") or 0.0
    a, b = _num(total.get("start_chainage_km")), _num(total.get("end_chainage_km"))
    return {
        "event": now["event"], "sensor": "رادار Sentinel-1" if now["sensor"] == "s1" else "بصري Sentinel-2",
        "optical": confirm.load(run_dir), "radar": now["sensor"] == "s1", "stretch": _stretch(s, a, b), "place": s.get("place"),
        "km2": km2, "dunam": km2 * 400, "reviewer": review.get("reviewer") if review else None,
        "warning": s.get("warning") or "", "generated": s.get("generated", ""),
        "counts": data.get("counts"), "sites": sites, "change": change_since(run_dir, now, sites, km2 * 400),
    }


def _radar_line(d: dict) -> str:
    """What the optical pictures say about a radar figure, with a plain warning when they do not support it."""
    line = confirm.sentence(d.get("optical"))
    if confirm.needs_warning(d.get("optical")) and not d["reviewer"]:
        line = f"⚠ {line} {RADAR_WARNING}"
    return line


def _ends(d: dict) -> str:
    spot = d.get("place")
    if not spot:
        return ""
    return (f'<p>البداية: <bdi dir="ltr">{place.coords(spot["start"])}</bdi> · النهاية: <bdi dir="ltr">{place.coords(spot["end"])}</bdi></p>')


def message(d: dict) -> str:
    """Short Arabic text for WhatsApp."""
    lines = ["*موقف الغمر على نهر الفرات*", f"الفترة: {d['event'][0]} إلى {d['event'][1]} ({d['sensor']})"]
    if d["stretch"]:
        lines.append(f"المقطع: {d['stretch']}")
    if d.get("place"):
        lines.append(f"البداية: {place.coords(d['place']['start'])}")
        lines.append(f"النهاية: {place.coords(d['place']['end'])}")
    status = f"معتمد بعد مراجعة {d['reviewer']}" if d["reviewer"] else "آلي، بلا مراجعة"
    lines.append(f"الغمر الجديد: {d['dunam']:,.0f} دونم ({d['km2']:.2f} كم²)، {status}")
    if d["radar"]:
        lines.append(_radar_line(d))
    lines.append(d["change"]["line"])
    if d["counts"]:
        c = d["counts"]
        lines.append(f"المواقع: {c['high']} عالية، {c['medium']} متوسطة، {c['low']} منخفضة")
    if d["sites"]:
        lines.append("")
        lines.append(f"*أهم {min(TOP, len(d['sites']))} للكشف:*")
        for s in d["sites"][:TOP]:
            lines.append(f"{s['rank']}) {SHAPE[s['level']][2]}، كم {s['km']:.1f}، {s['area_dunam']:.0f} دونم: {'، '.join(s['reasons'][:2])}")
            lines.append(maps_link(s))
    lines.append("")
    if d["warning"]:
        lines.append(d["warning"])
    lines.append("تقدير من صور الأقمار، غير متحقق ميدانياً.")
    return "\n".join(lines)


_PAGE_CSS = """
.sheet{max-width:980px}.big{font-size:15px}
td[contenteditable]{min-width:90px;background:#fffdf5;border:1px dashed #cbd5e1}
textarea{width:100%;min-height:220px;font:13px/1.7 Cairo,Tahoma,sans-serif;direction:rtl;padding:8px}
.change{background:#eef6ff;border-inline-start:5px solid #1f78b4;border-radius:10px;padding:10px 14px;margin-bottom:14px;font-weight:600}
@media print{@page{size:A4 landscape;margin:9mm}.send{display:none}td[contenteditable]{border:1px solid #94a3b8;background:#fff}}
"""


def page(d: dict) -> str:
    e = html.escape
    tiles = [(f"{d['dunam']:,.0f}", "دونم غمر جديد" + (" (معتمد)" if d["reviewer"] else " (آلي)")), (f"{d['km2']:.2f} كم²", "المساحة نفسها")]
    if d["counts"]:
        tiles.append((str(d["counts"]["high"]), "موقع أولوية عالية"))
        tiles.append((str(len(d["sites"])), "مجموع المواقع"))
    tiles_html = "".join(f'<div class="tile"><b><bdi>{e(v)}</bdi></b><span>{e(c)}</span></div>' for v, c in tiles)
    fresh = d["change"]["new"] or set()
    rows = "".join(
        f'<tr><td>{s["rank"]}</td><td><span style="color:{SHAPE[s["level"]][0]};font-weight:700">{SHAPE[s["level"]][1]} '
        f'{SHAPE[s["level"]][2]}</span>{" (جديد)" if (s["lat"], s["lon"]) in fresh else ""}</td>'
        f'<td><bdi dir="ltr">{s["km"]:.1f}</bdi></td><td><bdi dir="ltr">{s["area_dunam"]:.0f}</bdi></td>'
        f'<td>{e("، ".join(s["reasons"]))}</td><td><a href="{maps_link(s)}" target="_blank" rel="noopener">الخريطة</a></td>'
        f'<td contenteditable="true"></td><td contenteditable="true"></td><td contenteditable="true"></td></tr>'
        for s in d["sites"][:TOP])
    table = ('<section class="c6" style="--c:#b91c1c"><h2>المطلوب: كشف ميداني لهذه المواقع</h2><table><thead><tr><th>#</th><th>الدرجة</th>'
             '<th>كم</th><th>دونم</th><th>السبب</th><th>المكان</th><th>المكلَّف</th><th>الموعد</th><th>نتيجة الكشف</th></tr></thead>'
             f'<tbody>{rows}</tbody></table><p class="muted">خانات المكلَّف والموعد والنتيجة تُكتب ثم تُطبع؛ لا تُحفظ في الملف.'
             f'</p></section>') if rows else '<section><p>لا توجد مساحات غمر جديدة تستدعي كشفاً.</p></section>'
    warnings = ([_radar_line(d)] if d["radar"] else []) + ([d["warning"]] if d["warning"] else [])
    warn = "".join(f'<div class="warn">{e(w)}</div>' for w in warnings)
    by = f"راجعه واعتمده: {e(d['reviewer'])}" if d["reviewer"] else "نتيجة آلية لم تُراجَع بعد"
    return f"""<!doctype html>
<html lang="ar" dir="rtl">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>موقف الغمر {e(d['event'][1])}</title><style>{CSS}{_PAGE_CSS}</style></head>
<body>
<header>{theme.logos_html()}<h1>موقف الغمر على نهر الفرات</h1><p>الفترة <bdi dir="ltr">{e(d['event'][0])}</bdi> إلى <bdi dir="ltr">{e(d['event'][1])}</bdi> · {e(d['sensor'])} · {e(d['stretch'])}</p>{_ends(d)}
<p>{by}</p></header>
<main class="sheet">
<div class="actions send"><button onclick="window.print()">اطبع أو احفظ PDF</button><button onclick="efmCopy()">انسخ رسالة واتساب</button><span id="copied" class="muted"></span></div>
{warn}
<div class="tiles">{tiles_html}</div>
<div class="change">{e(d['change']['line'])}</div>
{table}
<section class="c5 send"><h2>رسالة واتساب جاهزة</h2><textarea id="msg">{e(message(d))}</textarea></section>
<footer>تقدير من صور الأقمار، غير متحقق ميدانياً. الدرجة ترتيب للكشف وليست تقديراً للأضرار. أُعدّ من نتيجة <bdi dir="ltr">{e(d['generated'])}</bdi>.</footer>
</main>
<script>
function efmCopy() {{
  var box = document.getElementById("msg"), done = function () {{ document.getElementById("copied").textContent = "نُسخت. الصقها في واتساب."; }};
  var old = function () {{ box.select(); if (document.execCommand("copy")) {{ done(); }} }};
  if (navigator.clipboard) {{ navigator.clipboard.writeText(box.value).then(done, old); }} else {{ old(); }}
}}
</script>
</body></html>"""


def kml(d: dict, patches: dict | None = None) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape('مواقع الغمر ' + d['event'][1])}</name>"]
    for level, color in KML_COLOR.items():
        out.append(f'<Style id="{level}"><IconStyle><color>{color}</color><scale>1.1</scale></IconStyle></Style>')
    out.append('<Style id="patch"><LineStyle><color>ff1450e6</color><width>1.5</width></LineStyle>'
               '<PolyStyle><color>7f1450e6</color></PolyStyle></Style>')
    for level in KML_COLOR:
        group = [s for s in d["sites"] if s["level"] == level]
        if not group:
            continue
        out.append(f"<Folder><name>{escape(f'أولوية {SHAPE[level][2]} ({len(group)})')}</name>")
        for s in group:
            text = (f"{'، '.join(s['reasons'])}\n{s['area_dunam']:.1f} دونم، كم {s['km']:.1f}\n"
                    f"الثقة: {s['confidence']}" + (f" ({'، '.join(s['confidence_reasons'])})" if s["confidence_reasons"] else "")
                    + "\nتقدير من صور الأقمار، غير متحقق ميدانياً.")
            out.append(f"<Placemark><name>{escape(str(s['rank']) + ' ' + SHAPE[level][2])}</name>"
                       f"<description>{escape(text)}</description><styleUrl>#{level}</styleUrl>"
                       f"<Point><coordinates>{s['lon']:.5f},{s['lat']:.5f},0</coordinates></Point></Placemark>")
        out.append("</Folder>")
    features = (patches or {}).get("features") or []
    if features:
        out.append(f"<Folder><name>{escape('مساحات الغمر الجديد')}</name>")
        ring = lambda r: "<LinearRing><coordinates>" + " ".join(f"{x},{y},0" for x, y in r) + "</coordinates></LinearRing>"
        for f in features:
            g = f["geometry"]
            for rings in ([g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]):
                holes = "".join(f"<innerBoundaryIs>{ring(r)}</innerBoundaryIs>" for r in rings[1:])
                out.append(f"<Placemark><name>{f['properties']['m2']} m2</name><styleUrl>#patch</styleUrl>"
                           f"<Polygon><outerBoundaryIs>{ring(rings[0])}</outerBoundaryIs>{holes}</Polygon></Placemark>")
        out.append("</Folder>")
    out.append("</Document></kml>")
    return "\n".join(out)


def _patches(run_dir: Path, reviewed: bool) -> dict | None:
    try:
        from . import webmap
        if reviewed:
            return webmap._polygons(run_dir / "review" / "approved.gpkg", "approved_inundation")
        return webmap._polygons(run_dir / "vectors" / "flood_change.gpkg", "new_inundation_filled")
    except Exception as e:                                  # the places are still written without the outlines
        print(f"brief: no patch outlines in the KML ({e})", file=sys.stderr)
        return None


def build(run_dir) -> dict:
    """Write the three files into report/. Returns their names by kind, or {} for a folder that is not a finished run."""
    run_dir = Path(run_dir)
    d = gather(run_dir)
    if d is None:
        return {}
    folder = run_dir / "report"
    made = {}
    for kind, name, make in (("brief", BRIEF, lambda: page(d)), ("message", MESSAGE, lambda: message(d)),
                             ("kml", KML, lambda: kml(d, _patches(run_dir, d["reviewer"] is not None)))):
        try:
            (folder / name).write_text(make(), encoding="utf-8")
            made[kind] = name
        except OSError:
            pass                                             # open in another program: keep the old one
    return made
