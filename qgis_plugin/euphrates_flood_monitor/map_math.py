"""The arithmetic behind the printed maps. No QGIS here, so it can be tested on its own."""
import math

SCALES = (1000, 2000, 2500, 5000, 7500, 10000, 12500, 15000, 20000, 25000, 30000, 40000, 50000, 60000, 75000, 100000,
          125000, 150000, 200000, 250000, 300000, 400000, 500000, 600000, 750000, 1000000, 1500000, 2000000)
ROW_KM = 70.0             # one strip row holds about this much river
MAX_ROWS = 3


def nice_scale(scale):
    return next((s for s in SCALES if s >= scale * 0.999), scale)


def nice_step(length):
    """A round step (1, 2 or 5 times a power of ten) giving about five parts of `length`."""
    raw = max(length / 5.0, 1.0)
    base = 10 ** math.floor(math.log10(raw))
    return next(m * base for m in (1, 2, 5, 10) if m * base >= raw)


def strip_rows(length_km):
    """How many strip rows a stretch needs, as equal (start_km, end_km) pieces counted from the start of the stretch."""
    n = max(1, min(MAX_ROWS, math.ceil(length_km / ROW_KM - 1e-6)))
    return [(length_km * i / n, length_km * (i + 1) / n) for i in range(n)]


def strip_frame(coords, width_mm, height_mm, margin=1.08):
    """How to show a piece of river as a strip: its start on the right and its end on the left (Arabic reading order).

    Returns (rotation, centre, scale): the map rotation in degrees clockwise (QGIS convention), the map point to put in
    the middle of the frame, and the smallest scale denominator at which the whole piece fits.
    """
    (x0, y0), (x1, y1) = coords[0][:2], coords[-1][:2]
    rotation = (math.degrees(math.atan2(y1 - y0, x1 - x0)) - 180.0) % 360.0
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    screen = [((x - x0) * c + (y - y0) * s, -(x - x0) * s + (y - y0) * c) for x, y, *_ in coords]
    xs, ys = [p[0] for p in screen], [p[1] for p in screen]
    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    centre = (x0 + mx * c - my * s, y0 + mx * s + my * c)
    scale = margin * max((max(xs) - min(xs)) / (width_mm / 1000.0), (max(ys) - min(ys)) / (height_mm / 1000.0))
    return rotation, centre, scale


def spots(polygons, join_m=300.0):
    """Patches closer than `join_m` are one place to visit. Largest total area first.

    This ranks by size only. It says nothing about what is under the water.
    """
    from shapely.ops import unary_union
    polygons = [p for p in polygons if p is not None and not p.is_empty]
    if not polygons:
        return []
    merged = unary_union([p.buffer(join_m / 2.0) for p in polygons])
    groups = getattr(merged, "geoms", [merged])
    out = []
    for g in groups:
        members = [p for p in polygons if g.intersects(p.representative_point())]
        if not members:
            continue
        main = max(members, key=lambda p: p.area)
        anchor = main.representative_point()
        out.append({"area_m2": sum(p.area for p in members), "patches": len(members), "x": anchor.x, "y": anchor.y,
                    "bounds": unary_union(members).bounds})
    return sorted(out, key=lambda s: -s["area_m2"])


def marker_tiers(points, near):
    """How high each numbered marker has to be lifted so that close ones do not cover each other: 0, 1, 2...
    points: [(x, y)] in the order of their numbers; near: the distance in metres below which two markers collide."""
    placed, out = [], []
    for x, y in points:
        taken = {t for px, py, t in placed if abs(px - x) < near and abs(py - y) < near}
        tier = next(t for t in range(len(points) + 1) if t not in taken)
        placed.append((x, y, tier))
        out.append(tier)
    return out


def missed_ranges(rows):
    """(start_km, end_km) of the sections that have no usable picture, neighbours joined."""
    out = []
    for r in rows:
        if str(r.get("segment_id")) == "CORRIDOR" or str(r.get("status", "ok")) == "ok":
            continue
        a, b = float(r["start_chainage_km"]), float(r["end_chainage_km"])
        if out and abs(out[-1][1] - a) < 0.05:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [tuple(x) for x in out]
