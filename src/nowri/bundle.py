"""Build a Zenodo-ready release bundle from a finished pipeline run (pure Python, no GeoPandas).

The bundle is only built when it is safe to publish:

* the run used the CC BY 4.0 river source (RiverATLAS), never plain HydroRIVERS;
* the consistency audit found no problems;
* the GeoPackage is exactly the file the manifest describes (SHA-256 match);
* the GeoPackage contains only the expected infrastructure layers (no river layers).

It writes a README that states the licence, the required credits and the limitations, checksums, a
helper file for the Zenodo form, and a zip of everything.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import zipfile
from typing import Dict, List, Optional

from . import config as C
from .release import DERIVED_FIELD_DESCRIPTIONS, LIMITATIONS, sha256_file

REPO_URL = "https://github.com/Anas-Umar/nigerian-oil-water-risk-intelligence"
CREATOR = "Aliyu, Anas Umar"
EXPECTED_LAYERS = set(C.CORE_LAYER_NAMES) | set(C.EXTRA_LAYER_NAMES)
SENSITIVITY_FILES = ("tolerance_sensitivity.csv", "network_sensitivity.csv")
KEY_FIELDS = ["SPATIAL_STATE", "Location_assignment", "Asset_category", "Unit_type", "Distance_to_river_m",
              "Distance_to_river_km", "Intersects_mapped_river", "Distance_band",
              "Distance_band_to_pilot_network", "Nearest_river_matches", "State_attribute_conflict",
              "Section_ID", "CLIPPED_LENGTH_KM", "CLIPPED_AREA_KM2"]


class BundleError(RuntimeError):
    """The run is not safe or complete enough to publish."""


def gpkg_layers(path: str) -> List[str]:
    con = sqlite3.connect(path)
    try:
        return sorted(r[0] for r in con.execute("SELECT table_name FROM gpkg_contents"))
    finally:
        con.close()


def check_run(run_dir: str) -> dict:
    """Return the manifest if the run may be published, otherwise raise BundleError."""
    man_path = os.path.join(run_dir, "run_manifest.json")
    if not os.path.exists(man_path):
        raise BundleError(f"No run_manifest.json in {run_dir}")
    with open(man_path, encoding="utf-8") as f:
        man = json.load(f)
    if man["parameters"].get("river_source") != "riveratlas":
        raise BundleError("This run used HydroRIVERS, whose licence prohibits redistributing derived data without "
                          "the licensor's confirmation. Re-run with --river-source riveratlas (the default).")
    if man["mode"] != "state":
        raise BundleError("Only the corrected 'state' run covers the whole pilot states; the legacy run is a regression test.")
    problems = man["quality_control"].get("consistency_audit_problems")
    if problems != 0:
        raise BundleError(f"The consistency audit reported {problems} problem(s); fix them before publishing.")
    gp = [o for o in man["outputs"] if o["file"].endswith(".gpkg")]
    if not gp:
        raise BundleError("The manifest lists no GeoPackage.")
    gpkg_path = os.path.join(run_dir, gp[0]["file"])
    if not os.path.exists(gpkg_path):
        raise BundleError(f"GeoPackage not found: {gpkg_path}")
    if sha256_file(gpkg_path) != gp[0]["sha256"]:
        raise BundleError("The GeoPackage does not match the SHA-256 recorded in the manifest (modified or wrong file).")
    layers = gpkg_layers(gpkg_path)
    unexpected = sorted(set(layers) - EXPECTED_LAYERS)
    if unexpected:
        raise BundleError(f"Unexpected layers in the GeoPackage (river data must never be included): {unexpected}")
    man["_gpkg_file"], man["_gpkg_layers"] = gp[0]["file"], layers
    return man


def _source(man: dict, key: str) -> dict:
    for s in man["sources"]:
        if key.lower() in s.get("name", "").lower():
            return s
    return {}


def render_dataset_readme(man: dict, version: str) -> str:
    r = man["results"]
    p = man["parameters"]
    ogim, river, bound = _source(man, "OGIM"), _source(man, "RiverATLAS"), _source(man, "geoBoundaries")
    pc = man.get("projection_check") or {}
    sw = man.get("software_environment", {})
    lines = [
        f"# NOWRI v{version}: oil and gas infrastructure proximity to mapped rivers, Bayelsa, Rivers and Delta States (Niger Delta, Nigeria)",
        "",
        "**Preliminary spatial screening dataset. It is not a risk assessment, not an exposure estimate and not a measurement of "
        "contamination.** Proximity to a mapped river does not establish exposure; exposure does not establish contamination; a geometric "
        "intersection is not evidence of a physical crossing, a leak or unsafe water.",
        "",
        "NOWRI (Nigerian Oil-Water Risk Intelligence) is an independent, pilot-stage research initiative. It is not a registered company, "
        "regulator, accredited laboratory or validated monitoring system.",
        "",
        "## What this dataset contains",
        "",
        f"Oil and gas infrastructure records from OGIM {ogim.get('version', '')} in and around Bayelsa, Rivers and Delta States, each with its "
        "distance to the nearest mapped river reach, a geometric intersection flag and a descriptive distance band.",
        "",
        "| File | Description |",
        "|---|---|",
        f"| `{man['_gpkg_file']}` | GeoPackage, EPSG:4326, one layer per infrastructure category |",
        "| `data_dictionary.csv` | Every field of every layer, with completeness counts and descriptions |",
        "| `run_manifest.json` | Full provenance: parameters, source versions and licences, software versions, quality control |",
        "| `tolerance_sensitivity.csv` | How the number of intersecting records changes with positional tolerance |",
        "| `network_sensitivity.csv` | Effect of measuring to the unclipped instead of the clipped river network |",
        "| `ATTRIBUTION.md` | Required credits for the source datasets |",
        "| `LICENSE.txt` | Licence of this dataset (CC BY 4.0) |",
        "| `checksums.sha256` | SHA-256 of every file |",
        "",
        "## Layers",
        "",
        "| Layer | Records | Assigned to a pilot state | Directly intersecting a mapped river |",
        "|---|---:|---:|---:|",
    ]
    for name in C.CORE_LAYER_NAMES:
        if name in r["records_by_layer"]:
            lines.append(f"| `{name}` | {r['records_by_layer'][name]:,} | {r['assigned_by_layer'][name]:,} | {r['intersections_by_layer'][name]:,} |")
    lines.append(f"| **Total (nine categories)** | **{r['total_records']:,}** | **{r['assigned_total']:,}** | **{r['intersections_total']:,}** |")
    extras = man.get("extra_layers_included") or []
    if extras:
        ex = (r.get("extras") or {}).get("records_by_layer", {})
        lines += ["", "Additional layers (not part of the nine-category totals above): " +
                  ", ".join(f"`{n}` ({ex.get(n, '?')} records)" for n in extras) + "."]
    bands = r["bands_assigned"]
    lines += [
        "",
        "Distance bands of the state-assigned records: " + "; ".join(f"{k}: {v:,}" for k, v in bands.items()) + ".",
        "Records by state: " + "; ".join(f"{k}: {v:,}" for k, v in r["records_by_state"].items()) + ".",
        "",
        "## How it was made",
        "",
        f"- **Extent:** state polygons (geoBoundaries ADM1) plus {p.get('state_bounds_margin_deg')} degrees; extraction box (lon/lat) "
        f"{p['extraction_bbox_lon_lat']}.",
        "- **Infrastructure:** OGIM records for Nigeria inside the box. Pipelines and oil and gas fields are clipped to each state "
        "(state-specific sections, so one asset can appear in several records). Points outside the three state polygons are kept and "
        "labelled `Unassigned / outside pilot states`.",
        "- **Rivers:** RiverATLAS (the same reaches as HydroRIVERS), clipped to the state polygons. **No river geometries and no river "
        "identifiers are included in this dataset.**",
        f"- **Distances:** minimum planar distance (metres, unrounded) in a custom azimuthal equidistant projection "
        f"(`{p['analysis_crs_proj4']}`) to the clipped river network. Intersection is a geometric test.",
        "- **Bands** (descriptive, not risk thresholds): Intersecting (0 km); >0-1 km; 1-5 km; >5 km.",
        f"- **Projection check:** a sample of {pc.get('sample_size', 'n/a')} records shows a maximum difference of "
        f"{pc.get('maximum_difference_percent', float('nan')):.4f}% between projected and WGS 84 ellipsoidal distances."
        if pc and "error" not in pc else "- **Projection check:** not available for this run.",
        f"- **Code and method:** {REPO_URL} (open source, MIT licence; `docs/METHOD.md`).",
        "",
        "## Key fields",
        "",
        "| Field | Meaning |",
        "|---|---|",
    ]
    for f in KEY_FIELDS:
        lines.append(f"| `{f}` | {DERIVED_FIELD_DESCRIPTIONS.get(f, '')} |")
    lines += ["", "All other fields are OGIM source attributes. The literal string `N/A` means not available in the source; "
                  "`OGIM_STATUS`, `FAC_STATUS` are `N/A` for every record. See `data_dictionary.csv`.", "",
              "## Licence and attribution", "",
              "This dataset is licensed under **Creative Commons Attribution 4.0 International (CC BY 4.0)**: "
              "https://creativecommons.org/licenses/by/4.0/ . You may share and adapt it, including commercially, if you give appropriate "
              "credit, link the licence and indicate if you made changes.", "",
              "It is derived from three CC BY 4.0 sources; please credit all of them (details in `ATTRIBUTION.md`):", "",
              f"- OGIM: {ogim.get('citation', '')}",
              f"- RiverATLAS / HydroATLAS: {river.get('citation', '')}",
              "- geoBoundaries: Runfola, D. et al. (2020), PLOS ONE 15(4): e0231866, https://doi.org/10.1371/journal.pone.0231866", "",
              "**Changes made by NOWRI:** filtered to Nigerian records inside the extraction box; lines and polygons clipped to the pilot "
              "states; geometry reduced to 2-D; distances, intersection flags, bands and state assignment computed and added.", "",
              "## Limitations", ""]
    lines += [f"- {t}" for t in LIMITATIONS]
    lines += ["",
              "## Provenance", "",
              f"- Pipeline version {man['pipeline_version']}; run `{man['run_id']}`; created {man['created_utc']}; git commit "
              f"`{man.get('git_commit') or 'not recorded'}`.",
              f"- Software: Python {sw.get('python')}, GeoPandas {sw.get('geopandas')}, Shapely {sw.get('shapely')}, PyProj {sw.get('pyproj')}, "
              f"GDAL {sw.get('gdal')}.",
              f"- Source licences recorded in the manifest: OGIM = {ogim.get('licence_recorded')}; geoBoundaries = {bound.get('licence_recorded')}.",
              "", "## How to cite", "",
              f"{CREATOR} (2026). NOWRI v{version}: oil and gas infrastructure proximity to mapped rivers, Bayelsa, Rivers and Delta States "
              "[Data set]. Zenodo. DOI: *(assigned on publication)*", ""]
    return "\n".join(lines)


def render_attribution(man: dict) -> str:
    ogim, river = _source(man, "OGIM"), _source(man, "RiverATLAS")
    return "\n".join([
        "# Attribution", "",
        "This dataset is derived from the following CC BY 4.0 datasets. Please keep these credits when you share or adapt it.", "",
        "## OGIM (Oil and Gas Infrastructure Mapping)", ogim.get("citation", ""), "Licence: https://creativecommons.org/licenses/by/4.0/", "",
        "## HydroATLAS / RiverATLAS", river.get("citation", ""),
        "Licence: https://creativecommons.org/licenses/by/4.0/ (HydroATLAS Technical Documentation v1.0.1, section 4.1)",
        "The river reaches were used only to compute distances and intersection flags; no river data are redistributed.", "",
        "## geoBoundaries ADM1 (Nigeria)",
        "Runfola, D., Anderson, A., Baier, H., Crittenden, M., Dowker, E., Fuhrig, S., Goodman, S., Grimsley, G., Layko, R., Melville, G., "
        "Mulder, M., Oberman, R., Panganiban, J., Peck, A., Seitz, L., Shea, S., Slevin, H., Youngerman, R., & Hobbs, L. (2020). "
        "geoBoundaries: A global database of political administrative boundaries. PLOS ONE, 15(4), e0231866. "
        "https://doi.org/10.1371/journal.pone.0231866", "Licence: https://creativecommons.org/licenses/by/4.0/", "",
        "No endorsement by the original data providers is implied.", ""])


LICENSE_TEXT = """NOWRI dataset licence

This dataset is licensed under the Creative Commons Attribution 4.0 International licence (CC BY 4.0).
Full legal text: https://creativecommons.org/licenses/by/4.0/legalcode
Summary: https://creativecommons.org/licenses/by/4.0/

You are free to share and adapt this dataset for any purpose, including commercially, provided that you give appropriate credit
(see ATTRIBUTION.md, which also lists the credits required for the source datasets), provide a link to the licence, and indicate if
changes were made. The dataset is provided as is, without warranty of any kind; it is a preliminary screening product.
"""


def zenodo_metadata(man: dict, version: str) -> dict:
    return {
        "_note": "Helper for the Zenodo web form: copy these values into the matching fields.",
        "upload_type": "dataset",
        "title": f"NOWRI v{version}: oil and gas infrastructure proximity to mapped rivers, Bayelsa, Rivers and Delta States (Niger Delta, Nigeria)",
        "version": version,
        "creators": [{"name": CREATOR}],
        "description": (
            "Preliminary spatial screening dataset: oil and gas infrastructure records (OGIM v3.0) in and around Bayelsa, Rivers and Delta "
            "States, with distance to the nearest mapped river reach (RiverATLAS), a geometric intersection flag and a descriptive distance "
            "band. Not a risk assessment: proximity does not establish exposure, contamination or impact. No river geometries are included. "
            "Derived from OGIM, RiverATLAS/HydroATLAS and geoBoundaries (all CC BY 4.0); see ATTRIBUTION.md. Code and method: " + REPO_URL),
        "access_right": "open",
        "license": "cc-by-4.0",
        "keywords": ["Niger Delta", "Nigeria", "oil and gas infrastructure", "river network", "spatial screening", "GIS", "OGIM", "HydroATLAS"],
        "related_identifiers": [
            {"identifier": REPO_URL, "relation": "isSupplementedBy", "resource_type": "software"},
            {"identifier": C.OGIM_DOI, "relation": "isDerivedFrom", "resource_type": "dataset"},
            {"identifier": "10.5194/essd-15-3761-2023", "relation": "references", "resource_type": "publication-article"},
            {"identifier": "10.1038/s41597-019-0300-6", "relation": "references", "resource_type": "publication-article"},
            {"identifier": "10.1371/journal.pone.0231866", "relation": "references", "resource_type": "publication-article"},
        ],
    }


def build_release_bundle(run_dir: str, out_dir: str, version: Optional[str] = None) -> Dict[str, str]:
    """Build the bundle folder and zip. Raises BundleError if the run is not publishable."""
    man = check_run(run_dir)
    version = version or man["pipeline_version"]
    name = f"NOWRI_v{version}_dataset"
    folder = os.path.join(out_dir, name)
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)

    shutil.copy(os.path.join(run_dir, man["_gpkg_file"]), os.path.join(folder, man["_gpkg_file"]))
    dd = os.path.join(run_dir, "data_dictionary.csv")
    if not os.path.exists(dd):
        raise BundleError("data_dictionary.csv is missing from the run folder.")
    shutil.copy(dd, os.path.join(folder, "data_dictionary.csv"))
    for fn in SENSITIVITY_FILES:
        src = os.path.join(run_dir, fn)
        if not os.path.exists(src):
            raise BundleError(f"{fn} is missing from the run folder (the README refers to it).")
        shutil.copy(src, os.path.join(folder, fn))
    clean = {k: v for k, v in man.items() if not k.startswith("_")}
    with open(os.path.join(folder, "run_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, ensure_ascii=False)
    for fname, text in (("README.md", render_dataset_readme(man, version)),
                        ("ATTRIBUTION.md", render_attribution(man)), ("LICENSE.txt", LICENSE_TEXT)):
        with open(os.path.join(folder, fname), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(folder, "zenodo_metadata.json"), "w", encoding="utf-8") as f:
        json.dump(zenodo_metadata(man, version), f, indent=2, ensure_ascii=False)
    files = sorted(f for f in os.listdir(folder) if f != "checksums.sha256")
    with open(os.path.join(folder, "checksums.sha256"), "w", encoding="utf-8") as f:
        for fn in files:
            f.write(f"{sha256_file(os.path.join(folder, fn))}  {fn}\n")
    zip_path = os.path.join(out_dir, f"{name}.zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(folder)):
            z.write(os.path.join(folder, fn), f"{name}/{fn}")
    return {"folder": folder, "zip": zip_path}
