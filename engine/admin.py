"""District (قضاء) and sub-district (ناحية) of a place, and their outlines for the maps.

Data: UN OCHA "Iraq - Subnational Administrative Boundaries" (COD-AB, valid 2019-06-03, CC BY-IGO), the part near the river,
in data/admin_boundaries.gpkg. They are an open reference, not the official limits: the Directorate's own layers may differ.
"""
from __future__ import annotations

import sys
from functools import lru_cache

from .paths import ROOT

FILE = ROOT / "data" / "admin_boundaries.gpkg"
UTM = "EPSG:32638"
NEAR_M = 1000.0          # a place on a boundary line in the river may fall just outside every polygon


def credit() -> str:
    from .lang import T
    return T("حدود الأقضية والنواحي: OCHA COD-AB 2019، تقريبية", "District boundaries: OCHA COD-AB 2019, approximate")


@lru_cache(maxsize=None)
def layer(name: str):
    """governorates, districts or subdistricts in UTM, or None when the file is not there."""
    if not FILE.exists():
        return None
    import geopandas as gpd
    return gpd.read_file(FILE, layer=name).to_crs(UTM)


def names(points: list) -> list:
    """For every (x, y) in UTM: {"district_ar", "district_en", "sub_ar", "sub_en"}; empty strings where unknown."""
    from shapely.geometry import Point
    out = [{"district_ar": "", "district_en": "", "sub_ar": "", "sub_en": ""} for _ in points]
    for name, key in (("districts", "district"), ("subdistricts", "sub")):
        g = layer(name)
        if g is None:
            continue
        for i, xy in enumerate(points):
            p = Point(xy)
            d = g.geometry.distance(p)
            j = d.idxmin()
            if d[j] <= NEAR_M:
                out[i][key + "_ar"], out[i][key + "_en"] = str(g.name_ar[j]), str(g.name_en[j])
    return out


def outlines(name: str, bounds, simplify: float = 60.0):
    """The polygons of a level that touch `bounds` (xmin, ymin, xmax, ymax in UTM), or None."""
    g = layer(name)
    if g is None:
        return None
    from shapely.geometry import box
    found = g[g.intersects(box(*bounds))].copy()
    found["geometry"] = found.geometry.simplify(simplify)
    return found


def fill(sites: list) -> list:
    """Add the district names to places that do not carry them yet (lists saved by older versions)."""
    todo = [s for s in sites if "district_ar" not in s and "x" in s]
    if todo:
        try:
            for s, n in zip(todo, names([(s["x"], s["y"]) for s in todo])):
                s.update(n)
        except Exception as e:                       # the list stands without the names
            print(f"district names not added ({e})", file=sys.stderr)
    return sites


def place(site: dict, english_: bool = False) -> str:
    """«قضاء حديثة، ناحية الحقلانية» for a place that carries the names."""
    d, s = site.get("district_en" if english_ else "district_ar"), site.get("sub_en" if english_ else "sub_ar")
    if not d:
        return ""
    if english_:
        return f"{d}" + (f", {s}" if s and s != d else "")
    return f"{d}" + (f"، {s}" if s and s != d else "")
