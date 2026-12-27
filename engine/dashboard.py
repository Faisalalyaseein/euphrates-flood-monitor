"""One-page dashboard of a finished run: report/dashboard.html (Arabic), report/dashboard_en.html (English).

Built only from files already in the run folder (report/summary.json, tables/*.csv, config.json and, if there is one,
review/review.json). Nothing is searched or downloaded, and the page needs no internet to open. The page itself needs the
standard library only; the interactive map in it comes from webmap.py, and is left out where that cannot run.
"""
from __future__ import annotations

import base64
import csv
import html
import json
import sys
from pathlib import Path

from . import lang, theme
from .lang import T, english

NAME, NAME_EN = "dashboard.html", "dashboard_en.html"
MAX_RUNS = 12


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _rows(path: Path) -> list:
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _num(value) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v else None          # NaN


def _pick(row: dict, *keys) -> float | None:
    for k in keys:
        v = _num(row.get(k))
        if v is not None:
            return v
    return None


def _e(text) -> str:
    return html.escape(str(text))


def _ltr(text) -> str:
    return f'<bdi dir="ltr">{_e(text)}</bdi>'


def _km(v: float | None, digits: int = 3) -> str:
    return "-" if v is None else f"{v:,.{digits}f}"


def _bar(value: float | None, top: float) -> str:
    """A thin bar with its number next to it, growing from the right like the text."""
    if value is None:
        return '<span class="muted">-</span>'
    width = 0 if top <= 0 else max(value / top * 100, 1.5 if value > 0 else 0)
    return (f'<div class="bar"><div class="track"><i style="width:{width:.1f}%"></i></div>'
            f'<span>{_ltr(_km(value))}</span></div>')


def _image(path: Path) -> str:
    try:
        data = base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError:
        return ""
    return f'<img alt="{T("خريطة الغمر", "Inundation map")}" src="data:image/png;base64,{data}">'


def run_facts(run_dir: Path) -> dict | None:
    """The few figures of one run, for the list of runs. None when the folder is not a finished run."""
    cfg = _json(run_dir / "config.json")
    total = next((r for r in _rows(run_dir / "tables" / "corridor_summary.csv")), None)
    if not cfg or total is None:
        return None
    approved = _num(_json(run_dir / "review" / "review.json").get("approved_m2"))
    return {"folder": run_dir.name, "event": cfg.get("event") or ["", ""], "sensor": cfg.get("sensor", "s2"),
            "from_km": _num(total.get("start_chainage_km")), "to_km": _num(total.get("end_chainage_km")),
            "new_km2": _pick(total, "newly_inundated_area_km2_filled", "newly_inundated_area_km2"),
            "approved_km2": None if approved is None else approved / 1e6,
            "mtime": (run_dir / "config.json").stat().st_mtime}


def _satellite(sensor: str) -> str:
    return T("رادار ", "Radar ") + _ltr("Sentinel-1") if sensor == "s1" else T("بصري ", "Optical ") + _ltr("Sentinel-2")


def _runs_table(run_dir: Path) -> str:
    try:
        folders = [d for d in run_dir.parent.iterdir() if d.is_dir()]
    except OSError:
        return ""
    facts = sorted(filter(None, (run_facts(d) for d in folders)), key=lambda f: f["mtime"], reverse=True)[:MAX_RUNS]
    if len(facts) < 2:
        return ""
    body = []
    for f in facts:
        here = ' class="here"' if f["folder"] == run_dir.name else ""
        stretch = "-" if f["from_km"] is None else _ltr(f"{f['from_km']:g} - {f['to_km']:g}")
        body.append(f"<tr{here}><td>{_ltr(f['event'][0])} {T('إلى', 'to')} {_ltr(f['event'][1])}</td><td>{_satellite(f['sensor'])}</td>"
                    f"<td>{stretch}</td><td>{_ltr(_km(f['new_km2']))}</td><td>{_ltr(_km(f['approved_km2']))}</td></tr>")
    head = (T("فترة الغمر", "Inundation period"), T("القمر", "Satellite"), T("من كم إلى كم", "From km to km"),
            T("غمر جديد (كم²)", "New inundation (km²)"), T("المعتمد (كم²)", "Approved (km²)"))
    note = T("لا تقارن إلا تشغيلين على المقطع نفسه. الكيلومتر يُحسب من بداية المقطع أو من سد حديثة حسب طريقة التحديد.",
             "Compare only runs of the same stretch. The km is counted from the start of the stretch or from Haditha dam, depending on how it was chosen.")
    return (f'<section class="c5"><h2>{T("تشغيلات سابقة بنفس المجلد", "Earlier runs in the same folder")}</h2><table><thead><tr>'
            + "".join(f"<th>{h}</th>" for h in head) + '</tr></thead><tbody>' + "".join(body) + f'</tbody></table><p class="muted">{note}</p></section>')


CSS = theme.font_css() + """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#f3f5f6;color:#1c2529;font:15px/1.75 Cairo,"Segoe UI",Tahoma,sans-serif}
header{background:#37474F;color:#fff;padding:14px 24px;display:flow-root}
.logos{float:left;display:flex;gap:10px;align-items:center;background:#fff;border-radius:7px;padding:5px 10px;margin:4px 0}
.logos img{height:44px;max-height:44px;margin:0}
@media (max-width:700px){.logos{float:none;width:fit-content}}
header h1{margin:0;font-size:24px}
header p{margin:2px 0 0;color:#cbd5e1;font-size:13px}
main{max-width:1120px;margin:0 auto;padding:16px}
section{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:14px 16px;margin-bottom:14px}
h2{margin:0 0 10px;font-size:17px;color:#37474F;border-bottom:3px solid var(--c,#37474F);padding-bottom:4px}
.c6{--c:#b91c1c}.lv{font-weight:700;white-space:nowrap}.chip{display:inline-block;margin-inline-end:16px}
.c1{--c:#1565C0}.c2{--c:#00796B}.c3{--c:#6A1B9A}.c4{--c:#E65100}.c5{--c:#37474F}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:14px}
.tile{background:#fff;border:1px solid #dde3e6;border-inline-start:5px solid #00796B;border-radius:10px;padding:10px 14px}
.tile b{display:block;font-size:28px;color:#00796B;line-height:1.4}
.tile span{color:#64748b;font-size:13px}
.warn{background:#fdecea;border:1px solid #fca5a5;border-inline-start:5px solid #b91c1c;color:#7f1d1d;border-radius:10px;padding:10px 14px;margin-bottom:14px;font-weight:700}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px;align-items:start}
.cols section{margin-bottom:14px}
.paper{display:none}@media print{.paper{display:block}}
img{display:block;max-width:100%;max-height:640px;margin:0 auto}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{border-bottom:1px solid #e2e8f0;padding:6px 8px;text-align:right;vertical-align:middle}
th{background:#37474F;color:#fff}
tr.here td{background:#fff7ed;font-weight:700}
.bar{display:flex;align-items:center;gap:8px}
.track{flex:1;height:10px;background:#f1f5f9;border-radius:5px;min-width:60px}
.track i{display:block;height:10px;background:#e65014;border-radius:5px}
.bar span{min-width:56px;text-align:left}
.missed{color:#6d28d9;font-weight:700}
.muted{color:#64748b;font-size:12.5px}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;margin-top:8px}
.legend i{display:inline-block;width:14px;height:11px;border:1px solid #94a3b8;margin-inline-end:6px}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;margin:0}
dt{color:#64748b}dd{margin:0}
a.btn,button{font:inherit;font-size:13.5px;background:#fff;color:#1e293b;border:1px solid #94a3b8;border-radius:8px;padding:5px 14px;text-decoration:none;cursor:pointer}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
ul{margin:0;padding-inline-start:18px}
footer{color:#64748b;font-size:12px;padding:4px 0 20px}
@media print{body{background:#fff;font-size:12px}.actions{display:none}section,.tile{break-inside:avoid}
header,.tile,.warn,.track,.track i,.legend i,th,tr.here td{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _css() -> str:
    if not english():
        return CSS
    return (CSS.replace("float:left", "float:right").replace("text-align:right", "text-align:left")
            .replace(".bar span{min-width:56px;text-align:left}", ".bar span{min-width:56px;text-align:right}"))


SHAPE = {"high": ("#b91c1c", "■", "عالية", "High"), "medium": ("#d97706", "◆", "متوسطة", "Medium"), "low": ("#64748b", "●", "منخفضة", "Low")}
TOP_SITES = 15


def _sketch(data: dict) -> str:
    """The analysed river with the top places on it: shape and colour give the level, the number gives the order."""
    line, sites = data.get("line") or [], data.get("sites") or []
    if len(line) < 2 or not sites:
        return ""
    top = sites[:TOP_SITES]
    xs = [p[0] for p in line] + [s["x"] for s in top]
    ys = [p[1] for p in line] + [s["y"] for s in top]
    w, pad = 1000.0, 34.0
    span_x, span_y = max(max(xs) - min(xs), 1.0), max(max(ys) - min(ys), 1.0)
    scale = min((w - 2 * pad) / span_x, 520.0 / span_y)
    h = span_y * scale + 2 * pad
    left = (w - span_x * scale) / 2
    pos = lambda x, y: (left + (x - min(xs)) * scale, pad + (max(ys) - y) * scale)
    path = " ".join(f"{a:.1f},{b:.1f}" for a, b in (pos(*p) for p in line))
    out = [f'<polyline points="{path}" fill="none" stroke="#1f78b4" stroke-width="3" stroke-linejoin="round"/>']
    for s in sites[TOP_SITES:]:
        x, y = pos(s["x"], s["y"])
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{SHAPE[s["level"]][0]}"/>')
    placed = []
    for s in top:
        x, y = pos(s["x"], s["y"])
        mx, my = x, y - 20
        for _ in range(40):                                  # step a marker away until it covers no other
            clash = next((q for q in placed if abs(q[0] - mx) < 23 and abs(q[1] - my) < 23), None)
            if clash is None:
                break
            my -= 23
            if my < 12:
                my, mx = y + 20, mx + 23
        placed.append((mx, my))
        colour = SHAPE[s["level"]][0]
        shape = (f'<rect x="{mx - 10:.1f}" y="{my - 10:.1f}" width="20" height="20"' if s["level"] == "high" else
                 f'<path d="M{mx:.1f} {my - 13:.1f}l13 13l-13 13l-13 -13z"' if s["level"] == "medium" else
                 f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="11"')
        out.append(f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{mx:.1f}" y2="{my:.1f}" stroke="#334155" stroke-width="1"/>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="#334155"/>{shape} fill="{colour}" stroke="#fff" stroke-width="1.5"/>'
                   f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#fff">{s["rank"]}</text>')
    return (f'<svg viewBox="0 0 {w:.0f} {h:.0f}" direction="ltr" role="img" aria-label="{T("مواقع الغمر على النهر", "Inundated places along the river")}" '
            f'style="width:100%;height:auto">{"".join(out)}</svg><p class="muted">{T("الشمال إلى الأعلى. الأرقام هي ترتيب الجدول.", "North is up. The numbers are the order in the table.")}</p>')


def _priority_data(run_dir: Path, review: dict) -> dict:
    data = _json(run_dir / "review" / "priority.json") if review else {}
    return data or _json(run_dir / "report" / "priority.json")


def _web_map(run_dir: Path, cfg: dict, data: dict, review: dict) -> str:
    try:
        from . import webmap
        return webmap.section(run_dir, cfg, data, bool(review))
    except Exception as e:                                # the figures and tables matter more than the map
        print(f"dashboard: no interactive map ({e})", file=sys.stderr)
        return ""


def _brief(run_dir: Path) -> dict:
    """The manager's page and the field file are remade together with the dashboard."""
    try:
        from . import brief
        return brief.build(run_dir)
    except Exception as e:
        print(f"dashboard: no manager page or field file ({e})", file=sys.stderr)
        return {}


def priority_section(data: dict, live: bool = False) -> str:
    if not data:
        return ""
    mark = lambda lv: f'<span class="lv" style="color:{SHAPE[lv][0]}">{SHAPE[lv][1]} {T(SHAPE[lv][2], SHAPE[lv][3])}</span>'
    sep = T("، ", ", ")
    counts = " ".join(f'<span class="chip">{mark(lv)}: {data["counts"][lv]}</span>' for lv in SHAPE)
    body = []
    for s in data["sites"][:TOP_SITES]:
        km, area, at = f"{s['km']:.1f}", f"{s['area_dunam']:.1f}", f"{s['lat']:.5f}, {s['lon']:.5f}"
        body.append(f'<tr><td>{s["rank"]}</td><td>{mark(s["level"])}</td><td>{_ltr(km)}</td><td>{_ltr(area)}</td>'
                    f'<td>{_e(sep.join(s["reasons"]))}</td><td>{_e(s["confidence"])}'
                    f'<div class="muted">{_e(sep.join(s["confidence_reasons"]))}</div></td><td>{_ltr(at)}</td>'
                    + (f'<td><button type="button" onclick="efmGo({s["rank"]})">{T("على الخريطة", "Show on map")}</button></td>' if live else "") + "</tr>")
    rows = "".join(body)
    head = ("#", T("الدرجة", "Level"), T("الكيلومتر", "km"), T("دونم", "Dunam"), T("السبب", "Reason"), T("الثقة", "Confidence"), T("الإحداثيات", "Coordinates"))
    table = ('<table><thead><tr>' + "".join(f"<th>{h}</th>" for h in head) + f'{"<th></th>" if live else ""}</tr></thead><tbody>{rows}</tbody></table>'
             ) if rows else f'<p>{T("لا توجد مساحات غمر جديدة.", "No new inundation.")}</p>'
    total = len(data["sites"])
    more = (f'<p class="muted">{T(f"يظهر أول {TOP_SITES} من {total}. القائمة الكاملة في", f"The first {TOP_SITES} of {total} are shown. The full list is in")} {_ltr("tables/priority_sites.csv")}.</p>'
            if total > TOP_SITES else "")
    rules = "".join(f"<li>{_e(n)}</li>" for n in data.get("notes") or [])
    return (f'<section class="c6"><h2>{T("المواقع التي تستحق الانتباه", "Places that deserve attention")}</h2><p>{counts}</p>{"" if live else _sketch(data)}{table}{more}'
            f'<ul class="muted">{rules}</ul></section>')


def _radar_note(run_dir: Path, cfg: dict) -> str:
    if cfg.get("sensor") != "s1":
        return ""
    from . import confirm
    return f"<p><b>{_e(confirm.sentence(confirm.load(run_dir)))}</b></p>"


def build(run_dir, language: str = "ar") -> Path:
    with lang.use(language):
        return _build(Path(run_dir))


def _build(run_dir: Path) -> Path:
    s = _json(run_dir / "report" / ("summary_en.json" if english() else "summary.json"))
    cfg = _json(run_dir / "config.json")
    sections = _rows(run_dir / "tables" / "section_statistics.csv")
    total = next((r for r in sections if r.get("segment_id") == "CORRIDOR"), None)
    if not s or not cfg or total is None:
        raise FileNotFoundError(f"Not a finished run (no report or tables): {run_dir}")
    sections = [r for r in sections if r.get("segment_id") != "CORRIDOR"]
    review = _json(run_dir / "review" / "review.json")

    # ---- the figures at the top
    new = _pick(total, "newly_inundated_area_km2_filled", "newly_inundated_area_km2")
    seen = _pick(total, "valid_coverage_pct_filled", "valid_coverage_pct")
    tiles = []
    if review.get("approved_m2") is not None:
        a = review["approved_m2"] / 1e6
        km2 = T(" كم²", " km²")
        who = _e(review.get('reviewer', '-'))
        tiles.append((_km(a) + km2, T(f"المعتمد بعد المراجعة ({who})", f"Approved after review ({who})")))
        tiles.append((_km(new) + km2, T("النتيجة الآلية قبل المراجعة", "Automatic result, before review")))
        tiles.append((f"{a * 400:,.0f}", T("المعتمد بالدونم", "Approved, in dunam")))
    else:
        tiles.append((_km(new) + T(" كم²", " km²"), T("المساحة المغمورة حديثاً (آلي، بلا مراجعة)", "Newly inundated area (automatic, not reviewed)")))
        tiles.append(("-" if new is None else f"{new * 400:,.0f}", T("بالدونم", "In dunam")))
    tiles.append(("-" if seen is None else f"{seen:.1f}" + T("٪", "%"), T("نسبة الرصد الواضح", "Clearly observed")))
    missed = [r for r in sections if r.get("status") != "ok"]
    if missed:
        gap_km = f"{sum(_num(r.get('actual_length_km')) or 0 for r in missed):.0f}"
        tiles.append((T(f"{gap_km} كم", f"{gap_km} km"), T("لم تُرصد وهي خارج الحساب", "Not observed, not counted")))
    tiles_html = "".join(f'<div class="tile"><b>{v}</b><span>{c}</span></div>' for v, c in tiles)

    # ---- along the river
    values = [_pick(r, "newly_inundated_area_km2_filled", "newly_inundated_area_km2") for r in sections]
    top = max([v for v in values if v is not None] or [0])
    body = []
    for r, v in zip(sections, values):
        a, b = _num(r.get("start_chainage_km")), _num(r.get("end_chainage_km"))
        name = _ltr(r.get("segment_id", "")) if a is None else _ltr(f"{a:g} - {b:g}")
        cov = _pick(r, "valid_coverage_pct_filled", "valid_coverage_pct")
        cell = _bar(v, top) if r.get("status") == "ok" else f'<span class="missed">{T("لم يُرصد", "Not observed")}</span>'
        body.append(f"<tr><td>{name}</td><td>{cell}</td><td>{'-' if cov is None or r.get('status') != 'ok' else _ltr(f'{cov:.0f}%')}</td></tr>")
    along = (f'<section class="c3"><h2>{T("على طول النهر (كل قطاع)", "Along the river (each section)")}</h2><table><thead><tr><th>{T("الكيلومتر", "km")}</th>'
             f'<th>{T("غمر جديد (كم²)", "New inundation (km²)")}</th><th>{T("الرصد", "Observed")}</th></tr></thead><tbody>' + "".join(body) + "</tbody></table></section>")

    # ---- by date (the report's own table; the last row is the merged result)
    head = s.get("date_table_head") or []
    dates = s.get("date_table") or []
    vals = [_num(r[1]) if len(r) > 1 else None for r in dates]
    top_d = max([v for v in vals if v is not None] or [0])
    drows = "".join("<tr>" + f"<td>{_e(r[0])}</td><td>{_bar(v, top_d)}</td>" + "".join(f"<td>{_ltr(c)}</td>" for c in r[2:]) + "</tr>"
                    for r, v in zip(dates, vals))
    by_date = ("" if not dates else f'<section class="c2"><h2>{T("حسب التاريخ", "By date")}</h2><table><thead><tr>' +
               "".join(f"<th>{_e(h)}</th>" for h in head) + f"</tr></thead><tbody>{drows}</tbody></table></section>")

    # ---- the map (the reviewed picture when the result was approved)
    approved_map = run_dir / "review" / "map_flood.png"
    picture = _image(approved_map if review and approved_map.exists() else run_dir / "report" / "map_flood.png")
    legend = "".join(f'<span><i style="background:{_e(c)}"></i>{_e(t)}</span>' for t, c in s.get("legend") or [])
    places = _priority_data(run_dir, review)
    if english() and places:
        from . import priority
        places = priority.translated(places, cfg.get("sensor") == "s1")
    live = _web_map(run_dir, cfg, places, review)
    still = "c1 paper" if live else "c1"                  # with the live map on screen, the still one is for printing
    map_html = f'<section class="{still}"><h2>{T("الخريطة", "Map")}</h2>{picture}<div class="legend">{legend}</div></section>' if picture else ""

    # ---- the facts of the run, the discharge figures the user typed among them
    facts = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in s.get("meta") or [])
    facts_html = f'<section class="c4"><h2>{T("معلومات التشغيل", "Run information")}</h2><dl>{facts}</dl></section>'

    notes = "".join(f"<li>{_e(n)}</li>" for n in s.get("notes") or [])
    # relative links, so the run folder can be moved; the PDF itself is written by QGIS after the engine finishes
    links = [f'<a class="btn" href="{T("تقرير_الغمر.pdf", "Inundation_report_EN.pdf")}">{T("التقرير PDF", "PDF report")}</a>']
    if review:
        links.insert(0, f'<a class="btn" href="../review/{T("تقرير_الغمر_المعتمد.pdf", "Inundation_report_approved_EN.pdf")}">{T("التقرير المعتمد PDF", "Approved PDF report")}</a>')
    warn = f'<div class="warn">{_e(s["warning"])}</div>' if s.get("warning") else ""
    if english():                                  # the manager's page and the field file stay Arabic: link to what is there
        made = {key: name for key, name in (("kml", "مواقع_الغمر.kml"), ("brief", "موقف_المدير.html")) if (run_dir / "report" / name).exists()}
    else:
        made = _brief(run_dir)
    if "kml" in made:
        links.append(f'<a class="btn" href="{made["kml"]}" download>{T("ملف الفرق (KML)", "Field file (KML)")}</a>')
    if "brief" in made:
        links.insert(0, f'<a class="btn" href="{made["brief"]}">{T("موقف المدير", "Manager brief (Arabic)")}</a>')

    page = f"""<!doctype html>
<html lang="{'en' if english() else 'ar'}" dir="{'ltr' if english() else 'rtl'}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(s.get('title', T('داشبورد الغمر', 'Inundation dashboard')))}</title><style>{_css()}</style></head>
<body>
<header>{theme.logos_html()}<h1>{_e(s.get('title', ''))}</h1><p>{_e(s.get('subtitle', ''))}</p>
<p>{_satellite(cfg.get('sensor', 's2'))} · {T("تقدير من صور الأقمار، غير متحقق ميدانياً", "Estimated from satellite images, not field-verified")}</p>{_radar_note(run_dir, cfg)}</header>
<main>
<div class="actions">{''.join(links)}<button onclick="window.print()">{T("اطبع الصفحة", "Print this page")}</button></div>
{warn}
<div class="tiles">{tiles_html}</div>
{live}
{priority_section(places, bool(live))}
<div class="cols"><div>{map_html}</div><div>{facts_html}{by_date}{along}</div></div>
{_runs_table(run_dir)}
<section class="c5"><h2>{T("ملاحظات", "Notes")}</h2><ul>{notes}</ul></section>
<footer>{_ltr(s.get('generated', ''))} · {_ltr('Euphrates Inundation Monitor ' + str(s.get('engine_version', '')))}</footer>
</main>
</body></html>"""
    path = run_dir / "report" / (NAME_EN if english() else NAME)
    path.write_text(page, encoding="utf-8")
    return path
