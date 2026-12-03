"""Standalone interactive map for a finished NOWRI run.

Usage:
    python -m nowri.webmap outputs/state_riveratlas_<timestamp> reports/webmap.html
"""
from __future__ import annotations

import os
import sys


def _popup(row) -> str:
    parts = [
        f"<b>{row.get('Asset_category', 'asset')}</b>",
        f"subtype: {row.get('Asset_subtype', 'N/A')}",
        f"state: {row.get('SPATIAL_STATE', 'unassigned')}",
        f"distance to river: {row.get('Distance_to_river_m', float('nan')):.0f} m",
        f"band: {row.get('Distance_band', '')}",
        f"intersects river: {bool(row.get('Intersects_mapped_river', False))}",
    ]
    return "<br>".join(map(str, parts))


def make_webmap(run_dir: str, out_html: str) -> str:
    import geopandas as gpd
    import folium

    gpkg = None
    for f in os.listdir(run_dir):
        if f.startswith("nowri_proximity_") and f.endswith(".gpkg"):
            gpkg = os.path.join(run_dir, f)
            break
    if gpkg is None:
        raise FileNotFoundError(f"No nowri_proximity_*.gpkg in {run_dir}")

    layers = list(gpd.list_layers(gpkg)["name"])
    # CartoDB Positron: free, no key, works from local files
        # Uses Esri's free light gray map - no API key required
    import xyzservices.providers as xyz
    gray_map = xyz.Esri.WorldGrayCanvas
    m = folium.Map(location=[5.25, 5.75], zoom_start=8,
                   tiles=gray_map.build_url(), attr=gray_map.html_attribution)

    if "rivers" in layers:
        r = gpd.read_file(gpkg, layer="rivers").to_crs(4326)
        folium.GeoJson(r[["geometry"]],
                       style_function=lambda x: {"color": "#1f77b4", "weight": 1, "opacity": 0.6},
                       name="Rivers").add_to(m)

    for name in layers:
        if name == "rivers":
            continue
        g = gpd.read_file(gpkg, layer=name).to_crs(4326)
        if len(g) == 0:
            continue
        fg = folium.FeatureGroup(name=name, show=True)
        for _, row in g.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            color = "#d62728" if bool(row.get("Intersects_mapped_river", False)) else "#ff7f0e"
            if geom.geom_type == "Point":
                folium.CircleMarker(
                    location=[geom.y, geom.x], radius=3,
                    color=color, fill=True, fill_opacity=0.9,
                    popup=_popup(row),
                ).add_to(fg)
            else:
                folium.GeoJson(
                    {"type": "Feature",
                     "geometry": geom.__geo_interface__,
                     "properties": {k: str(v) for k, v in row.items()
                                    if k != "geometry"}},
                    style_function=lambda x, c=color: {"color": c, "weight": 1},
                    popup=folium.Popup(_popup(row)),
                ).add_to(fg)
        fg.add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)

    os.makedirs(os.path.dirname(out_html) or ".", exist_ok=True)
    m.save(out_html)
    return out_html


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) != 2:
        print("usage: python -m nowri.webmap RUN_DIR OUT_HTML", file=sys.stderr)
        return 1
    out = make_webmap(argv[0], argv[1])
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
