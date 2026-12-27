"""Where a stretch is, in words a reader knows: its two ends, the districts, and the dams around it."""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point
from shapely.ops import substring

from . import admin
from .lang import T, english

ROOT = Path(__file__).resolve().parents[1]
NEAR_KM = 2.0                                  # an end this close along the river to a dam is "at" it
ON_RIVER_M = 3000.0                            # farther than this from the Iraq river line: not on it


def landmarks(route) -> list:
    """The dams and the border, each with its kilometre along the Iraq river line, upstream first."""
    path = ROOT / "data" / "landmarks.json"
    if not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))["places"]
    pts = gpd.GeoSeries([Point(r["lon"], r["lat"]) for r in rows], crs=4326).to_crs(32638)
    return sorted((dict(r, km=route.project(p) / 1000.0) for r, p in zip(rows, pts)), key=lambda r: r["km"])


def _iraq():
    g = gpd.read_file(ROOT / "data" / "euphrates_iraq_route.gpkg", layer="river_route").to_crs(32638)
    return g.geometry.iloc[0]


def _name(r) -> str:
    return r["en"] if english() else r["ar"]


def describe(line, from_km: float, to_km: float, length_km: float) -> dict | None:
    """line: the line the run's kilometres are measured along (UTM 38N); from_km..to_km: the analysed part of it."""
    part = substring(line, from_km * 1000.0, to_km * 1000.0)
    if part.is_empty or part.geom_type != "LineString":
        return None
    route = _iraq()
    ends = [Point(part.coords[0]), Point(part.coords[-1])]
    km = [route.project(p) / 1000.0 if route.distance(p) <= ON_RIVER_M else None for p in ends]
    if None not in km and km[0] > km[1]:       # the start is always the upstream end
        ends, km = ends[::-1], km[::-1]
    ll = gpd.GeoSeries(ends, crs=32638).to_crs(4326)
    names = admin.names([(p.x, p.y) for p in ends])
    marks = landmarks(route) if None not in km else []
    out = []
    for p, xy, k, n in zip(ll, ends, km, names):
        near = next((_name(m) for m in marks if k is not None and abs(m["km"] - k) <= NEAR_KM), "")
        district = n["district_en" if english() else "district_ar"]
        out.append({"lat": round(p.y, 5), "lon": round(p.x, 5), "x": round(xy.x), "y": round(xy.y), "river_km": None if k is None else round(k, 1),
                    "near": near, "district": district, "sub": n["sub_en" if english() else "sub_ar"]})

    districts = _districts(part, reverse=bool(None not in km and route.project(Point(part.coords[0])) > route.project(Point(part.coords[-1]))))

    def said(e):
        if e["near"]:
            return e["near"]
        if e["district"]:
            return T(f"قضاء {e['district']}", f"{e['district']} district")
        return f"{e['lat']}, {e['lon']}"

    a, b = said(out[0]), said(out[1])
    title = (T(f"نهر الفرات في {a}", f"The Euphrates in {a}") if a == b
             else T(f"نهر الفرات من {a} إلى {b}", f"The Euphrates from {a} to {b}"))
    position = ""
    if marks:
        k0, k1 = km
        up = [m for m in marks if m["km"] <= k0 + NEAR_KM]
        down = [m for m in marks if m["km"] >= k1 - NEAR_KM]
        inside = [_name(m) for m in marks if k0 + NEAR_KM < m["km"] < k1 - NEAR_KM]
        bits = []
        if up:
            bits.append(T(f"بعد {_name(up[-1])}", f"downstream of {_name(up[-1])}"))
        if down:
            bits.append(T(f"وقبل {_name(down[0])}" if up else f"قبل {_name(down[0])}", f"upstream of {_name(down[0])}"))
        if inside:
            bits.append(T("ويمر بـ" + " و".join(inside) + " (جزء قبله وجزء بعده)", "passing " + ", ".join(inside)))
        position = T(" ", ", ").join(bits)
    return {"title": title, "position": position, "length_km": round(float(length_km), 1), "districts": districts, "start": out[0], "end": out[1]}


def _districts(part, reverse: bool) -> list:
    """Names of the districts the stretch passes, upstream first. A district it only brushes is left out."""
    g = admin.layer("districts")
    if g is None:
        return []
    found = []
    for r in g.itertuples():
        piece = part.intersection(r.geometry)
        if piece.length >= 2000.0:
            found.append((part.project(piece.representative_point()), r.name_en if english() else r.name_ar))
    return [name for _, name in sorted(found, reverse=reverse)]


def coords(e: dict) -> str:
    return f"{e['lat']:.5f}, {e['lon']:.5f}"


def end_text(e: dict) -> str:
    """Coordinates, then what is there."""
    what = [e["near"]] if e["near"] else []
    if e["district"]:
        what.append(T(f"قضاء {e['district']}", f"{e['district']} district"))
    ltr = coords(e) if english() else f"\u202a{coords(e)}\u202c"
    return f"{ltr} ({T('، ', ', ').join(what)})" if what else ltr
