"""Which places of new inundation deserve attention first.

Rules, not a hidden score: every level carries the sentences that produced it, and the thresholds sit in a file the
Directorate can edit (data/priority_rules.json). The level (how much it matters) and the confidence (how sure we are)
are kept apart, so an important place seen only weakly is still listed high and marked "to be confirmed". This says
where to look first. It is not a damage assessment.

Reads a finished run; writes priority.json (in report/, or review/ once approved), tables/priority_sites.csv and
vectors/priority_sites.gpkg. It can be run again with the Directorate's own layers without repeating the analysis.
"""
from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
import geopandas as gpd
import shapely
from scipy import ndimage
from shapely.geometry import Point
from shapely.ops import linemerge, unary_union

from . import admin
from .lang import T, english

gdal.UseExceptions()
ROOT = Path(__file__).resolve().parents[1]
UTM = "EPSG:32638"
DUNAM = 2500.0
BUILTUP, FARM = 50, (10, 40)                 # ESA WorldCover: built-up; tree cover (palm orchards) and cropland
LOOK_M = 500.0                               # how far around a place buildings are searched for
LEVELS = ("high", "medium", "low")
LEVEL_AR = {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"}
SYMBOL = {"high": "■", "medium": "◆", "low": "●"}
COLOR = {"high": "#b91c1c", "medium": "#d97706", "low": "#64748b"}
ASK = "تحتاج تأكيد"
DEFAULT_RULES = {
    "join_m": 300,                            # patches closer than this are one place to visit
    "asset_within_m": 100,                    # a pump, levee, road or bridge this close counts
    "high": {"area_dunam": 50, "farm_dunam": 20, "builtup_within_m": 100, "builtup_min_area_dunam": 1},
    "medium": {"area_dunam": 10, "farm_dunam": 5, "builtup_within_m": 300, "persist_min_area_dunam": 5},
    "far_from_river_m": 300,
    "small_area_dunam": 1,
}


# ---------------------------------------------------------------- the rules

def level_name(level: str) -> str:
    return T(LEVEL_AR[level], level.title())


def load_rules(path=None) -> dict:
    rules = json.loads(json.dumps(DEFAULT_RULES))
    path = Path(path) if path else ROOT / "data" / "priority_rules.json"
    try:
        mine = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rules
    for k, v in mine.items():
        if isinstance(rules.get(k), dict) and isinstance(v, dict):
            rules[k].update(v)
        elif k in rules:
            rules[k] = v
    return rules


def _dates(n: int) -> str:
    return T("تاريخين" if n == 2 else f"{n} تواريخ", f"{n} dates")


def judge(site: dict, rules: dict, radar: bool = False) -> dict:
    """Level with its reasons, and confidence with its reasons, from the measured facts of one place."""
    area, farm, near = site["area_dunam"], site.get("farm_dunam"), site.get("builtup_m")
    wet = site.get("dates_wet")
    triggers = {"high": [], "medium": []}
    for a in site.get("assets") or []:
        triggers["high"].append(T(f"يصل الغمر إلى {a['name']}", f"water reaches {a['name']}") if a["m"] < 1
                                else T(f"قرب {a['name']} ({a['m']:.0f} م)", f"near {a['name']} ({a['m']:.0f} m)"))
    for level in ("high", "medium"):
        r = rules[level]
        if area >= r["area_dunam"]:
            triggers[level].append(T(f"مساحة كبيرة ({area:.0f} دونم)", f"large area ({area:.0f} dunam)"))
        if farm is not None and farm >= r["farm_dunam"]:
            triggers[level].append(T(f"زراعة أو أشجار مغمورة {farm:.0f} دونم", f"crops or trees under water, {farm:.0f} dunam"))
        if near is not None and near <= r["builtup_within_m"] and area >= r.get("builtup_min_area_dunam", 0):
            triggers[level].append(T("أبنية ملاصقة", "buildings right next to it") if near < 15 else T(f"أبنية على بعد {near:.0f} م", f"buildings {near:.0f} m away"))
    if wet is not None and wet >= 2 and area >= rules["medium"]["persist_min_area_dunam"]:
        triggers["medium"].append(T(f"بقي الماء في {_dates(wet)}", f"water stayed on {_dates(wet)}"))
    level = "high" if triggers["high"] else "medium" if triggers["medium"] else "low"
    check = _optical(site) if radar else None
    if check is not None and check[0] != "unseen":
        kind, when = check
        text, why = {"confirmed": (T("يؤكده البصري", "Confirmed by optical"), T(f"ماء في صورة {when}", f"water in the image of {when}")),
                     "partly": (T("يؤكده البصري جزئياً", "Partly confirmed by optical"), T(f"جزء منه ماء في صورة {when}", f"part of it is water in the image of {when}")),
                     "not_shown": (T("لم يظهر في البصري", "Not seen in optical"),
                                   T(f"لا ماء في صورة {when} (انحسر أو خطأ رادار)", f"no water in the image of {when} (receded, or a radar error)"))}[kind]
        return {"level": level, "level_ar": level_name(level), "reasons": triggers.get(level) or [T("لا ينطبق معيار أعلى", "no higher criterion applies")],
                "confidence": text, "confidence_reasons": [why]}
    doubts = []
    if radar:
        doubts.append(T("رادار فقط", "radar only"))
    if check is not None:
        doubts.append(T("لا صورة بصرية صافية بعد", "no clear optical image yet"))
    if wet is None:
        doubts.append(T("عدد التواريخ غير محفوظ", "number of dates not saved"))
    elif wet == 0:
        doubts.append(T("مضافة يدوياً", "added by hand"))
    elif wet == 1:
        doubts.append(T("ظهر في تاريخ واحد", "seen on one date only"))
    if (site.get("river_m") or 0) > rules["far_from_river_m"]:
        doubts.append(T(f"يبعد {site['river_m']:.0f} م عن النهر", f"{site['river_m']:.0f} m from the river"))
    if area < rules["small_area_dunam"]:
        doubts.append(T("مساحة صغيرة", "small area"))
    return {"level": level, "level_ar": level_name(level), "reasons": triggers.get(level) or [T("لا ينطبق معيار أعلى", "no higher criterion applies")],
            "confidence": T(ASK, "To confirm") if doubts else T("أوضح", "Clearer"), "confidence_reasons": doubts}


def _optical(site: dict):
    """(verdict, dates) when the result was compared with optical pictures, else None."""
    if "optical_seen_pct" not in site:
        return None
    from . import confirm
    return confirm.verdict(site["optical_seen_pct"], site["optical_water_pct"]), site.get("optical_dates", "")


def cluster(polygons, join_m: float) -> list:
    """Groups of patches closer than join_m. Each group is one place."""
    polygons = [p for p in polygons if p is not None and not p.is_empty]
    if not polygons:
        return []
    merged = unary_union([p.buffer(join_m / 2.0) for p in polygons])
    tree = shapely.STRtree([p.representative_point() for p in polygons])
    out = []
    for g in getattr(merged, "geoms", [merged]):
        members = [polygons[i] for i in tree.query(g, predicate="contains")]
        if members:
            out.append(members)
    return out


# ---------------------------------------------------------------- reading a run

def _json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _vector(path: Path, layer: str) -> list:
    if not Path(path).exists() or layer not in [l for l in _layers(path)]:
        return []
    g = gpd.read_file(path, layer=layer)
    return list(shapely.get_parts(np.asarray(g.geometry.values))) if len(g) else []


def _layers(path: Path) -> list:
    ds = ogr.Open(str(path))
    return [] if ds is None else [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]


def _route_line(run_dir: Path, cfg: dict):
    """The line the kilometres of the report are measured along."""
    path, layer = Path(cfg.get("route_path") or ""), cfg.get("route_layer")
    if not path.is_file():                                      # a result copied from another computer
        path, layer = ROOT / "data" / "euphrates_iraq_route.gpkg", "river_route"
    g = gpd.read_file(path, layer=layer or None).to_crs(UTM)
    line = unary_union(list(g.geometry))
    return linemerge(line) if line.geom_type == "MultiLineString" else line


class _Raster:
    """Reads windows of one result raster; None when the run does not have it."""

    def __init__(self, path: Path):
        self.ds = gdal.Open(str(path)) if Path(path).exists() else None
        if self.ds is not None:
            self.gt = self.ds.GetGeoTransform()

    def window(self, bounds, pad: float = 0.0):
        if self.ds is None:
            return None
        gt, res = self.gt, self.gt[1]
        c0 = max(int((bounds[0] - pad - gt[0]) // res), 0)
        r0 = max(int((gt[3] - bounds[3] - pad) // res), 0)
        c1 = min(int((bounds[2] + pad - gt[0]) // res) + 1, self.ds.RasterXSize)
        r1 = min(int((gt[3] - bounds[1] + pad) // res) + 1, self.ds.RasterYSize)
        if c1 <= c0 or r1 <= r0:
            return None
        a = self.ds.GetRasterBand(1).ReadAsArray(c0, r0, c1 - c0, r1 - r0)
        return a, (gt[0] + c0 * res, res, 0.0, gt[3] - r0 * res, 0.0, -res)


def _burn(geom, gt, shape) -> np.ndarray:
    """Pixels whose centre lies inside the geometry."""
    res = gt[1]
    xs = gt[0] + (np.arange(shape[1]) + 0.5) * res
    ys = gt[3] - (np.arange(shape[0]) + 0.5) * res
    xx, yy = np.meshgrid(xs, ys)
    shapely.prepare(geom)
    return shapely.contains_xy(geom, xx, yy)


def _fetch_landcover(run_dir: Path, cfg: dict, unions: list):
    """For results made before the land cover was saved with them: read just the windows around the places."""
    from . import ancillary as A, s2
    out = []
    try:
        s2cfg = s2.S2Config()
        region = unary_union([g.envelope.buffer(LOOK_M) for g in unions])
        hrefs = A._search_hrefs(s2.open_catalog(s2cfg.http_timeout_s), A.WC_COLLECTION, "map", region, UTM)
        folder = Path(cfg.get("cache_dir") or run_dir / "priority") / "anc"
        for g in unions:
            x0, y0, x1, y1 = g.bounds
            x0, y1 = (x0 - LOOK_M) // 10 * 10, -((-(y1 + LOOK_M)) // 10) * 10
            nx, ny = int((x1 + LOOK_M - x0) // 10) + 1, int((y1 - (y0 - LOOK_M)) // 10) + 1
            grid = s2.Grid(UTM, x0, y1, 10.0, nx, ny)
            a = A._warp_to_grid(hrefs, grid, folder / f"{grid.key()}_worldcover.tif", "near", gdal.GDT_Byte, s2cfg)
            out.append((a, (x0, 10.0, 0.0, y1, 0.0, -10.0)))
    except Exception:                                            # no network or no data: the level is judged without it
        return None
    return out


# ---------------------------------------------------------------- the Directorate's own layers

def _store_assets(run_dir: Path, assets: list) -> None:
    """Copy the chosen layers into the run folder, so the levels can be worked out again later (for example after review)."""
    folder = run_dir / "priority"
    if folder.exists():
        shutil.rmtree(folder)
    if not assets:
        return
    folder.mkdir(parents=True)
    kept = []
    for i, a in enumerate(assets):
        g = gpd.read_file(a["path"], layer=a.get("layer") or None)
        g = g[g.geometry.notna() & ~g.geometry.is_empty]
        if not len(g) or g.crs is None:
            continue
        layer = f"asset_{i + 1}"
        g[["geometry"]].to_crs(UTM).to_file(folder / "assets.gpkg", layer=layer, driver="GPKG")
        kept.append({"layer": layer, "name": a.get("name") or Path(a["path"]).stem})
    (folder / "assets.json").write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")


def _load_assets(run_dir: Path) -> list:
    folder = run_dir / "priority"
    out = []
    for a in _json(folder / "assets.json") or []:
        g = gpd.read_file(folder / "assets.gpkg", layer=a["layer"])
        out.append((a["name"], np.asarray(g.geometry.values)))
    return out


# ---------------------------------------------------------------- the work

def compute(run_dir, assets=None, rules=None) -> dict:
    """Measure every place of new inundation, give it a level and a confidence, and save the list.

    assets: None keeps the layers used last time; a list (maybe empty) replaces them.
    """
    run_dir = Path(run_dir)
    cfg = _json(run_dir / "config.json")
    rules = rules or load_rules()
    review = _json(run_dir / "review" / "review.json")
    approved = bool(review) and (run_dir / "review" / "approved.gpkg").exists()
    if approved:
        polygons = _vector(run_dir / "review" / "approved.gpkg", "approved_inundation")
    elif review:
        polygons = []                                            # approved with nothing left
    else:
        polygons = _vector(run_dir / "vectors" / "flood_change.gpkg", "new_inundation_filled")
    if assets is not None:
        _store_assets(run_dir, assets)
    mine = _load_assets(run_dir)
    groups = cluster(polygons, rules["join_m"])
    unions = [unary_union(g) for g in groups]
    radar = cfg.get("sensor") == "s1"

    rasters = run_dir / "rasters"
    land = _Raster(rasters / "landcover.tif")
    wet = _Raster(rasters / "event_wet_count.tif")
    seen = _Raster(rasters / "event_valid_obs_count.tif")
    from . import confirm
    checked = confirm.load(run_dir) if radar else None
    optical = _Raster(rasters / confirm.RASTER) if checked else None
    windows = None
    if land.ds is not None:
        windows = [land.window(g.bounds, LOOK_M) for g in unions]
    elif unions:
        windows = _fetch_landcover(run_dir, cfg, unions)

    dist = None
    base_path = rasters / "baseline_water.tif"
    if unions and base_path.exists():
        from . import review as RV
        base, gt, _ = RV._raster(base_path)
        dist = (RV.river_distance(base == 1, RV._line_mask(RV._route(run_dir, cfg), gt, base.shape), gt[1]), gt)

    route = _route_line(run_dir, cfg)
    sites = []
    for i, (members, union) in enumerate(zip(groups, unions)):
        main = max(members, key=lambda p: p.area)
        anchor = main.representative_point()
        area = sum(p.area for p in members)
        site = {"area_m2": round(area), "area_dunam": round(area / DUNAM, 2), "patches": len(members),
                "x": round(anchor.x, 1), "y": round(anchor.y, 1), "bounds": [round(v, 1) for v in union.bounds],
                "km": round(route.project(Point(anchor)) / 1000.0, 1),
                "builtup_m": None, "farm_dunam": None, "dates_wet": None, "dates_seen": None, "river_m": None, "assets": []}
        w = windows[i] if windows else None
        if w is not None:
            a, gt = w
            inside = _burn(union, gt, a.shape)
            if inside.any():
                site["farm_dunam"] = round(float(np.isin(a, FARM)[inside].sum()) * gt[1] ** 2 / DUNAM, 2)
                built = a == BUILTUP
                if built.any():
                    d = float(ndimage.distance_transform_edt(~built)[inside].min()) * gt[1]
                    site["builtup_m"] = round(d) if d <= LOOK_M else None
        for raster, key in ((wet, "dates_wet"), (seen, "dates_seen")):
            w = raster.window(union.bounds)
            if w is not None:
                inside = _burn(union, w[1], w[0].shape)
                if inside.any():
                    site[key] = int(np.floor(np.median(w[0][inside]) + 0.5))
        if optical is not None:
            w = optical.window(union.bounds)
            if w is not None:
                inside = _burn(union, w[1], w[0].shape)
                if inside.any():
                    values = w[0][inside]
                    n_seen = int((values > 0).sum())
                    site["optical_seen_pct"] = round(100.0 * n_seen / values.size, 1)
                    site["optical_water_pct"] = round(100.0 * int((values == 2).sum()) / n_seen, 1) if n_seen else 0.0
                    site["optical_dates"] = "، ".join(checked["dates"])
        if dist is not None:
            d, gt = dist
            c, r = int((anchor.x - gt[0]) // gt[1]), int((gt[3] - anchor.y) // gt[1])
            if 0 <= r < d.shape[0] and 0 <= c < d.shape[1] and np.isfinite(d[r, c]):
                site["river_m"] = round(float(d[r, c]))
        for name, geoms in mine:
            if len(geoms):
                near = float(shapely.distance(union, geoms).min())
                if near <= rules["asset_within_m"]:
                    site["assets"].append({"name": name, "m": round(near)})
        site.update(judge(site, rules, radar))
        sites.append(site)

    admin.fill(sites)
    sites.sort(key=lambda s: (LEVELS.index(s["level"]), -s["area_m2"]))
    if sites:
        geo = gpd.GeoSeries([Point(s["x"], s["y"]) for s in sites], crs=UTM).to_crs("EPSG:4326")
        for rank, (s, p) in enumerate(zip(sites, geo), 1):
            s["rank"], s["lat"], s["lon"] = rank, round(p.y, 5), round(p.x, 5)

    a, b = _stretch(run_dir)
    line = []
    if a is not None:
        from shapely.ops import substring
        part = substring(route, a * 1000, b * 1000).simplify(100)
        line = [[round(x), round(y)] for x, y, *_ in part.coords]
    notes = _notes(radar, checked, bool(windows) or not unions, bool(mine))
    data = {"optical_check": checked, "approved": bool(review), "reviewer": review.get("reviewer"), "rules": rules,
            "assets": [n for n, _ in mine], "landcover": "ESA WorldCover" if windows else None,
            "counts": {lv: sum(s["level"] == lv for s in sites) for lv in LEVELS},
            "stretch_km": [a, b], "line": line, "sites": sites, "notes": notes}
    _save(run_dir, data, "review" if review else "report")
    return data


def _notes(radar: bool, checked, land: bool, own: bool) -> list:
    notes = [T("الدرجة ترتيب للكشف الميداني وليست تقديراً للأضرار. العتبات اقتراح قابل للتغيير (priority_rules.json).",
               "The level orders the field visits; it is not a damage estimate. The thresholds are a proposal and can be changed (priority_rules.json)."),
             T("الأداة لا ترصد الماء داخل المناطق المبنية، لذلك يُقاس قرب الأبنية لا الغمر داخلها.",
               "The tool does not detect water inside built-up areas, so it measures closeness to buildings, not flooding inside them.")]
    if not land:
        notes.append(T("غطاء الأرض غير متوفر لهذه النتيجة، فلم تُحتسب الأبنية ولا الزراعة.",
                       "Land cover is not available for this result, so buildings and farming were not counted."))
    if not own:
        notes.append(T("لم تُضف طبقات المديرية (مضخات، سداد، طرق، جسور)، فلم تُحتسب المنشآت.",
                       "No Directorate layers (pumps, levees, roads, bridges) were added, so structures were not counted."))
    if radar:
        from . import confirm
        notes.insert(0, confirm.sentence(checked))
    return notes


def translated(data: dict, radar: bool) -> dict:
    """A saved list with its words in the current language. The measures, the order and the levels stay as they were."""
    data = json.loads(json.dumps(data))
    for site in data.get("sites") or []:
        if english() and site.get("optical_dates"):
            site["optical_dates"] = site["optical_dates"].replace("، ", ", ")
        level = site.get("level")
        site.update(judge(site, data["rules"], radar))
        if level:
            site["level"], site["level_ar"] = level, level_name(level)
    data["notes"] = _notes(radar, data.get("optical_check"), data.get("landcover") is not None or not data.get("sites"), bool(data.get("assets")))
    return data


def _stretch(run_dir: Path):
    try:
        with open(run_dir / "tables" / "section_statistics.csv", encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r.get("segment_id") != "CORRIDOR"]
        return min(float(r["start_chainage_km"]) for r in rows), max(float(r["end_chainage_km"]) for r in rows)
    except (OSError, ValueError, KeyError):
        return None, None


HEAD = ["الترتيب", "الدرجة", "السبب", "الثقة", "ملاحظات الثقة", "المساحة (دونم)", "المساحة (م²)", "الكيلومتر", "خط العرض",
        "خط الطول", "البعد عن الأبنية (م)", "زراعة أو أشجار (دونم)", "تواريخ بقي فيها الماء", "منشآت قريبة", "القضاء", "الناحية"]


def _save(run_dir: Path, data: dict, sub: str) -> None:
    (run_dir / sub).mkdir(parents=True, exist_ok=True)
    (run_dir / sub / "priority.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    blank = lambda v: "" if v is None else v
    (run_dir / "tables").mkdir(exist_ok=True)
    try:
        with open(run_dir / "tables" / "priority_sites.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEAD)
            for s in data["sites"]:
                w.writerow([s["rank"], s["level_ar"], "؛ ".join(s["reasons"]), s["confidence"], "؛ ".join(s["confidence_reasons"]),
                            s["area_dunam"], s["area_m2"], s["km"], s["lat"], s["lon"], blank(s["builtup_m"]),
                            blank(s["farm_dunam"]), blank(s["dates_wet"]), "؛ ".join(a["name"] for a in s["assets"]),
                            s.get("district_ar", ""), s.get("sub_ar", "")])
    except OSError:
        pass                                                    # open in Excel: the json still holds the list
    gpkg = run_dir / "vectors" / "priority_sites.gpkg"
    gpkg.parent.mkdir(exist_ok=True)
    keys = ("rank", "level", "level_ar", "area_dunam", "km", "confidence")
    admin.fill(data["sites"])
    frame = gpd.GeoDataFrame({k: [s[k] for s in data["sites"]] for k in keys} |
                             {k: [s.get(k, "") for s in data["sites"]] for k in ("district_ar", "sub_ar")} |
                             {"reasons": ["؛ ".join(s["reasons"]) for s in data["sites"]]},
                             geometry=[Point(s["x"], s["y"]) for s in data["sites"]], crs=UTM)
    try:
        gpkg.unlink(missing_ok=True)
        if len(frame):
            frame.to_file(gpkg, layer="priority_sites", driver="GPKG")
    except OSError:
        pass                                                    # open in QGIS: keep the old file


def latest(run_dir) -> dict:
    """The current list of a run: the approved one once the result was reviewed, else the automatic one."""
    run_dir = Path(run_dir)
    if _json(run_dir / "review" / "review.json"):
        found = _json(run_dir / "review" / "priority.json")
        if found:
            return found
    return _json(run_dir / "report" / "priority.json")


# ---------------------------------------------------------------- for the report

TOP = 15


def short_reasons(site: dict, n: int = 2) -> str:
    return T("، ", ", ").join(site["reasons"][:n])


def for_report(data: dict) -> dict:
    """The part of the list that goes into the report's summary."""
    c = data["counts"]
    admin.fill(data["sites"])
    where = lambda s: (s.get("district_en" if english() else "district_ar") or "")
    rows = [[str(s["rank"]), f"{SYMBOL[s['level']]} {level_name(s['level'])}", f"{s['km']:.1f}" + (f"\n{where(s)}" if where(s) else ""), f"{s['area_dunam']:.1f}", short_reasons(s),
             s["confidence"], f"\u202a{s['lat']:.5f}, {s['lon']:.5f}\u202c"] for s in data["sites"][:TOP]]
    total = len(data["sites"])
    return {"title": T("المواقع التي تستحق الانتباه", "Places that deserve attention"), "counts": c,
            "line": (T(f"{total} موقعاً: {c['high']} عالية، {c['medium']} متوسطة، {c['low']} منخفضة.",
                       f"{total} places: {c['high']} high, {c['medium']} medium, {c['low']} low.")
                     + (T(f" يظهر هنا أول {TOP}، والقائمة الكاملة في tables/priority_sites.csv.",
                          f" The first {TOP} are shown; the full list is in tables/priority_sites.csv.") if total > TOP else ""))
            if total else T("لا توجد مساحات غمر جديدة.", "No new inundation."),
            "head": ["#", T("الدرجة", "Level"), T("كم من البداية / القضاء", "km from start / district"), T("دونم", "Dunam"), T("السبب", "Reason"), T("الثقة", "Confidence"), T("الإحداثيات", "Coordinates")],
            "rows": rows,
            "rules": rules_text(data["rules"]), "notes": data["notes"]}


def rules_text(r: dict) -> list:
    h, m = r["high"], r["medium"]
    return [T(f"عالية إذا تحقق واحد: منشأة من طبقات المديرية ضمن {r['asset_within_m']} م؛ مساحة {h['area_dunam']} دونم فأكثر؛ "
              f"زراعة أو أشجار مغمورة {h['farm_dunam']} دونم فأكثر؛ أبنية ضمن {h['builtup_within_m']} م ومساحة "
              f"{h['builtup_min_area_dunam']} دونم فأكثر.",
              f"High if any one holds: a structure from the Directorate's layers within {r['asset_within_m']} m; area {h['area_dunam']} dunam or more; "
              f"{h['farm_dunam']} dunam or more of crops or trees under water; buildings within {h['builtup_within_m']} m with an area of "
              f"{h['builtup_min_area_dunam']} dunam or more."),
            T(f"متوسطة إذا تحقق واحد: مساحة {m['area_dunam']} دونم فأكثر؛ زراعة أو أشجار {m['farm_dunam']} دونم فأكثر؛ أبنية ضمن "
              f"{m['builtup_within_m']} م؛ بقاء الماء تاريخين فأكثر ومساحة {m['persist_min_area_dunam']} دونم فأكثر.",
              f"Medium if any one holds: area {m['area_dunam']} dunam or more; crops or trees {m['farm_dunam']} dunam or more; buildings within "
              f"{m['builtup_within_m']} m; water on two dates or more with an area of {m['persist_min_area_dunam']} dunam or more."),
            T("منخفضة: ما عدا ذلك.", "Low: everything else.")]


def run(req: dict) -> dict:
    """The engine command behind "work the levels out again": updates the list, the report and the dashboard."""
    run_dir = Path(req["priority"])
    data = compute(run_dir, assets=req.get("assets"))
    folder = run_dir / ("review" if data["approved"] else "report")
    summary = folder / "summary.json"
    s = _json(summary)
    if s:
        from . import report_ar
        s["priority"] = for_report(data)
        if data.get("optical_check"):                        # also on the first page of the report
            from . import confirm
            line = confirm.sentence(data["optical_check"])
            s["read"] = [x for x in s.get("read", []) if not x.startswith(("قورنت نتيجة الرادار", "نتيجة رادار:"))] + [line]
        summary.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        if not data["approved"]:
            report_ar.write_html(folder / "تقرير_الغمر.html", s)
    try:
        from . import dashboard
        dashboard.build(run_dir)
    except (OSError, ValueError, KeyError):
        pass
    return {"type": "result", "status": "priority_done", "run_dir": str(run_dir), "summary": str(summary), "counts": data["counts"],
            "approved": data["approved"], "messages": []}
