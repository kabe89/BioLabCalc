"""Sprint 1 unit tests for offline SQLite LabResourceRegistry, acronyms, and buffer scaling."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from biolabcalc.resource_registry import (
    COMMON_REAGENT_ACRONYMS,
    LabResourceEntry,
    LabResourceRegistry,
    ProteinEntry,
    ReagentComponent,
    SequenceEntry,
    ensure_database_schema,
    format_aliases,
    get_default_registry_db_path,
    parse_aliases,
)


class TestResourceRegistry(unittest.TestCase):
    def test_default_db_path_env_override_and_gitignore_location(self) -> None:
        orig = os.environ.get("BIOLABCALC_REGISTRY_DB")
        try:
            os.environ.pop("BIOLABCALC_REGISTRY_DB", None)
            default_path = get_default_registry_db_path()
            self.assertIn(".biolabcalc_data", default_path)
            self.assertTrue(default_path.endswith("lab_registry.sqlite3"))

            os.environ["BIOLABCALC_REGISTRY_DB"] = "custom_reg.sqlite3"
            self.assertEqual(get_default_registry_db_path(), "custom_reg.sqlite3")
        finally:
            if orig is None:
                os.environ.pop("BIOLABCALC_REGISTRY_DB", None)
            else:
                os.environ["BIOLABCALC_REGISTRY_DB"] = orig

    def test_parse_and_format_aliases_dedup_and_null_safe(self) -> None:
        parsed = parse_aliases("pUC19-GFP | pGFP_wt; pUC19-GFP, None, , VectorA")
        self.assertEqual(parsed, ("pUC19-GFP", "pGFP_wt", "VectorA"))
        self.assertEqual(format_aliases(parsed), "pUC19-GFP | pGFP_wt | VectorA")
        self.assertIsNone(format_aliases([]))
        self.assertEqual(parse_aliases(["None", "  ", "Alias1;Alias2"]), ("Alias1", "Alias2"))

    def test_frozen_dataclasses_and_tuple_coercion(self) -> None:
        comp = ReagentComponent(component_name="Tris", conc_value=890.0, conc_unit="mM")
        self.assertAlmostEqual(comp.mw_da, 121.14, places=2)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            comp.conc_value = 500.0  # type: ignore[misc]

        seq = SequenceEntry(
            name="Apt_R5",
            alt_names=["Clone5", "A5"],  # type: ignore[arg-type]
            biomolecule_type="Aptamer (RNA)",
            cycle_number="R5",
            sequence="GGGAGGCUUC",
            custom_fields={"target": "GluK2"},  # type: ignore[arg-type]
        )
        self.assertIsInstance(seq.alt_names, tuple)
        self.assertIsInstance(seq.custom_fields, tuple)
        self.assertEqual(seq.length_nt, 10)
        self.assertGreater(seq.mw_da, 2500.0)
        self.assertAlmostEqual(seq.gc_percent, 70.0, places=1)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            seq.name = "changed"  # type: ignore[misc]

    def test_protein_entry_auto_computes_mw_from_sequence(self) -> None:
        prot = ProteinEntry(
            name="GluK2_ATD",
            alt_names=("ATD-His",),
            protein_type="Receptor Domain",
            sequence="MVKVYAPASSANMSVGFDVLGAAVTPVDGALL",
            ph=7.4,
            ph_temp_c=4.0,
        )
        self.assertIsNotNone(prot.mw_da)
        self.assertIsNotNone(prot.mw_kda)
        self.assertAlmostEqual(prot.mw_kda, prot.mw_da / 1000.0, places=2)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            prot.ph = 8.0  # type: ignore[misc]

    def test_lab_resource_entry_auto_summary(self) -> None:
        res = LabResourceEntry(
            name="Custom Lysis Buffer",
            acronym="CLB",
            components=(
                ReagentComponent("Tris", conc_value=50.0, conc_unit="mM"),
                ReagentComponent("NaCl", conc_value=150.0, conc_unit="mM"),
            ),
        )
        self.assertIn("50 mM Tris", res.composition_summary)
        self.assertIn("150 mM NaCl", res.composition_summary)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            res.solvent = "DMSO"  # type: ignore[misc]

    def test_builtin_acronyms_include_aps_edta_tbe_and_loading_dyes(self) -> None:
        for key in ("APS", "EDTA", "SDS", "TEMED", "10X TBE", "50X TAE", "10X PBS", "6X DNA Loading Dye", "4X Laemmli SDS Loading Buffer"):
            self.assertIn(key, COMMON_REAGENT_ACRONYMS)
        self.assertAlmostEqual(COMMON_REAGENT_ACRONYMS["APS"]["mw_da"], 228.20, places=2)
        self.assertAlmostEqual(COMMON_REAGENT_ACRONYMS["EDTA"]["mw_da"], 292.24, places=2)

    def test_sqlite_schema_wal_mode_and_none_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "reg.sqlite3")
            conn = sqlite3.connect(db_path)
            try:
                cur = conn.cursor()
                cur.execute("CREATE TABLE aptamers (name TEXT PRIMARY KEY, alt_name TEXT, notes TEXT)")
                cur.execute("CREATE TABLE assets (id INTEGER PRIMARY KEY AUTOINCREMENT, aptamer_name TEXT NOT NULL, kind TEXT NOT NULL, path TEXT)")
                cur.execute(
                    "INSERT INTO aptamers (name, alt_name, notes) VALUES ('Apt1', 'None', 'NULL')"
                )
                cur.execute("INSERT INTO assets (aptamer_name, kind, path) VALUES ('Apt1', 'pdb', 'a.pdb')")
                cur.execute("INSERT INTO assets (aptamer_name, kind, path) VALUES ('Apt1', 'pdb', 'b.pdb')")
                ensure_database_schema(cur)
                conn.commit()
                row = cur.execute("SELECT alt_name, notes FROM aptamers WHERE name='Apt1'").fetchone()
                self.assertIsNone(row[0])
                self.assertIsNone(row[1])
                cnt = cur.execute("SELECT COUNT(*) FROM assets WHERE aptamer_name='Apt1'").fetchone()[0]
                self.assertEqual(cnt, 1)
            finally:
                conn.close()

            reg = LabResourceRegistry(db_path)
            c2 = reg._connect()
            try:
                mode = c2.execute("PRAGMA journal_mode;").fetchone()[0]
                self.assertEqual(str(mode).lower(), "delete")
            finally:
                c2.close()

    def test_idempotent_column_migration_on_older_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy.sqlite3")
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("CREATE TABLE sequences (name TEXT PRIMARY KEY, sequence TEXT)")
                conn.execute("INSERT INTO sequences (name, sequence) VALUES ('OldSeq', 'ATGCGT')")
                conn.commit()
            finally:
                conn.close()

            reg = LabResourceRegistry(db_path)
            hit = reg.lookup_by_name("OldSeq")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["sequence"], "ATGCGT")

    def test_seed_common_reagents_and_acronym_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            seeded = reg.seed_common_reagents()
            self.assertGreaterEqual(seeded, 30)
            self.assertEqual(reg.seed_common_reagents(overwrite=False), 0)

            aps = reg.lookup_by_name("APS")
            self.assertIsNotNone(aps)
            self.assertAlmostEqual(aps["mw_da"], 228.20, places=2)

            edta = reg.lookup_by_name("EDTA")
            self.assertIsNotNone(edta)
            self.assertAlmostEqual(edta["ph"], 8.0, places=1)

    def test_lookup_prefixed_shorthand_without_seeding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "empty.sqlite3"))
            hit_aps = reg.lookup_by_name("10% APS", fallback_acronyms=True)
            self.assertIsNotNone(hit_aps)
            self.assertAlmostEqual(hit_aps["mw_da"], 228.20, places=2)

            hit_edta = reg.lookup_by_name("0.5 M EDTA pH 8.0", fallback_acronyms=True)
            self.assertIsNotNone(hit_edta)
            self.assertAlmostEqual(hit_edta["mw_da"], 292.24, places=2)

    def test_scale_buffer_recipe_10x_tbe_2000_ml(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            reg.seed_common_reagents()
            recipe = reg.scale_buffer_recipe("10X TBE", target_volume_ml=2000.0)
            self.assertEqual(recipe["resource_name"], "10X TBE")
            self.assertAlmostEqual(recipe["target_volume_l"], 2.0, places=3)
            by_name = {c["component_name"]: c for c in recipe["components"]}
            # Tris: 0.89 M * 2 L * 121.14 = 215.6292 g
            self.assertAlmostEqual(by_name["Tris"]["mass_g"], 215.6292, places=2)
            # Boric Acid: 0.89 M * 2 L * 61.83 = 110.0574 g
            self.assertAlmostEqual(by_name["Boric Acid"]["mass_g"], 110.0574, places=2)
            # EDTA: 0.02 M * 2 L * 292.24 = 11.6896 g
            self.assertAlmostEqual(by_name["EDTA"]["mass_g"], 11.6896, places=2)

    def test_scale_buffer_recipe_custom_percent_wv_and_vv(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            recipe = reg.scale_buffer_recipe("6X DNA Loading Dye", target_volume_ml=100.0)
            by_name = {c["component_name"]: c for c in recipe["components"]}
            self.assertAlmostEqual(by_name["Glycerol"]["volume_ml"], 30.0, places=2)
            self.assertAlmostEqual(by_name["Bromophenol Blue"]["mass_g"], 0.25, places=3)

    def test_scale_buffer_recipe_invalid_volume_and_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            with self.assertRaises(ValueError):
                reg.scale_buffer_recipe("10X TBE", target_volume_ml=0.0)
            with self.assertRaises(ValueError):
                reg.scale_buffer_recipe("Unknown_Buffer_XYZ", target_volume_ml=500.0)

    def test_import_from_legacy_aptamers_db_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_path = os.path.join(tmpdir, "legacy_aptamers.db")
            conn = sqlite3.connect(legacy_path)
            try:
                conn.execute(
                    """
                    CREATE TABLE aptamers (
                        name TEXT PRIMARY KEY,
                        alt_name TEXT,
                        sequence TEXT,
                        length_nt INTEGER,
                        mw_da REAL,
                        gc_percent REAL,
                        dot_bracket TEXT,
                        author_name TEXT,
                        notes TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO aptamers (name, alt_name, sequence, author_name, notes)
                    VALUES ('FN58', 'GluK2_RNA_Apt', 'GGGAGGCUUCGAU', 'kabe89', 'SELEX R8')
                    """
                )
                conn.commit()
            finally:
                conn.close()

            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            imported = reg.import_from_legacy_db(legacy_path)
            self.assertEqual(imported, 1)
            hit = reg.lookup_by_name("GluK2_RNA_Apt")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["name"], "FN58")
            self.assertEqual(hit["sequence"], "GGGAGGCUUCGAU")

    def test_multi_alias_lookup_and_custom_fields_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            reg.upsert_sequence(
                SequenceEntry(
                    name="pUC19_EGFP",
                    alt_names=("pEGFP-19", "LabVec-42"),
                    biomolecule_type="Plasmid",
                    cycle_number="R3",
                    sequence="ATGGTGAGCAAGGGCGAG",
                    custom_fields={"resistance": "AmpR", "target": "Reporter"},  # type: ignore[arg-type]
                )
            )
            self.assertEqual(reg.lookup_by_name("labvec-42")["name"], "pUC19_EGFP")
            self.assertEqual(len(reg.search_catalog("AmpR")), 1)
            self.assertEqual(len(reg.search_catalog("R3")), 1)
            self.assertEqual(len(reg.search_catalog("AGCAAGGGCG")), 1)

    def test_upsert_protein_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            reg.upsert_protein(
                ProteinEntry(
                    name="T7_RNAP_WT",
                    alt_names=("T7 RNA Polymerase",),
                    protein_type="Enzyme",
                    mw_kda=98.8,
                    default_conc_value=50.0,
                    default_conc_unit="U/uL",
                    is_commercial=True,
                    vendor="NEB",
                    reference_number="M0251S",
                    custom_fields={"buffer_glycerol": "50%"},  # type: ignore[arg-type]
                )
            )
            hits = reg.search_catalog("M0251S")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["name"], "T7_RNAP_WT")

    def test_export_unified_catalog_rows_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            reg.seed_common_reagents()
            reg.upsert_sequence(SequenceEntry(name="PrimerF", sequence="ATGCGTACGTAG"))
            rows = reg.export_unified_catalog_rows(include_sequences=True)
            self.assertGreater(len(rows), 20)
            required_keys = {
                "Name",
                "Acronym",
                "Primary Alt Name",
                "All Aliases",
                "Category/Type",
                "Composition",
                "Optional Sequence",
                "MW (Da)",
            }
            self.assertTrue(required_keys.issubset(set(rows[0].keys())))

    def test_sequence_entry_validation_and_long_path_guard(self) -> None:
        with self.assertRaises(ValueError):
            SequenceEntry(name="   ")
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            with self.assertRaises(ValueError):
                reg.import_from_legacy_db("line1\nline2.db")
            with self.assertRaises(FileNotFoundError):
                reg.import_from_legacy_db(os.path.join(tmpdir, "does_not_exist.db"))


if __name__ == "__main__":
    unittest.main()
