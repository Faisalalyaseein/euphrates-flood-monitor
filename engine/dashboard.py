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
from . import admin, overview, sources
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
    head = ("#", T("الدرجة", "Level"), T("كم من البداية", "km from start"), T("دونم", "Dunam"), T("السبب", "Reason"), T("الثقة", "Confidence"), T("الإحداثيات", "Coordinates"))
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


TAB_CSS = """
header h1{font-size:21px}
.tabbar{position:sticky;top:0;z-index:1100;display:flex;gap:6px;flex-wrap:wrap;align-items:center;background:#fff;border-bottom:1px solid #cbd5e1;padding:6px 16px}
.tabbar .tab{border:0;border-bottom:3px solid transparent;border-radius:0;font-size:15px;font-weight:700;color:#64748b;padding:4px 14px}
.tabbar .tab.on{color:#00796B;border-bottom-color:#00796B}.tabbar .sp{flex:1}
main.view{max-width:1120px}.view[hidden]{display:none}
.change{background:#eef6f5;border:1px solid #b2dfdb;border-radius:10px;padding:8px 14px;margin-bottom:14px}
.tile small{display:block;color:#64748b;font-size:12px}
button.plain{border:0;background:none;padding:0;cursor:pointer;color:inherit;text-align:inherit;width:100%}
tr.go{cursor:pointer}tr.go:hover td{background:#f1f5f9}tr.partial td{color:#94a3b8}
th[data-k]{cursor:pointer;white-space:nowrap}th[data-k]::after{content:" ⇅";opacity:.6;font-size:11px}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.filters input,.filters select{font:inherit;border:1px solid #94a3b8;border-radius:8px;padding:4px 10px;min-width:240px}
.filters select{min-width:170px;background:#fff}
.filters .lvl{border-color:#cbd5e1;color:#94a3b8}.filters .lvl.on{color:var(--c);border-color:var(--c);font-weight:700}
.scroll{overflow:auto}
.maplegend{display:flex;flex-wrap:wrap;gap:2px 14px;padding:4px 10px;font-size:12px;background:#fff;border-top:1px solid #cbd5e1}
.maplegend i{display:inline-block;width:12px;height:10px;margin-inline-end:5px;border:1px solid #94a3b8}
body.explore{height:100vh;display:flex;flex-direction:column;overflow:hidden}
body.explore header{padding:6px 16px}body.explore header p{display:none}body.explore header h1{font-size:17px}
body.explore header .logos{margin:0}body.explore header .logos img{height:30px}
#v-map{flex:1;min-height:0}
@media(max-width:800px){body.explore{height:auto;display:block;overflow:auto}}
@media print{.tabbar,.filters{display:none}body.explore{height:auto;display:block;overflow:visible}
body.print-map header p{display:block;margin:0;font-size:11px}
body.print-map .maplegend{width:280mm}
.maplegend,.maplegend i{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

TAB_JS = """
(function () {
  var views = ["stats", "places", "map"];
  function has(v) { return !!document.getElementById("v-" + v); }
  function show(name) {
    if (views.indexOf(name) < 0 || !has(name)) { name = "stats"; }
    views.forEach(function (v) { if (has(v)) { document.getElementById("v-" + v).hidden = v !== name; } });
    Array.prototype.forEach.call(document.querySelectorAll(".tabbar .tab"), function (b) { b.classList.toggle("on", b.dataset.v === name); });
    document.body.classList.toggle("explore", name === "map");
    try { history.replaceState(null, "", "#" + name); } catch (e) {}
    window.scrollTo(0, 0);
    document.dispatchEvent(new CustomEvent("efm-view", { detail: name }));
  }
  window.efmShow = show;
  Array.prototype.forEach.call(document.querySelectorAll(".tabbar .tab"), function (b) { b.addEventListener("click", function () { show(b.dataset.v); }); });

  // the table of all places: search, levels, sorting by a column, and a click that opens the place on the map
  var body = document.getElementById("t-places");
  var rows = body ? Array.prototype.slice.call(body.querySelectorAll("tr")) : [];
  var on = { high: true, medium: true, low: true };
  function filter() {
    var q = (document.getElementById("t-q").value || "").trim().toLowerCase(), n = 0;
    var d = (document.getElementById("t-d") || {}).value || "";
    rows.forEach(function (r) {
      var ok = on[r.dataset.level] && (!d || r.dataset.district === d) && (!q || r.dataset.rank === q || r.textContent.toLowerCase().indexOf(q) >= 0);
      r.hidden = !ok;
      if (ok) { n += 1; }
    });
    document.getElementById("t-n").textContent = n + " / " + rows.length;
  }
  if (body) {
    document.getElementById("t-q").addEventListener("input", filter);
    if (document.getElementById("t-d")) { document.getElementById("t-d").addEventListener("change", filter); }
    Array.prototype.forEach.call(document.querySelectorAll(".filters .lvl"), function (b) {
      b.addEventListener("click", function () { on[b.dataset.l] = !on[b.dataset.l]; b.classList.toggle("on", on[b.dataset.l]); filter(); });
    });
    Array.prototype.forEach.call(document.querySelectorAll("#v-places th[data-k]"), function (th) {
      var up = false;
      th.addEventListener("click", function () {
        up = !up;
        var i = th.cellIndex;
        rows.sort(function (a, b) {
          var x = Number(a.cells[i].dataset.s), y = Number(b.cells[i].dataset.s);
          return up ? x - y : y - x;
        });
        rows.forEach(function (r) { body.appendChild(r); });
      });
    });
    filter();
    var kmz = document.getElementById("t-kmz");
    if (kmz) {
      kmz.addEventListener("click", function () {
        window.efmKmzDownload("ranks", rows.filter(function (r) { return !r.hidden; }).map(function (r) { return Number(r.dataset.rank); }));
      });
    }
  }
  // figures and rows that lead somewhere
  document.addEventListener("click", function (e) {
    var go = e.target.closest("[data-go]"), sec = e.target.closest("[data-from]"), lvl = e.target.closest("[data-level-go]");
    if (go && window.efmGo) { window.efmGo(Number(go.dataset.go)); }
    else if (e.target.closest("[data-show]")) { show(e.target.closest("[data-show]").dataset.show); }
    else if (sec && window.efmSection) { window.efmSection(Number(sec.dataset.from), Number(sec.dataset.to)); }
    else if (lvl && body) {
      Object.keys(on).forEach(function (k) { on[k] = k === lvl.dataset.levelGo; });
      Array.prototype.forEach.call(document.querySelectorAll(".filters .lvl"), function (b) { b.classList.toggle("on", on[b.dataset.l]); });
      filter();
      show("places");
    }
  });
  var all = document.getElementById("bar-kmz");
  if (all) { all.addEventListener("click", function () { window.efmKmzDownload("all"); }); }
  show(location.hash.slice(1) || "stats");
})();
"""


def _mark(level: str) -> str:
    colour, shape, ar, en = SHAPE[level]
    return f'<span class="lv" style="color:{colour}">{shape} {T(ar, en)}</span>'


def _levels_section(sites: list) -> str:
    """How many places of each level and how much land they hold, and how sure the reading is."""
    if not sites:
        return ""
    total = sum(s["area_dunam"] for s in sites) or 1.0
    body = []
    for key in SHAPE:
        mine = [s for s in sites if s["level"] == key]
        area = sum(s["area_dunam"] for s in mine)
        body.append(f'<tr class="go" data-level-go="{key}"><td>{_mark(key)}</td><td>{_ltr(str(len(mine)))}</td>'
                    f'<td><div class="bar"><div class="track"><i style="width:{100 * area / total:.1f}%;background:{SHAPE[key][0]}"></i></div>'
                    f'<span>{_ltr(f"{area:,.0f}")}</span></div></td></tr>')
    sure = {}
    for s in sites:
        sure[s["confidence"]] = sure.get(s["confidence"], 0) + 1
    confidence = "".join(f"<tr><td>{_e(k)}</td><td>{_ltr(str(v))}</td></tr>" for k, v in sorted(sure.items(), key=lambda kv: -kv[1]))
    return (f'<section class="c6"><h2>{overview.icon("layers")}{T("المواقع حسب الدرجة (انقر الدرجة لتشوف مواقعها)", "Places by level (click a level to list them)")}</h2>'
            f'<table><thead><tr><th>{T("الدرجة", "Level")}</th><th>{T("العدد", "Count")}</th><th>{T("دونم", "Dunam")}</th></tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table>'
            f'<table><thead><tr><th>{T("مدى الثقة بالقراءة", "How sure the reading is")}</th><th>{T("عدد المواقع", "Places")}</th></tr></thead>'
            f'<tbody>{confidence}</tbody></table></section>')


def _first_places(sites: list, live: bool) -> str:
    if not sites:
        return ""
    body = []
    for s in sites[:5]:
        button = f'<td><button type="button" data-go="{s["rank"]}">{T("على الخارطة", "Show on map")}</button></td>' if live else ""
        km, area = f"{s['km']:.1f}", f"{s['area_dunam']:.0f}"
        body.append(f'<tr><td>{s["rank"]}</td><td>{_mark(s["level"])}</td><td>{_ltr(km)}</td><td>{_ltr(area)}</td>'
                    f'<td>{_e(T("، ", ", ").join(s["reasons"]))}</td>{button}</tr>')
    return (f'<section class="c6"><h2>{overview.icon("pin")}{T("أول خمسة للكشف", "The first five to check")}</h2><div class="scroll"><table><thead><tr><th>#</th><th>{T("الدرجة", "Level")}</th>'
            f'<th>{T("كم", "km")}</th><th>{T("دونم", "Dunam")}</th><th>{T("السبب", "Reason")}</th>{"<th></th>" if live else ""}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div></section>')


def _places_view(data: dict) -> str:
    """Every place in one table that can be searched, sorted and filtered; a row opens the place on the map."""
    sites = data.get("sites") or []
    chips = "".join(f'<button type="button" class="lvl on" data-l="{k}" style="--c:{SHAPE[k][0]}">{SHAPE[k][1]} {T(SHAPE[k][2], SHAPE[k][3])}</button>' for k in SHAPE)
    body = []
    order = {"high": 0, "medium": 1, "low": 2}
    district_key = "district_en" if english() else "district_ar"
    names = sorted({s.get(district_key, "") for s in sites} - {""})
    districts = (f'<select id="t-d"><option value="">{T("كل الأقضية", "All districts")}</option>' +
                 "".join(f'<option value="{_e(n)}">{_e(n)} ({sum(1 for s in sites if s.get(district_key) == n)})</option>' for n in names) + "</select>") if names else ""
    for s in sites:
        farm = s.get("farm_dunam") or 0.0
        km, area, at, farmed = f"{s['km']:.1f}", f"{s['area_dunam']:.1f}", f"{s['lat']:.5f}, {s['lon']:.5f}", f"{farm:.1f}"
        body.append(f'<tr class="go" data-go="{s["rank"]}" data-rank="{s["rank"]}" data-level="{s["level"]}" data-district="{_e(s.get(district_key, ""))}">'
                    f'<td data-s="{s["rank"]}">{s["rank"]}</td><td data-s="{order[s["level"]]}">{_mark(s["level"])}</td>'
                    f'<td data-s="{s["km"]}">{_ltr(km)}</td><td>{_e(admin.place(s, english()) or "-")}</td><td data-s="{s["area_dunam"]}">{_ltr(area)}</td><td data-s="{farm}">{_ltr(farmed)}</td>'
                    f'<td>{_e(T("، ", ", ").join(s["reasons"]))}</td><td>{_e(s["confidence"])}'
                    f'<div class="muted">{_e(T("، ", ", ").join(s["confidence_reasons"]))}</div></td><td>{_ltr(at)}</td></tr>')
    head = (("#", True), (T("الدرجة", "Level"), True), (T("كم من البداية", "km from start"), True), (T("القضاء، الناحية", "District, sub-district"), False), (T("دونم", "Dunam"), True), (T("زراعة وأشجار (دونم)", "Crops and trees (dunam)"), True),
            (T("السبب", "Reason"), False), (T("الثقة", "Confidence"), False), (T("الإحداثيات", "Coordinates"), False))
    ths = "".join(f'<th data-k="1">{h}</th>' if k else f"<th>{h}</th>" for h, k in head)
    rules = "".join(f"<li>{_e(n)}</li>" for n in data.get("notes") or [])
    return (f'<section class="c6"><h2>{overview.icon("list")}{T("كل المواقع (انقر السطر ليفتح على الخارطة)", "All places (click a row to open it on the map)")}</h2>'
            f'<div class="filters"><input id="t-q" type="search" placeholder="{T("ابحث برقم الموقع أو السبب", "Search by place number or reason")}">{districts}{chips}'
            f'<bdi id="t-n" class="muted"></bdi><span style="flex:1"></span><button type="button" id="t-kmz">{T("صدّر المعروض KMZ", "Export what is listed (KMZ)")}</button>'
            f'<a class="btn" href="../tables/priority_sites.csv">{T("الجدول CSV", "Table (CSV)")}</a></div>'
            f'<div class="scroll"><table><thead><tr>{ths}</tr></thead><tbody id="t-places">{"".join(body)}</tbody></table></div>'
            f'<ul class="muted">{rules}</ul><p class="muted">{_e(admin.credit())}</p></section>')


def _change_line(run_dir: Path, sites: list, dunam: float) -> str:
    """How this run differs from the run of the period before it (Arabic only, like the manager's page)."""
    if english():
        return ""
    try:
        from . import brief
        now = run_facts(run_dir)
        return "" if now is None else brief.change_since(run_dir, now, sites, dunam)["line"]
    except Exception as e:
        print(f"dashboard: no comparison with the earlier run ({e})", file=sys.stderr)
        return ""


def _river_line(run_dir: Path, cfg: dict) -> list:
    try:
        from . import webmap
        return webmap._river(run_dir, cfg)[0]
    except Exception as e:
        print(f"dashboard: no overview drawing ({e})", file=sys.stderr)
        return []


def _build(run_dir: Path) -> Path:
    s = _json(run_dir / "report" / ("summary_en.json" if english() else "summary.json"))
    cfg = _json(run_dir / "config.json")
    sections = _rows(run_dir / "tables" / "section_statistics.csv")
    total = next((r for r in sections if r.get("segment_id") == "CORRIDOR"), None)
    if not s or not cfg or total is None:
        raise FileNotFoundError(f"Not a finished run (no report or tables): {run_dir}")
    sections = [r for r in sections if r.get("segment_id") != "CORRIDOR"]
    review = _json(run_dir / "review" / "review.json")
    places = _priority_data(run_dir, review)
    if english() and places:
        from . import priority
        places = priority.translated(places, cfg.get("sensor") == "s1")
    sites = admin.fill(places.get("sites") or [])
    live = _web_map(run_dir, cfg, places, review)
    info = sources.describe(cfg, sources.used_dates(run_dir))

    # ---- the figures at the top
    new = _pick(total, "newly_inundated_area_km2_filled", "newly_inundated_area_km2")
    seen = _pick(total, "valid_coverage_pct_filled", "valid_coverage_pct")
    km2 = T(" كم²", " km²")
    tiles = []                                                             # (value, caption, small line under it)
    if review.get("approved_m2") is not None:
        a = review["approved_m2"] / 1e6
        who = _e(review.get('reviewer', '-'))
        tiles.append((f"{a * 400:,.0f}", T("المعتمد بعد المراجعة (دونم)", "Approved after review (dunam)"), _km(a) + km2 + T("، راجعه ", ", reviewed by ") + who))
        tiles.append((_km(new) + km2, T("النتيجة الآلية قبل المراجعة", "Automatic result, before review"), ""))
        shown_km2 = a
    else:
        dunam = "-" if new is None else f"{new * 400:,.0f}"
        tiles.append((dunam, T("دونم غمر جديد (آلي، بلا مراجعة)", "Dunam newly inundated (automatic, not reviewed)"), _km(new) + km2))
        shown_km2 = new or 0.0
    if sites:
        high = sum(1 for x in sites if x["level"] == "high")
        tiles.append((str(len(sites)), T("مواقع غمر", "Inundated places"), T(f"منها {high} عالية الأهمية", f"{high} of them high level")))
        farm = sum(x.get("farm_dunam") or 0 for x in sites)
        tiles.append((f"{farm:,.0f}", T("دونم زراعة وأشجار تحت الماء", "Dunam of crops and trees under water"), T("تقدير من غطاء الأرض العالمي", "from a global land cover map")))
    tiles.append(("-" if seen is None else f"{seen:.1f}" + T("٪", "%"), T("نسبة الرصد الواضح", "Clearly observed"), ""))
    missed = [r for r in sections if r.get("status") != "ok"]
    if missed:
        gap_km = f"{sum(_num(r.get('actual_length_km')) or 0 for r in missed):.0f}"
        tiles.append((T(f"{gap_km} كم", f"{gap_km} km"), T("لم تُرصد وهي خارج الحساب", "Not observed, not counted"), ""))
    marks = ["water"] + (["water"] if review.get("approved_m2") is not None else []) + (["pin", "farm"] if sites else []) + ["eye", "info"]
    tiles_html = "".join(f'<div class="tile">{overview.icon(marks[min(i, len(marks) - 1)])}<b><bdi>{v}</bdi></b><span>{c}</span>{f"<small>{n}</small>" if n else ""}</div>'
                         for i, (v, c, n) in enumerate(tiles))

    # ---- along the river
    values = [_pick(r, "newly_inundated_area_km2_filled", "newly_inundated_area_km2") for r in sections]
    top = max([v for v in values if v is not None] or [0])
    body = []
    for r, v in zip(sections, values):
        a, b = _num(r.get("start_chainage_km")), _num(r.get("end_chainage_km"))
        name = _ltr(r.get("segment_id", "")) if a is None else _ltr(f"{a:g} - {b:g}")
        cov = _pick(r, "valid_coverage_pct_filled", "valid_coverage_pct")
        cell = _bar(v, top) if r.get("status") == "ok" else f'<span class="missed">{T("لم يُرصد", "Not observed")}</span>'
        go = f' class="go" data-from="{a}" data-to="{b}"' if live and a is not None and b is not None else ""
        body.append(f"<tr{go}><td>{name}</td><td>{cell}</td><td>{'-' if cov is None or r.get('status') != 'ok' else _ltr(f'{cov:.0f}%')}</td></tr>")
    hint = T("، انقر السطر ليفتح على الخارطة", ", click a row to open it on the map") if live else ""
    along = (f'<section class="c3"><h2>{overview.icon("river")}{T("على طول النهر (كل قطاع)", "Along the river (each section)")}<span class="muted">{hint}</span></h2><table><thead><tr><th>{T("الكيلومتر", "km")}</th>'
             f'<th>{T("غمر جديد (كم²)", "New inundation (km²)")}</th><th>{T("الرصد", "Observed")}</th></tr></thead><tbody>' + "".join(body) + "</tbody></table></section>")

    # ---- by date (the report's own table; the last row is the merged result)
    head = s.get("date_table_head") or []
    dates = s.get("date_table") or []
    vals = [_num(r[1]) if len(r) > 1 else None for r in dates]
    top_d = max([v for v in vals if v is not None] or [0])
    little = lambda r: len(r) > 3 and _num(r[3]) is not None and _num(r[3]) < 50
    drows = "".join(("<tr class='partial'>" if little(r) else "<tr>") + f"<td>{_e(r[0])}</td><td>{_bar(v, top_d)}</td>" + "".join(f"<td>{_ltr(c)}</td>" for c in r[2:]) + "</tr>"
                    for r, v in zip(dates, vals))
    faded = (f'<p class="muted">{T("الأسطر الباهتة: ذلك التاريخ رصد أقل من نصف المنطقة، فلا تُقارن مساحته.", "Faded rows: that date saw less than half of the area, so its figure is not compared.")}</p>'
             if any(little(r) for r in dates) else "")
    by_date = ("" if not dates else f'<section class="c2"><h2>{overview.icon("calendar")}{T("حسب التاريخ", "By date")}</h2><table><thead><tr>' +
               "".join(f"<th>{_e(h)}</th>" for h in head) + f"</tr></thead><tbody>{drows}</tbody></table>{faded}</section>")

    # ---- the still picture: on screen only when there is no live map, always on paper
    approved_map = run_dir / "review" / "map_flood.png"
    picture = _image(approved_map if review and approved_map.exists() else run_dir / "report" / "map_flood.png")
    legend = "".join(f'<span><i style="background:{_e(c)}"></i>{_e(t)}</span>' for t, c in s.get("legend") or [])
    still = "c1 paper" if live else "c1"
    map_html = f'<section class="{still}"><h2>{overview.icon("map")}{T("الخريطة", "Map")}</h2>{picture}<div class="legend">{legend}</div></section>' if picture else ""

    # ---- the facts of the run, the discharge figures the user typed among them
    facts = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in s.get("meta") or [])
    facts_html = f'<section class="c4"><h2>{overview.icon("info")}{T("معلومات التشغيل", "Run information")}</h2><dl>{facts}</dl></section>'
    notes = "".join(f"<li>{_e(n)}</li>" for n in s.get("notes") or [])

    # ---- the bar with the tabs and the files (relative links, so the run folder can be moved)
    links = [f'<a class="btn" href="{T("تقرير_الغمر.pdf", "Inundation_report_EN.pdf")}">{T("التقرير PDF", "PDF report")}</a>']
    if review:
        links.insert(0, f'<a class="btn" href="../review/{T("تقرير_الغمر_المعتمد.pdf", "Inundation_report_approved_EN.pdf")}">{T("التقرير المعتمد PDF", "Approved PDF report")}</a>')
    if english():                                  # the manager's page stays Arabic: link to what is there
        made = {key: name for key, name in (("kml", "مواقع_الغمر.kml"), ("brief", "موقف_المدير.html")) if (run_dir / "report" / name).exists()}
    else:
        made = _brief(run_dir)
    if "brief" in made:
        links.insert(0, f'<a class="btn" href="{made["brief"]}">{T("موقف المدير", "Manager brief (Arabic)")}</a>')
    if live:
        links.append(f'<button type="button" id="bar-kmz">{T("صدّر KMZ", "Export KMZ")}</button>')
    elif "kml" in made:
        links.append(f'<a class="btn" href="{made["kml"]}" download>{T("ملف الفرق (KML)", "Field file (KML)")}</a>')

    tabs = [("stats", T("الإحصائيات", "Statistics"))]
    if sites:
        tabs.append(("places", T("استكشاف المواقع", "Explore places")))
    if live:
        tabs.append(("map", T("الخارطة", "Map")))
    marks = {"stats": "layers", "places": "list", "map": "map"}
    tab_html = "".join(f'<button type="button" class="tab" data-v="{k}">{overview.icon(marks[k])}{t}</button>' for k, t in tabs)

    warn = f'<div class="warn">{_e(s["warning"])}</div>' if s.get("warning") else ""
    change = _change_line(run_dir, sites, shown_km2 * 400)
    change_html = f'<div class="change">{_e(change)}</div>' if change else ""
    river = _river_line(run_dir, cfg) if sites else []
    drawing = overview.overview_map(sites, river, bool(live)) if sites else ""
    spot = s.get("place") or {}
    stats = (f'{warn}<div class="tiles">{tiles_html}</div>{change_html}{overview.place_section(spot)}{drawing}{overview.images_section(info)}'
             f'<div class="cols"><div>{_levels_section(sites)}{along}{map_html}</div><div>{_first_places(sites, bool(live))}{by_date}{facts_html}</div></div>'
             f'{_runs_table(run_dir)}'
             f'<section class="c5"><h2>{T("ملاحظات", "Notes")}</h2><ul>{notes}</ul></section>'
             f'<footer>{_ltr(s.get("generated", ""))} · {_ltr("Euphrates Inundation Monitor " + str(s.get("engine_version", "")))}</footer>')
    places_view = f'<main class="view" id="v-places" hidden>{_places_view(places)}</main>' if sites else ""
    map_view = ""
    if live:
        key = [(T("غمر جديد", "New inundation"), "#e65014"), (T("مياه المقارنة", "Water before"), "#1f78b4"), (T("خط النهر", "River"), "#14289f")]
        key += [(f"{SHAPE[k][1]} {T(SHAPE[k][2], SHAPE[k][3])}", SHAPE[k][0]) for k in SHAPE]
        if missed:
            key.append((T("ما انشاف", "Not observed"), "#7e22ce"))
        keys = "".join(f'<span><i style="background:{c}"></i>{_e(t)}</span>' for t, c in key)
        map_view = f'<div class="view" id="v-map" hidden>{live.replace("<!--legend-->", f"<div class=maplegend>{keys}</div>")}</div>'

    page = f"""<!doctype html>
<html lang="{'en' if english() else 'ar'}" dir="{'ltr' if english() else 'rtl'}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(s.get('title', T('داشبورد الغمر', 'Inundation dashboard')))}</title><style>{_css()}{TAB_CSS}{overview.CSS}</style></head>
<body>
<header>{theme.logos_html()}<h1>{_e(s.get('title', ''))}</h1><p>{_e(s.get('subtitle', ''))}{_e(T('، ', ', ') + spot['position'] if spot.get('position') and not (spot['start']['near'] and spot['end']['near']) else '')}</p>
<p>{_e(info["satellite_line"])} · {T("صور الغمر:", "Inundation images:")} {_e(info["event_dates"])} · {T("تقدير من صور الأقمار، غير متحقق ميدانياً", "Estimated from satellite images, not field-verified")}</p>{_radar_note(run_dir, cfg)}</header>
<nav class="tabbar">{tab_html}<span class="sp"></span>{''.join(links)}<button type="button" onclick="window.print()">{T("اطبع الصفحة", "Print this page")}</button></nav>
<main class="view" id="v-stats">{stats}</main>
{places_view}
{map_view}
<script>{TAB_JS}</script>
</body></html>"""
    path = run_dir / "report" / (NAME_EN if english() else NAME)
    path.write_text(page, encoding="utf-8")
    return path
