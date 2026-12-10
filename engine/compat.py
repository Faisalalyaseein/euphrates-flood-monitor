"""Small shims so the engine runs with older and newer geopandas / shapely (QGIS versions ship different ones)."""
from __future__ import annotations

import shapely


def union_all(geoms):
    """Union of a GeoSeries (geopandas 1.0+ has .union_all(); older versions have .unary_union)."""
    if hasattr(geoms, "union_all"):
        return geoms.union_all()
    return geoms.unary_union


def shapely_union_all(seq):
    """shapely.union_all (shapely 2) or unary_union (shapely 1.8)."""
    if hasattr(shapely, "union_all"):
        return shapely.union_all(seq)
    from shapely.ops import unary_union
    return unary_union(list(seq))
