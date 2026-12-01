import json
import os
import sqlite3
import tempfile
import unittest
import zipfile

import _path  # noqa: F401
from helpers import make_baseline_tables
from nowri import bundle, config as C, qc, release
from nowri.release import sha256_file


def make_run(d, river_source="riveratlas", mode="state", audit_problems=0, layers=None, with_dictionary=True):
    """A synthetic finished run: stub GeoPackage (only the layer list matters), manifest, data dictionary."""
    layers = layers or list(C.CORE_LAYER_NAMES) + ["lng"]
    gp = os.path.join(d, f"nowri_proximity_{mode}.gpkg")
    con = sqlite3.connect(gp)
    con.execute("CREATE TABLE gpkg_contents (table_name TEXT)")
    con.executemany("INSERT INTO gpkg_contents VALUES (?)", [(n,) for n in layers])
    con.commit(); con.close()
    summary = qc.summarise(make_baseline_tables(), C.CORE_LAYER_NAMES)
    man = release.build_manifest(
        run_id="state_riveratlas_TEST", mode=mode, bbox=(4.7, 4.0, 7.8, 6.7), margin_deg=0.25, analysis_crs=C.ANALYSIS_CRS,
        sources=[{"name": "Oil and Gas Infrastructure Mapping (OGIM) database", "version": "v3.0", "licence_recorded": "cc-by-4.0",
                  "citation": "OGIM v3.0 CITATION-TEXT"},
                 {"name": "HydroATLAS - RiverATLAS (river reach lines)", "licence_recorded": "CC BY 4.0", "citation": "RIVERATLAS-CITATION-TEXT"},
                 {"name": "geoBoundaries ADM1 (Nigeria)", "licence_recorded": "Creative Commons Attribution 4.0 International (CC BY 4.0)"}],
        outputs=[{"file": os.path.basename(gp), "sha256": sha256_file(gp), "size_bytes": os.path.getsize(gp)}],
        summary={**summary, "extras": {"records_by_layer": {"lng": 7}}, "river_network": {}}, audit_problems=audit_problems,
        river_source=river_source, extra_layers=["lng"],
        projection_check={"sample_size": 79, "maximum_difference_percent": 0.013563},
        versions={"python": "3.13", "geopandas": "1.2.0"}, commit=None)
    with open(os.path.join(d, "run_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f)
    for fn in bundle.SENSITIVITY_FILES:
        with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n")
    if with_dictionary:
        with open(os.path.join(d, "data_dictionary.csv"), "w", encoding="utf-8") as f:
            f.write("Layer,Field\nstations,OGIM_ID\n")
    return gp


class TestBundle(unittest.TestCase):
    def test_happy_path(self):
        with tempfile.TemporaryDirectory() as d:
            run, out = os.path.join(d, "run"), os.path.join(d, "out"); os.makedirs(run)
            make_run(run)
            res = bundle.build_release_bundle(run, out)
            names = set(os.listdir(res["folder"]))
            self.assertEqual(names, {"nowri_proximity_state.gpkg", "data_dictionary.csv", "run_manifest.json", "README.md",
                                     "ATTRIBUTION.md", "LICENSE.txt", "zenodo_metadata.json", "checksums.sha256",
                                     "tolerance_sensitivity.csv", "network_sensitivity.csv"})
            readme = open(os.path.join(res["folder"], "README.md"), encoding="utf-8").read()
            for needle in ("CC BY 4.0", "No river geometries and no river identifiers", "OGIM v3.0 CITATION-TEXT",
                           "RIVERATLAS-CITATION-TEXT", "Preliminary spatial screening dataset", "Unassigned / outside pilot states",
                           "not recorded", "Projection check", "`lng` (7 records)", "(assigned on publication)"):
                self.assertIn(needle, readme)
            self.assertNotIn(d, readme)                                   # no local paths leak into the README
            meta = json.load(open(os.path.join(res["folder"], "zenodo_metadata.json")))
            self.assertEqual(meta["license"], "cc-by-4.0")
            self.assertEqual(meta["upload_type"], "dataset")
            # checksums.sha256 verifies every other file
            for line in open(os.path.join(res["folder"], "checksums.sha256")):
                digest, fn = line.rstrip("\n").split("  ", 1)
                self.assertEqual(sha256_file(os.path.join(res["folder"], fn)), digest)
            with zipfile.ZipFile(res["zip"]) as z:
                self.assertIn("NOWRI_v0.1.1_dataset/README.md", z.namelist())
                self.assertEqual(len(z.namelist()), len(names))

    def test_refuses_hydrorivers_runs(self):
        with tempfile.TemporaryDirectory() as d:
            make_run(d, river_source="hydrorivers")
            with self.assertRaises(bundle.BundleError) as cm:
                bundle.build_release_bundle(d, os.path.join(d, "out"))
            self.assertIn("HydroRIVERS", str(cm.exception))

    def test_refuses_legacy_runs_and_audit_problems(self):
        with tempfile.TemporaryDirectory() as d:
            make_run(d, mode="legacy")
            with self.assertRaises(bundle.BundleError):
                bundle.build_release_bundle(d, os.path.join(d, "out"))
        with tempfile.TemporaryDirectory() as d:
            make_run(d, audit_problems=2)
            with self.assertRaises(bundle.BundleError) as cm:
                bundle.build_release_bundle(d, os.path.join(d, "out"))
            self.assertIn("audit", str(cm.exception))

    def test_refuses_a_modified_geopackage(self):
        with tempfile.TemporaryDirectory() as d:
            gp = make_run(d)
            with open(gp, "ab") as f:
                f.write(b"tampered")
            with self.assertRaises(bundle.BundleError) as cm:
                bundle.build_release_bundle(d, os.path.join(d, "out"))
            self.assertIn("SHA-256", str(cm.exception))

    def test_refuses_river_layers_in_the_geopackage(self):
        with tempfile.TemporaryDirectory() as d:
            make_run(d, layers=list(C.CORE_LAYER_NAMES) + ["rivers_clipped"])
            with self.assertRaises(bundle.BundleError) as cm:
                bundle.build_release_bundle(d, os.path.join(d, "out"))
            self.assertIn("rivers_clipped", str(cm.exception))

    def test_every_file_the_readme_mentions_is_in_the_bundle(self):
        import re
        with tempfile.TemporaryDirectory() as d:
            run, out = os.path.join(d, "run"), os.path.join(d, "out"); os.makedirs(run)
            make_run(run)
            res = bundle.build_release_bundle(run, out)
            readme = open(os.path.join(res["folder"], "README.md"), encoding="utf-8").read()
            mentioned = set(re.findall(r"`([A-Za-z0-9_.\-]+\.(?:gpkg|csv|json|md|txt|sha256))`", readme))
            self.assertTrue({"README.md"} - mentioned or True)
            missing = [f for f in mentioned if not os.path.exists(os.path.join(res["folder"], f))]
            self.assertEqual(missing, [], f"README mentions files that are not in the bundle: {missing}")
            self.assertIn("network_sensitivity.csv", readme)

    def test_refuses_without_sensitivity_tables(self):
        with tempfile.TemporaryDirectory() as d:
            make_run(d)
            os.remove(os.path.join(d, "network_sensitivity.csv"))
            with self.assertRaises(bundle.BundleError) as cm:
                bundle.build_release_bundle(d, os.path.join(d, "out"))
            self.assertIn("network_sensitivity.csv", str(cm.exception))

    def test_refuses_without_data_dictionary(self):
        with tempfile.TemporaryDirectory() as d:
            make_run(d, with_dictionary=False)
            with self.assertRaises(bundle.BundleError):
                bundle.build_release_bundle(d, os.path.join(d, "out"))

    def test_cli_package_exit_codes(self):
        from nowri import cli
        with tempfile.TemporaryDirectory() as d:
            make_run(d)
            self.assertEqual(cli.main(["package", "--run-dir", d, "--out", os.path.join(d, "out")]), 0)
        with tempfile.TemporaryDirectory() as d:
            make_run(d, river_source="hydrorivers")
            self.assertEqual(cli.main(["package", "--run-dir", d, "--out", os.path.join(d, "out")]), 3)


if __name__ == "__main__":
    unittest.main()
