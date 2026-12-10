"""River centerline handling: load/validate, endpoint snapping, route extraction,
10 km chainage sections, buffered corridor and non-overlapping section polygons.

All geometry work is done in a projected metric CRS (default EPSG:32638).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import LineString, MultiPoint, Point
from shapely.ops import linemerge, substring
from shapely.strtree import STRtree

from . import compat

HADITHA_LONLAT = (42.35533, 34.20671)
RAMADI_LONLAT = (43.256403, 33.440425)


class RouteError(ValueError):
    """Raised when river geometry is missing, invalid or ambiguous. Never guess a route."""


@dataclass(frozen=True)
class CorridorConfig:
    buffer_m: float = 2000.0      # each side of the centerline
    section_km: float = 10.0
    densify_m: float = 25.0       # sampling step used to attribute corridor area to sections
    crs: str = "EPSG:32638"
    id_prefix: str = "EUPH"
    snap_warn_m: float = 200.0    # warn when an endpoint is farther than this from the river
    coarse_gap_m: float = 2000.0  # vertex gap above which a section is flagged


# ---------------------------------------------------------------- loading

def read_lines(path: str | Path, layer: str | None = None, crs: str = "EPSG:32638") -> gpd.GeoDataFrame:
    """Read a line layer (GeoPackage, GeoJSON, Shapefile, gdb) and reproject to the metric CRS."""
    path = Path(path)
    if not path.exists():
        raise RouteError(f"River file not found: {path}")
    gdf = gpd.read_file(path, layer=layer)
    if gdf.empty:
        raise RouteError(f"No features in {path}")
    if gdf.crs is None:
        raise RouteError(f"{path} has no CRS. Assign one before use; the engine will not guess.")
    gdf = gdf.to_crs(crs)
    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()]
    if not gdf.geometry.geom_type.isin(["LineString", "MultiLineString"]).all():
        raise RouteError("River layer must contain only line geometries.")
    if not gdf.is_valid.all():
        raise RouteError("River layer contains invalid geometries.")
    return gdf.reset_index(drop=True)


def drop_duplicate_lines(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    key = gdf.geometry.apply(lambda g: shapely.normalize(g).wkb_hex)
    return gdf.loc[~key.duplicated()].reset_index(drop=True)


def load_route(path: str | Path, layer: str | None = None, crs: str = "EPSG:32638") -> LineString:
    """Load an already-extracted route (exactly one simple line)."""
    gdf = read_lines(path, layer, crs)
    if len(gdf) != 1:
        raise RouteError(f"Route file must hold exactly one line, found {len(gdf)}. "
                         "Use extract_route() on a river network instead.")
    return _as_linestring(gdf.geometry.iloc[0])


def _as_linestring(g) -> LineString:
    if g.geom_type == "MultiLineString":
        g = linemerge(g)
    if g.geom_type != "LineString":
        raise RouteError("Line is not continuous (gaps between parts); cannot treat it as one route.")
    return g


# ---------------------------------------------------------------- route extraction

def lonlat_to_metric(lonlat: tuple[float, float], crs: str = "EPSG:32638") -> Point:
    return gpd.GeoSeries([Point(lonlat)], crs="EPSG:4326").to_crs(crs).iloc[0]


def extract_route(lines: gpd.GeoDataFrame, start: Point, end: Point,
                  cfg: CorridorConfig = CorridorConfig()) -> tuple[LineString, dict]:
    """Snap start/end to the river and cut the line between them.

    Both endpoints must snap to the same continuous line. If they snap to different
    features the features are merged only when they form one continuous line;
    otherwise a RouteError names the problem (no straight-line shortcut is ever made).
    Returns (route oriented start -> end, info dict).
    """
    lines = drop_duplicate_lines(lines)
    info: dict = {"warnings": []}
    d_s, d_e = lines.distance(start), lines.distance(end)
    i_s, i_e = int(d_s.idxmin()), int(d_e.idxmin())
    info["start_snap_dist_m"], info["end_snap_dist_m"] = float(d_s[i_s]), float(d_e[i_e])
    for k in ("start", "end"):
        if info[f"{k}_snap_dist_m"] > cfg.snap_warn_m:
            info["warnings"].append(f"{k} point is {info[f'{k}_snap_dist_m']:.0f} m from the river "
                                    f"(limit {cfg.snap_warn_m:.0f} m); check the coordinates.")
    if i_s == i_e:
        line = _as_linestring(lines.geometry[i_s])
    else:
        merged = linemerge(list(lines.geometry))
        if merged.geom_type != "LineString":
            raise RouteError("Endpoints snap to different river features that do not form one "
                             "continuous line. Provide a cleaned centerline or select the main channel.")
        line = merged
        info["warnings"].append("Route built by merging several features.")
    a, b = line.project(start), line.project(end)
    if abs(a - b) < 1:
        raise RouteError("Start and end snap to the same location.")
    route = LineString(substring(line, a, b).coords)   # substring reverses automatically if a > b
    info["source_feature_row"] = i_s
    info["reversed_source"] = a > b
    info["route_length_km"] = route.length / 1000
    info["is_simple"] = route.is_simple
    return route, info


# ---------------------------------------------------------------- sections

def _fmt_id(prefix: str, start_km: float, end_km: float) -> str:
    return f"{prefix}_{int(round(start_km)):03d}_{int(math.ceil(end_km - 1e-9)):03d}"


def make_sections(route: LineString, cfg: CorridorConfig = CorridorConfig()) -> gpd.GeoDataFrame:
    """Cut the route into consecutive sections of cfg.section_km measured along the river.

    The last section is shorter unless the route length is an exact multiple.
    """
    if route.is_empty or route.length <= 0:
        raise RouteError("Route is empty.")
    step = cfg.section_km * 1000.0
    n = int(math.ceil(route.length / step - 1e-9))
    coords = np.array(route.coords)
    gaps = np.hypot(*np.diff(coords, axis=0).T)
    chain = np.concatenate([[0.0], np.cumsum(gaps)])
    rows = []
    for k in range(n):
        s, e = k * step, min((k + 1) * step, route.length)
        geom = LineString(substring(route, s, e).coords)
        big = [g for g, c0, c1 in zip(gaps, chain[:-1], chain[1:]) if g > cfg.coarse_gap_m and c0 < e and c1 > s]
        rows.append({
            "segment_id": _fmt_id(cfg.id_prefix, s / 1000, e / 1000),
            "start_chainage_km": round(s / 1000, 3),
            "end_chainage_km": round(e / 1000, 3),
            "actual_length_km": round(geom.length / 1000, 3),
            "geometry_quality": "coarse_vertices" if big else "ok",
            "max_vertex_gap_m": round(max([g for g, c0, c1 in zip(gaps, chain[:-1], chain[1:])
                                           if c0 < e and c1 > s] or [0.0]), 1),
            "geometry": geom,
        })
    return gpd.GeoDataFrame(rows, crs=cfg.crs)


def select_sections(sections: gpd.GeoDataFrame, ids: list[str] | None = None,
                    first: str | None = None, last: str | None = None) -> gpd.GeoDataFrame:
    """All sections (no args), explicit ids, or a continuous range first..last (inclusive)."""
    order = list(sections["segment_id"])
    if ids:
        missing = [i for i in ids if i not in order]
        if missing:
            raise RouteError(f"Unknown section id(s): {missing}")
        keep = set(ids)
    elif first or last:
        f, l = first or order[0], last or order[-1]
        for x in (f, l):
            if x not in order:
                raise RouteError(f"Unknown section id: {x}")
        i0, i1 = order.index(f), order.index(l)
        if i0 > i1:
            raise RouteError("Range start is after range end.")
        keep = set(order[i0:i1 + 1])
    else:
        return sections.copy()
    return sections[sections["segment_id"].isin(keep)].reset_index(drop=True)


# ---------------------------------------------------------------- corridor

def make_corridor(route: LineString, cfg: CorridorConfig = CorridorConfig()):
    """Buffer both sides of the route. Flat caps keep the ends square to the river."""
    if cfg.buffer_m <= 0:
        raise RouteError("Buffer must be positive.")
    return route.buffer(cfg.buffer_m, cap_style="flat", join_style="round", quad_segs=16)


def partition_corridor(sections: gpd.GeoDataFrame, corridor, cfg: CorridorConfig = CorridorConfig()
                       ) -> gpd.GeoDataFrame:
    """Split the corridor into one non-overlapping polygon per section.

    Chainage-based attribution: every point of the corridor goes to the section whose
    centerline is nearest (Voronoi cells of points sampled along each section).
    Boundaries between neighbours lie within about densify_m/2 of the exact cut chainage.
    The union of the polygons equals the corridor.
    """
    pts, owner = [], []
    for sid, geom in zip(sections["segment_id"], sections.geometry):
        n = max(int(math.ceil(geom.length / cfg.densify_m)), 1)
        for t in np.linspace(0, geom.length, n + 1)[:-1]:
            pts.append(geom.interpolate(t))
            owner.append(sid)
    last = sections.geometry.iloc[-1]
    pts.append(Point(last.coords[-1]))
    owner.append(sections["segment_id"].iloc[-1])
    # drop coincident points (a section's end equals the next one's start)
    seen, p2, o2 = set(), [], []
    for p, o in zip(pts, owner):
        k = (round(p.x, 3), round(p.y, 3))
        if k not in seen:
            seen.add(k); p2.append(p); o2.append(o)
    cells = shapely.voronoi_polygons(MultiPoint(p2), extend_to=corridor.buffer(cfg.buffer_m).envelope)
    cell_list = list(cells.geoms)
    tree = STRtree(cell_list)
    by_id: dict[str, list] = {}
    for p, o in zip(p2, o2):
        hits = tree.query(p, predicate="intersects")
        if len(hits) == 0:
            raise RouteError("Internal error: sample point without Voronoi cell.")
        by_id.setdefault(o, []).append(cell_list[int(hits[0])])
    rows = []
    for sid in sections["segment_id"]:
        poly = compat.shapely_union_all(by_id[sid]).intersection(corridor)
        rows.append({"segment_id": sid, "geometry": poly})
    out = gpd.GeoDataFrame(rows, crs=cfg.crs)
    out["corridor_area_km2"] = (out.area / 1e6).round(6)
    return out


def check_partition(polys: gpd.GeoDataFrame, corridor, rel_tol: float = 1e-6) -> dict:
    """Area-conservation and overlap checks. Returns a dict; 'ok' is True when all pass."""
    total = float(polys.area.sum())
    diff = total - corridor.area
    geoms = list(polys.geometry)
    tree = STRtree(geoms)
    max_overlap = 0.0
    for i, g in enumerate(geoms):
        for j in tree.query(g, predicate="intersects"):
            if j > i:
                max_overlap = max(max_overlap, g.intersection(geoms[j]).area)
    union_gap = corridor.difference(compat.shapely_union_all(geoms)).area
    res = {"sum_section_area_m2": total, "corridor_area_m2": corridor.area,
           "area_diff_m2": diff, "max_pairwise_overlap_m2": max_overlap,
           "uncovered_corridor_m2": union_gap}
    res["ok"] = (abs(diff) <= rel_tol * corridor.area and max_overlap <= 1.0 and union_gap <= 1.0)
    return res


# ---------------------------------------------------------------- export

def write_geopackage(path: str | Path, route: LineString, sections: gpd.GeoDataFrame,
                     polys: gpd.GeoDataFrame, corridor, cfg: CorridorConfig = CorridorConfig()) -> None:
    path = Path(path)
    if path.exists():
        path.unlink()
    gpd.GeoDataFrame({"route_id": [f"{cfg.id_prefix}_ROUTE"], "length_km": [route.length / 1000]},
                     geometry=[route], crs=cfg.crs).to_file(path, layer="river_route", driver="GPKG")
    sections.to_file(path, layer="sections_line", driver="GPKG")
    merged = polys.merge(sections.drop(columns="geometry"), on="segment_id")
    gpd.GeoDataFrame(merged, geometry="geometry", crs=cfg.crs).to_file(path, layer="sections_polygon", driver="GPKG")
    gpd.GeoDataFrame({"buffer_m": [cfg.buffer_m]}, geometry=[corridor], crs=cfg.crs).to_file(
        path, layer="corridor", driver="GPKG")


# ---------------------------------------------------------------- routing on a river network (many fragments)

def route_on_network(lines: gpd.GeoDataFrame, start: Point, end: Point, cfg: CorridorConfig = CorridorConfig(),
                     step_m: float = 20.0, join_m: float = 15.0) -> tuple[LineString, dict]:
    """Route along a network of river fragments (for example the whole Euphrates from OpenStreetMap).

    Every line is densified to `step_m`, vertices closer than `join_m` are joined, and the shortest path between the
    vertices nearest to `start` and `end` is followed. The route therefore always runs along mapped river lines (never a
    straight shortcut); if the two points are not connected by the network a RouteError says so. The path vertices come
    from the source lines, so the position error is at most about step_m / 2 plus the snap distance reported in `info`.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    from scipy.spatial import cKDTree

    lines = drop_duplicate_lines(lines)
    pts, seg_a, seg_b = [], [], []
    base = 0
    for g in lines.geometry:
        for part in (g.geoms if g.geom_type == "MultiLineString" else [g]):
            if part.length <= 0:
                continue
            d = part.segmentize(step_m)
            c = np.asarray(d.coords)[:, :2]
            n = len(c)
            pts.append(c)
            seg_a.extend(range(base, base + n - 1)); seg_b.extend(range(base + 1, base + n))
            base += n
    if not pts:
        raise RouteError("The river network is empty.")
    xy = np.vstack(pts)
    tree = cKDTree(xy)
    a, b = np.array(seg_a), np.array(seg_b)
    w = np.hypot(*(xy[a] - xy[b]).T)
    jp = tree.query_pairs(join_m, output_type="ndarray")
    if len(jp):
        a = np.concatenate([a, jp[:, 0]]); b = np.concatenate([b, jp[:, 1]])
        w = np.concatenate([w, np.hypot(*(xy[jp[:, 0]] - xy[jp[:, 1]]).T) + 1e-3])
    n = len(xy)
    G = coo_matrix((np.concatenate([w, w]), (np.concatenate([a, b]), np.concatenate([b, a]))), shape=(n, n)).tocsr()
    info: dict = {"warnings": []}
    ds, i_s = tree.query([start.x, start.y]); de, i_e = tree.query([end.x, end.y])
    info["start_snap_dist_m"], info["end_snap_dist_m"] = float(ds), float(de)
    for k in ("start", "end"):
        if info[f"{k}_snap_dist_m"] > cfg.snap_warn_m:
            info["warnings"].append(f"{k} point is {info[f'{k}_snap_dist_m']:.0f} m from the river "
                                    f"(limit {cfg.snap_warn_m:.0f} m); check the point.")
    if i_s == i_e:
        raise RouteError("Start and end snap to the same location.")
    dist, pred = dijkstra(G, directed=False, indices=i_s, return_predecessors=True)
    if not np.isfinite(dist[i_e]):
        raise RouteError("The two points are not connected along the mapped river (there is a gap or a branch between "
                         "them). Move a point onto the main river, or use a cleaned centerline.")
    path = [i_e]
    while path[-1] != i_s:
        path.append(int(pred[path[-1]]))
    path = path[::-1]
    c = xy[path]
    keep = np.r_[True, np.hypot(*np.diff(c, axis=0).T) > 0.01]       # drop duplicate vertices from joined nodes
    route = LineString(c[keep])
    info["route_length_km"] = route.length / 1000
    info["is_simple"] = route.is_simple
    info["start_snapped_xy"], info["end_snapped_xy"] = tuple(c[0]), tuple(c[-1])
    return route, info
