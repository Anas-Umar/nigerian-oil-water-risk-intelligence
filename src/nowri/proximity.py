"""Distance-band classification and tolerance sensitivity (pure pandas/numpy).

Design rules (these fix the root cause of the two-station error found in v0.1):

* The *intersection flag* comes from a geometric ``intersects`` test, never
  from a rounded distance.
* Bands are computed from the *unrounded* distance in metres.
* Rounded kilometres (3 d.p.) are kept only as a convenience field.

Bands are descriptive reporting categories, not risk thresholds.
"""
from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np
import pandas as pd

from .config import (
    BAND_0_1,
    BAND_1_5,
    BAND_EDGES_M,
    BAND_GT5,
    BAND_INTERSECT,
    BAND_LABELS,
    TOLERANCES_M,
)


def classify_bands(intersects: Iterable[bool], dist_m: Iterable[float]) -> np.ndarray:
    """Return an object array of band labels (``None`` where undefined).

    ``intersects`` takes precedence. Otherwise:
    0 < d <= 1000 m -> ">0-1 km"; 1000 < d <= 5000 m -> "1-5 km"; d > 5000 m -> ">5 km".
    """
    inter = np.asarray(list(intersects) if not hasattr(intersects, "__array__")
                       else intersects, dtype=bool)
    d = np.asarray(list(dist_m) if not hasattr(dist_m, "__array__") else dist_m,
                   dtype=float)
    if inter.shape != d.shape:
        raise ValueError("intersects and dist_m must have the same length")
    e1, e5 = BAND_EDGES_M
    out = np.select(
        [inter, d <= e1, d <= e5],
        [BAND_INTERSECT, BAND_0_1, BAND_1_5],
        default=BAND_GT5,
    ).astype(object)
    out[np.isnan(d) & ~inter] = None
    return out


def round_km(dist_m: Iterable[float], ndigits: int = 3) -> np.ndarray:
    """Metres -> kilometres rounded for display (never used to classify)."""
    return np.round(np.asarray(dist_m, dtype=float) / 1000.0, ndigits)


def tolerance_table(
    intersects: Sequence[bool],
    dist_m: Sequence[float],
    tolerances_m: Sequence[float] = TOLERANCES_M,
) -> pd.DataFrame:
    """How many records are 'intersecting or within t metres' for each t.

    Shows how sensitive the headline intersection count is to positional
    tolerance (HydroRIVERS is derived from 15 arc-second data).
    """
    inter = np.asarray(intersects, dtype=bool)
    d = np.asarray(dist_m, dtype=float)
    n = len(d)
    rows = []
    for t in tolerances_m:
        within = int(np.sum(inter | (d <= float(t))))
        rows.append({
            "tolerance_m": float(t),
            "records_intersecting_or_within": within,
            "percent_of_records": round(100.0 * within / n, 2) if n else float("nan"),
            "n_records": n,
        })
    return pd.DataFrame(rows)


def band_counts(bands: Iterable) -> dict:
    """Counts for the four labelled bands (zeros included), ignoring None."""
    s = pd.Series(list(bands), dtype="object").dropna()
    vc = s.value_counts()
    return {label: int(vc.get(label, 0)) for label in BAND_LABELS}


# ---------------------------------------------------------------------------
# Fast path: spatial-index nearest-river distance (Shapely STRtree).
# Produces the SAME columns and dtype as compute_proximity(). Guarded by the
# caller so the legacy regression path is unaffected.
# ---------------------------------------------------------------------------
def compute_proximity_fast(assets_m: "gpd.GeoDataFrame",
                           rivers_m: "gpd.GeoDataFrame") -> "pd.DataFrame":
    """STRtree-based replacement for compute_proximity().

    Identical output schema; uses shapely.STRtree (Shapely >= 2.0) for
    O(log m) nearest queries instead of O(n*m) sjoin_nearest. Falls back to
    compute_proximity() if Shapely is too old.
    """
    import numpy as np
    import pandas as pd
    import geopandas as gpd
    import shapely

    if not hasattr(shapely, "STRtree"):
        return compute_proximity(assets_m, rivers_m)

    a = assets_m[["geometry"]].copy()
    r = rivers_m[["HYRIV_ID", "geometry"]].copy()

    geoms = np.asarray(r.geometry.values, dtype=object)
    tree = shapely.STRtree(geoms)

    n = len(a)
    dist = np.full(n, np.nan, dtype=float)
    matches = np.zeros(n, dtype=np.int64)
    inter = np.zeros(n, dtype=bool)

    a_geoms = np.asarray(a.geometry.values, dtype=object)

    # 1) nearest distance + tie count per asset
    for i in range(n):
        g = a_geoms[i]
        if g is None or g.is_empty:
            continue
        # nearest() returns index into `geoms`
        idx = tree.nearest(g)
        if idx is None or idx < 0:
            continue
        dmin = g.distance(geoms[idx])
        # Count ties within 1e-9 m so behaviour matches sjoin_nearest grouping.
        # (STRtree.query returns candidates; filter by exact distance.)
        cand = tree.query(g, predicate=None)
        if len(cand):
            ds = np.array([g.distance(geoms[j]) for j in cand], dtype=float)
            matches[i] = int((np.abs(ds - dmin) <= 1e-9).sum())
        else:
            matches[i] = 1
        dist[i] = dmin

    # 2) intersection flag (any river that intersects the asset)
    hit = tree.query(a_geoms, predicate="intersects")
    if hit is not None and len(hit) > 0:
        inter[np.asarray(hit[0], dtype=np.int64)] = True

    dist[inter] = 0.0

    return pd.DataFrame({
        "dist_m": dist,
        "matches": matches,
        "intersects": inter,
    }, index=a.index)
