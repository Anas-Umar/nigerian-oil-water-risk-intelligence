"""NOWRI geospatial pipeline (requires geopandas, shapely, pyproj, pyogrio).

Two modes
---------
``legacy``  Re-runs the v0.1 method with the original extraction box
            (4.5, 4.0, 7.0, 6.5). It must reproduce the documented v0.1 baseline;
            this proves the refactored code did not change the science.
``state``   Takes the extraction box from the state polygons plus a margin, which
            fixes the truncation of Rivers State at 7.0 E found in the v0.1 audit.

Method (identical in both modes)
--------------------------------
* Infrastructure from OGIM v3.0 inside the box, Nigerian records only.
* Lines and polygons are clipped to each pilot state (state-specific sections).
  Points are assigned with a 'within' spatial join; points outside the three
  polygons are kept and labelled as unassigned.
* Rivers: HydroRIVERS (Africa) inside the box, clipped to the state polygons.
* Distances: minimum planar distance in the custom AEQD projection to that
  network (unrounded metres). Intersection is a geometric test.
* Distance bands are computed from unrounded distances.
"""
from __future__ import annotations

import json
import logging
import os
import time
import datetime as dt
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import geopandas as gpd
import shapely
from shapely.geometry import box
from pyproj import Geod

from . import config as C
from . import proximity, qc, release, sources

log = logging.getLogger("nowri")
GEOD = Geod(ellps="WGS84")


# ---------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------
def _force_2d(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Drop Z coordinates (OGIM pipelines/fields are 3-D)."""
    if len(gdf) == 0:
        return gdf
    out = gdf.copy()
    try:
        out["geometry"] = out.geometry.force_2d()
    except AttributeError:
        out["geometry"] = gpd.GeoSeries(
            [shapely.force_2d(g) for g in out.geometry], index=out.index, crs=out.crs)
    return out


def _geodesic_length(geom) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    gt = geom.geom_type
    if gt in ("LineString", "MultiLineString", "LinearRing"):
        return float(GEOD.geometry_length(geom))
    if hasattr(geom, "geoms"):
        return float(sum(_geodesic_length(g) for g in geom.geoms))
    return 0.0


def _geodesic_area(geom) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    gt = geom.geom_type
    if gt in ("Polygon", "MultiPolygon"):
        return abs(float(GEOD.geometry_area_perimeter(geom)[0]))
    if hasattr(geom, "geoms"):
        return float(sum(_geodesic_area(g) for g in geom.geoms))
    return 0.0


def _fix_invalid(gdf: gpd.GeoDataFrame, label: str) -> gpd.GeoDataFrame:
    if len(gdf) == 0:
        return gdf
    bad = ~gdf.geometry.is_valid
    n = int(bad.sum())
    if n:
        log.warning("%s: repairing %d invalid geometries with make_valid", label, n)
        gdf = gdf.copy()
        gdf.loc[bad, "geometry"] = gdf.loc[bad, "geometry"].make_valid()
    return gdf


# ---------------------------------------------------------------------------
# Study area
# ---------------------------------------------------------------------------
def load_states(path: str) -> gpd.GeoDataFrame:
    states = gpd.read_file(path)
    states = states[states["shapeName"].isin(C.PILOT_STATES)].copy()
    found = sorted(states["shapeName"].tolist())
    if found != sorted(C.PILOT_STATES):
        raise ValueError(f"Expected states {sorted(C.PILOT_STATES)}, found {found}")
    states = states[["shapeName", "geometry"]].to_crs(4326)
    states = _fix_invalid(states, "states").reset_index(drop=True)
    return states


def extraction_bbox(mode: str, states: gpd.GeoDataFrame, margin: float) -> Tuple[float, float, float, float]:
    if mode == "legacy":
        return tuple(C.LEGACY_BBOX)
    if mode != "state":
        raise ValueError("mode must be 'legacy' or 'state'")
    minx, miny, maxx, maxy = (float(v) for v in states.total_bounds)
    return (round(minx - margin, 4), round(miny - margin, 4),
            round(maxx + margin, 4), round(maxy + margin, 4))


# ---------------------------------------------------------------------------
# Reading and preparing infrastructure layers
# ---------------------------------------------------------------------------
def read_ogim_layer(gpkg: str, spec: C.LayerSpec, bbox) -> Tuple[gpd.GeoDataFrame, int]:
    gdf = gpd.read_file(gpkg, layer=spec.ogim_layer, bbox=tuple(bbox), engine="pyogrio")
    n_bbox = int(len(gdf))
    if n_bbox == 0:
        return gdf, 0
    if "COUNTRY" in gdf.columns:
        gdf = gdf[gdf["COUNTRY"].astype(str).str.strip().str.upper() == "NIGERIA"]
    gdf = _force_2d(gdf.copy())
    if len(gdf):
        gdf["OGIM_ID"] = gdf["OGIM_ID"].astype(str)
    return gdf.reset_index(drop=True), n_bbox


def _clip_by_state(g: gpd.GeoDataFrame, states: gpd.GeoDataFrame, kind: str,
                   strict: bool) -> Tuple[gpd.GeoDataFrame, int]:
    parts = []
    for name in states["shapeName"]:
        mask = states[states["shapeName"] == name]
        c = gpd.clip(g, mask, keep_geom_type=strict)
        c = c[c.geometry.notna() & ~c.geometry.is_empty].copy()
        c["SPATIAL_STATE"] = name
        if kind == "line":
            c["CLIPPED_LENGTH_KM"] = [_geodesic_length(x) / 1000.0 for x in c.geometry]
        else:
            c["CLIPPED_AREA_KM2"] = [_geodesic_area(x) / 1e6 for x in c.geometry]
        parts.append(c)
    out = pd.concat(parts, ignore_index=True) if parts else g.iloc[0:0].copy()
    out = gpd.GeoDataFrame(out, geometry="geometry", crs=g.crs)
    dropped = 0
    if strict and len(out):
        col = "CLIPPED_LENGTH_KM" if kind == "line" else "CLIPPED_AREA_KM2"
        keep = out[col] > 0
        dropped = int((~keep).sum())
        out = out[keep].copy()
    out = out.reset_index(drop=True)
    out["Section_ID"] = out.index.astype(str)
    return out, dropped


def prepare_lines(gdf, states, bbox, strict):
    g = gdf.copy()
    g["geometry"] = g.geometry.intersection(box(*bbox))
    g = g[(~g.geometry.is_empty)
          & g.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()
    return _clip_by_state(g, states, "line", strict)


def prepare_polygons(gdf, states, strict):
    return _clip_by_state(_fix_invalid(gdf, "polygons"), states, "polygon", strict)


def assign_points(gdf: gpd.GeoDataFrame, states: gpd.GeoDataFrame) -> Tuple[gpd.GeoDataFrame, int]:
    j = gpd.sjoin(gdf, states[["shapeName", "geometry"]], how="left", predicate="within")
    dup = j.index.duplicated(keep="first")
    n_dup = int(dup.sum())
    j = j[~dup].drop(columns=["index_right"], errors="ignore")
    j = j.rename(columns={"shapeName": "SPATIAL_STATE"})
    return j, n_dup


# ---------------------------------------------------------------------------
# Rivers
# ---------------------------------------------------------------------------
def load_rivers(shp, bbox, states: gpd.GeoDataFrame):
    """``shp`` is one shapefile path (HydroRIVERS) or a list of tile paths (RiverATLAS)."""
    if isinstance(shp, (list, tuple)) and len(shp) > 1:
        frames = [gpd.read_file(p, bbox=tuple(bbox)) for p in shp]
        rivers = gpd.GeoDataFrame(pd.concat([f[["HYRIV_ID", "geometry"]] for f in frames], ignore_index=True),
                                  geometry="geometry", crs=frames[0].crs)
        rivers = rivers.drop_duplicates(subset="HYRIV_ID").reset_index(drop=True)
    else:
        path = shp[0] if isinstance(shp, (list, tuple)) else shp
        rivers = gpd.read_file(path, bbox=tuple(bbox))
        rivers = rivers[["HYRIV_ID", "geometry"]].copy()
    clipped = gpd.overlay(rivers, states[["shapeName", "geometry"]],
                          how="intersection", keep_geom_type=True)
    clipped = clipped[~clipped.geometry.is_empty].copy()
    info = {"records_in_box": int(len(rivers)),
            "sections_clipped": int(len(clipped)),
            "unique_ids_clipped": int(clipped["HYRIV_ID"].nunique())}
    return rivers, clipped[["HYRIV_ID", "shapeName", "geometry"]], info


# ---------------------------------------------------------------------------
# Proximity
# ---------------------------------------------------------------------------
def compute_proximity(assets_m: gpd.GeoDataFrame, rivers_m: gpd.GeoDataFrame) -> pd.DataFrame:
    """Nearest-river distance (m), tied-match count and geometric intersection flag.

    ``assets_m`` and ``rivers_m`` must share a projected CRS in metres. The result
    is index-aligned with ``assets_m`` (which must have a unique index).
    """
    a = assets_m[["geometry"]].copy()
    r = rivers_m[["HYRIV_ID", "geometry"]].copy()
    nearest
