"""Pieces of the statistics tab: the small overview map of the places and the box that says which images were used."""
from __future__ import annotations

import html
import math
import re

import geopandas as gpd
from shapely.geometry import Point, box

from . import admin
from .lang import T, english

_e = lambda t: html.escape(str(t))
LEVEL = {"high": "#b91c1c", "medium": "#d97706", "low": "#64748b"}

# simple line icons on a 24 grid
ICONS = {
    "map": '<path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14"/>',
    "satellite": '<path d="m13 7 4 4M7 13l4 4M9 9l6 6M10 5 5 10M19 14l-5 5M4 14a6 6 0 0 0 6 6M4 18a2 2 0 0 0 2 2"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5 9-5zM3 13l9 5 9-5"/>',
    "list": '<path d="M9 6h12M9 12h12M9 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
    "river": '<path d="M3 8c3-3 6 3 9 0s6-3 9 0M3 16c3-3 6 3 9 0s6-3 9 0"/>',
    "calendar": '<path d="M4 6h16v14H4zM4 10h16M8 3v5M16 3v5"/>',
    "info": '<path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8h.01"/>',
    "pin": '<path d="M12 21s7-6 7-12a7 7 0 1 0-14 0c0 6 7 12 7 12zM12 11a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"/>',
    "water": '<path d="M12 3s6 7 6 11a6 6 0 0 1-12 0c0-4 6-11 6-11z"/>',
    "farm": '<path d="M12 21V11M12 11C12 7 9 5 5 5c0 4 3 6 7 6zM12 13c0-4 3-6 7-6 0 4-3 6-7 6z"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"/>',
}


def icon(key: str) -> str:
    return f'<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">{ICONS[key]}</svg>'


CSS = """
.ic{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;vertical-align:-4px;margin-inline-end:6px;color:#00796B}
.tile .ic{width:24px;height:24px;float:inline-end;margin:0;opacity:.75}
.tabbar .tab .ic{color:inherit}
.over{display:block;width:100%;height:auto;background:#f1f5f9;border:1px solid #cbd5e1;border-radius:8px;cursor:pointer}
.over .dist{fill:#fff;stroke:#94a3b8;stroke-width:1.2;stroke-dasharray:6 4}
.over text.name{fill:#475569;font-size:17px;font-weight:600;text-anchor:middle;paint-order:stroke;stroke:#fff;stroke-width:4px}
.over .river{fill:none;stroke:#1f78b4;stroke-width:4;stroke-linejoin:round;stroke-linecap:round}
.over .dot{stroke:#fff;stroke-width:1.5;cursor:pointer}.over .dot:hover{stroke:#111827;stroke-width:3}
.over text.no{fill:#fff;font-size:13px;font-weight:700;text-anchor:middle;pointer-events:none}
.imgs{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin-bottom:8px}
.imgs div{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:7px 11px}
.imgs small{display:block;color:#64748b}.imgs b{font-size:15px}
.stretch{font-size:19px;font-weight:700;margin:2px 0 0}.ends span{display:block;font-size:13.5px}.ends a{font-size:12.5px}.ends{margin-top:10px}
.why{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:8px 12px}
.passes{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.passes span{border:1px solid #cbd5e1;border-radius:999px;padding:1px 10px;font-size:12.5px}
.passes span.clear{border-color:#00796B;color:#00796B;font-weight:700}.passes span.cloudy{color:#94a3b8}
"""


def place_section(spot: dict) -> str:
    """Where the stretch is: its two ends with coordinates, and what lies around them."""
    if not spot:
        return ""
    def box_(label, e):
        what = [e["near"]] if e["near"] else []
        if e["district"]:
            what.append(T(f"قضاء {e['district']}", f"{e['district']} district"))
        if e["sub"]:
            what.append(T(f"ناحية {e['sub']}", f"{e['sub']} sub-district"))
        ll = f"{e['lat']:.5f}, {e['lon']:.5f}"
        return (f'<div><small>{_e(label)}</small><b>{_e(T("، ", ", ").join(what) or ll)}</b>'
                f'<span><bdi dir="ltr">{ll}</bdi></span><span class="muted"><bdi dir="ltr">UTM 38N: {e["x"]}, {e["y"]}</bdi></span>'
                f'<a href="https://www.google.com/maps/search/?api=1&query={e["lat"]},{e["lon"]}" target="_blank" rel="noopener">{T("افتح في خرائط Google", "Open in Google Maps")}</a></div>')
    facts = [T(f"الطول على النهر: {spot['length_km']:g} كم", f"Length along the river: {spot['length_km']:g} km")]
    if spot["position"]:
        facts.append(spot["position"])
    if spot["districts"]:
        facts.append(T("أقضية: ", "Districts: ") + T("، ", ", ").join(spot["districts"]))
    km = [spot["start"]["river_km"], spot["end"]["river_km"]]
    if None not in km:
        facts.append(T(f"من كم {km[0]:.0f} إلى كم {km[1]:.0f} من الحدود السورية", f"km {km[0]:.0f} to {km[1]:.0f} from the Syrian border"))
    chips = "".join(f"<span>{_e(f)}</span>" for f in facts)
    return (f'<section class="c6"><h2>{icon("river")}{T("أين المقطع؟", "Where is this stretch?")}</h2><p class="stretch">{_e(spot["title"])}</p>'
            f'<div class="passes">{chips}</div><div class="imgs ends">{box_(T("البداية (أعلى النهر)", "Start (upstream)"), spot["start"])}'
            f'{box_(T("النهاية (أسفل النهر)", "End (downstream)"), spot["end"])}</div></section>')


def images_section(info: dict) -> str:
    """Which satellite, from which dates, and why."""
    if not info:
        return ""
    cards = [(T("القمر الصناعي", "Satellite"), info["satellite"]), (T("تواريخ صور الغمر", "Inundation image dates"), info["event_dates"]),
             (T("تواريخ المقارنة (قبل الغمر)", "Comparison dates (before)"), info["compare_dates"])]
    whole = lambda v: re.sub(r"(\d{4}-\d{2}-\d{2})", r'<bdi style="white-space:nowrap">\1</bdi>', _e(v))   # a date never breaks
    boxes = "".join(f"<div><small>{_e(k)}</small><b>{whole(v)}</b></div>" for k, v in cards)
    why = f'<p class="why">{_e(info["full"])}</p>' if info.get("full") else ""
    passes = ""
    if info.get("optical"):
        chips = "".join(
            f'<span class="{"clear" if r["cloud_pct"] <= info["clear_pct"] and r["cover_pct"] >= info["cover_pct"] else "cloudy" if r["cloud_pct"] > 50 else ""}">'
            f'<bdi>{_e(r["date"])}</bdi> · {T("غيوم", "cloud")} <bdi>{r["cloud_pct"]:.0f}%</bdi></span>' for r in sorted(info["optical"], key=lambda r: r["date"]))
        passes = (f'<div class="passes">{chips}</div><p class="muted">{T("صور Sentinel-2 الموجودة في فترة الغمر. الأخضر صافٍ. نسبة الغيوم للمشهد كله، لا للنهر وحده.", "Sentinel-2 images of the inundation period. Green is clear. Cloud is for the whole scene, not only the river.")}</p>')
    return f'<section class="c6"><h2>{icon("satellite")}{T("الصور التي استُعملت", "The images used")}</h2><div class="imgs">{boxes}</div>{why}{passes}</section>'


def overview_map(sites: list, river: list, live: bool) -> str:
    """A small drawing of the river, the districts and the places. river: [[lat, lon], ...]."""
    if not river:
        return ""
    pts = [(lon, lat) for lat, lon in river] + [(s["lon"], s["lat"]) for s in sites]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    k = math.cos(math.radians(sum(ys) / len(ys)))
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    w, h = max((x1 - x0) * k, 1e-4), max(y1 - y0, 1e-4)
    width = 1000.0
    height = min(max(width * h / w, 330.0), 560.0)
    scale = min(width * 0.88 / w, height * 0.86 / h)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    px = lambda lon, lat: (width / 2 + (lon - cx) * k * scale, height / 2 - (lat - cy) * scale)
    path = lambda coords: "M" + " L".join("%.1f %.1f" % px(lon, lat) for lon, lat, *_ in coords)
    view = box(cx - width / 2 / scale / k, cy - height / 2 / scale, cx + width / 2 / scale / k, cy + height / 2 / scale)

    districts, names = [], []
    utm = gpd.GeoSeries([Point(x0, y0), Point(x1, y1)], crs="EPSG:4326").to_crs("EPSG:32638")
    found = admin.outlines("districts", (utm.iloc[0].x - 3000, utm.iloc[0].y - 3000, utm.iloc[1].x + 3000, utm.iloc[1].y + 3000), 250.0)
    if found is not None:
        for _, row in found.to_crs("EPSG:4326").iterrows():
            geom = row.geometry.intersection(view)
            parts = [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty]
            if not parts:
                continue
            districts.append("".join(f'<path class="dist" d="{path(p.exterior.coords)}Z"/>' for p in parts))
            big = max(parts, key=lambda p: p.area)
            if big.area > 0.03 * view.area:
                at = big.representative_point()
                x, y = px(at.x, at.y)
                label = row.name_en if english() else row.name_ar
                names.append(f'<text class="name" x="{x:.0f}" y="{y:.0f}">{_e(label)}</text>')
    line = f'<path class="river" d="{path([(lon, lat) for lat, lon in river])}"/>'
    dots = []
    for s in sorted(sites, key=lambda s: -s["rank"]):
        x, y = px(s["lon"], s["lat"])
        numbered = s["rank"] <= 10
        go = f' data-go="{s["rank"]}"' if live else ""
        tip = f'{s["rank"]} · {s["area_dunam"]:.0f} {T("دونم", "dunam")}'
        dots.append(f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="{11 if numbered else 5}" fill="{LEVEL[s["level"]]}"{go}><title>{_e(tip)}</title></circle>')
        if numbered:
            dots.append(f'<text class="no" x="{x:.1f}" y="{y + 4.5:.1f}">{s["rank"]}</text>')
    hint = T("انقر الخريطة لفتح الخارطة التفاعلية، أو انقر موقعاً للذهاب إليه.", "Click the drawing to open the interactive map, or click a place to go to it.") if live else ""
    opens = ' data-show="map"' if live else ""
    return (f'<section class="c6"><h2>{icon("map")}{T("أين المواقع", "Where the places are")}</h2>'
            f'<svg class="over" viewBox="0 0 {width:.0f} {height:.0f}" direction="ltr" role="img"{opens}>{"".join(districts)}{line}{"".join(names)}{"".join(dots)}</svg>'
            f'<p class="muted">{_e(hint)} {_e(admin.credit())}</p></section>')
