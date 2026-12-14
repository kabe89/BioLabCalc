"""Tests for Sprint 7: FASTA/GenBank adapters, Benchling/Quartzy/TSV profiles, v_catalog_unified, and Bench Cards."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import List

import biolabcalc  # noqa: F401
from biolabcalc.cli import main as cli_main
from biolabcalc.inventory_interop import (
    export_inventory_profile,
    export_to_fasta,
    format_bench_card,
    import_from_fasta,
    import_from_genbank,
    import_inventory_profile,
)
from biolabcalc.lab_users import LabUser, mark_user_left_lab, upsert_user
from biolabcalc.resource_registry import LabResourceEntry, LabResourceRegistry, ProteinEntry, SequenceEntry
from biolabcalc.tube_inventory import TubeRecord


def _run_cli(argv: List[str]) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli_main(argv)
    return buf.getvalue()


def _run_cli_json(argv: List[str]) -> dict:
    return json.loads(_run_cli(argv))


class TestInventoryInterop(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = str(self.tmp_path / "lab_registry.sqlite3")
        self.inv_path = str(self.tmp_path / "tube_inventory.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_export_to_fasta_wrapping_and_rich_headers(self) -> None:
        long_seq = "ATGC" * 30  # 120 nt -> wraps across 2 lines (80 + 40)
        t = TubeRecord(
            tube_id="T1",
            sample_name="Aptamer_Lead",
            alt_names=("GK2-5A", "Clone5"),
            sample_type="Aptamer",
            cycle_number="R5",
            box_label="Pink Plasmid",
            slot="A1",
            concentration_value=50.0,
            concentration_unit="uM",
            maker_id="researcher_alpha",
            owner_id="researcher_alpha",
            is_communal=True,
            sequence=long_seq,
        )
        out_fa = str(self.tmp_path / "out.fasta")
        fasta_txt = export_to_fasta([t], output_path=out_fa)
        self.assertTrue(os.path.isfile(out_fa))
        lines = fasta_txt.strip().splitlines()
        self.assertTrue(lines[0].startswith(">Aptamer_Lead"))
        self.assertIn("alt=GK2-5A,Clone5", lines[0])
        self.assertIn("cycle=R5", lines[0])
        self.assertIn("communal=true", lines[0])
        self.assertEqual(len(lines[1]), 80)
        self.assertEqual(len(lines[2]), 40)

    def test_import_from_fasta_roundtrip_and_multiline(self) -> None:
        raw = (
            ">SeqOne | alt=Alias1,Alias2 | type=RNA | cycle=R7 | owner=researcher_alpha\n"
            "GGGAAAUUUCCC\n"
            "AAACCCGGG\n"
            "; comment line ignored\n"
            ">SeqTwo | type=Primer\n"
            "ATGCGATCGATCG\n"
        )
        entries = import_from_fasta(raw)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].name, "SeqOne")
        self.assertEqual(entries[0].alt_names, ("Alias1", "Alias2"))
        self.assertEqual(entries[0].biomolecule_type, "RNA")
        self.assertEqual(entries[0].cycle_number, "R7")
        self.assertEqual(entries[0].sequence, "GGGAAAUUUCCCAAACCCGGG")
        self.assertEqual(entries[1].name, "SeqTwo")

    def test_export_to_fasta_skips_unsequenced_items(self) -> None:
        t_no_seq = TubeRecord(tube_id="T0", sample_name="10% APS", sample_type="Reagent")
        t_seq = SequenceEntry(name="Primer1", sequence="ATGCCGTAG", biomolecule_type="Primer")
        out = export_to_fasta([t_no_seq, t_seq])
        self.assertNotIn("10% APS", out)
        self.assertIn(">Primer1", out)

    def test_import_from_genbank_single_plasmid(self) -> None:
        gb_text = """LOCUS       pUC19_Test               30 bp    DNA     circular SYN 01-JAN-2026
DEFINITION  Cloning vector pUC19 synthetic test construct
            spanning multiple lines.
ACCESSION   M77789
SOURCE      synthetic construct
  ORGANISM  synthetic construct
ORIGIN
        1 atgcatgcat gcatgcatgc atgcatgcat
//
"""
        gb_path = str(self.tmp_path / "puc19.gb")
        Path(gb_path).write_text(gb_text, encoding="utf-8")
        entries = import_from_genbank(gb_path)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e.name, "pUC19_Test")
        self.assertEqual(e.biomolecule_type, "Plasmid")
        self.assertEqual(e.reference_number, "M77789")
        self.assertEqual(len(e.sequence), 30)
        cf = dict(e.custom_fields)
        self.assertEqual(cf["topology"], "circular")
        self.assertEqual(cf["accession"], "M77789")

    def test_import_from_genbank_multi_record_rna(self) -> None:
        gb_multi = """LOCUS       RecA 10 bp RNA linear 01-JAN-2026
DEFINITION  First RNA
ORIGIN
        1 augcaugcau
//
LOCUS       RecB 8 bp DNA linear 01-JAN-2026
DEFINITION  Second DNA
ORIGIN
        1 gctagcta
//
"""
        entries = import_from_genbank(gb_multi)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].biomolecule_type, "RNA")
        self.assertEqual(entries[1].name, "RecB")

    def test_benchling_csv_profile_roundtrip_preserves_custom_fields(self) -> None:
        t = TubeRecord(
            tube_id="T_B",
            sample_name="GluK2_Apt",
            alt_names=("GK2",),
            sample_type="Aptamer",
            cycle_number="R5",
            box_label="Aptamer Box",
            slot="B3",
            volume_ul=75.0,
            concentration_value=10.0,
            concentration_unit="uM",
            maker_id="researcher_alpha",
            owner_id="researcher_alpha",
            is_communal=False,
            sequence="GCGATCGATC",
            custom_fields=(("target", "GluK2"), ("Kd_nM", "14")),
        )
        csv_txt = export_inventory_profile([t], profile="benchling")
        self.assertIn("target", csv_txt.splitlines()[0])
        restored = import_inventory_profile(csv_txt, profile="benchling")
        self.assertEqual(len(restored), 1)
        r = restored[0]
        self.assertEqual(r.sample_name, "GluK2_Apt")
        self.assertEqual(r.owner_id, "researcher_alpha")
        self.assertEqual(r.custom_fields_dict()["target"], "GluK2")
        self.assertEqual(r.custom_fields_dict()["Kd_nM"], "14")

    def test_quartzy_csv_profile_roundtrip(self) -> None:
        t = TubeRecord(
            tube_id="T_Q",
            sample_name="T7 RNA Polymerase",
            vendor="NEB",
            reference_number="M0251S",
            lot_number="LOT-123",
            freezer_location="-20C Freezer",
            box_label="Enzyme Rack",
            slot="A4",
            volume_ul=2000.0,
            volume_unit="mL",
            is_communal=True,
            owner_id="jane_doe",
        )
        csv_txt = export_inventory_profile([t], profile="quartzy")
        restored = import_inventory_profile(csv_txt, profile="quartzy")
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].vendor, "NEB")
        self.assertEqual(restored[0].reference_number, "M0251S")
        self.assertEqual(restored[0].box_label, "Enzyme Rack")
        self.assertEqual(restored[0].slot, "A4")
        self.assertTrue(restored[0].is_communal)

    def test_generic_tsv_profile_roundtrip(self) -> None:
        t = TubeRecord(
            tube_id="T_TSV",
            sample_name="10X TBE",
            sample_type="Buffer",
            box_label="Shelf 2",
            slot="C1",
            volume_ul=1000000.0,
            is_communal=True,
        )
        tsv_txt = export_inventory_profile([t], profile="generic_tsv")
        self.assertIn("\t", tsv_txt)
        restored = import_inventory_profile(tsv_txt, profile="generic_tsv")
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].tube_id, "T_TSV")
        self.assertEqual(restored[0].volume_ul, 1000000.0)

    def test_profile_export_formula_injection_neutralized(self) -> None:
        t = TubeRecord(
            tube_id="T_INJ",
            sample_name="=CMD|'/C calc'!A0",
            notes="+1+1",
        )
        csv_txt = export_inventory_profile([t], profile="benchling")
        self.assertIn("'=CMD", csv_txt)
        self.assertIn("'+1+1", csv_txt)

    def test_invalid_profile_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            export_inventory_profile([], profile="unknown_eln")
        with self.assertRaises(ValueError):
            import_inventory_profile("", profile="unknown_eln")

    def test_v_catalog_unified_sqlite_view_unites_all_tables_with_owner(self) -> None:
        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        upsert_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
        )
        reg.upsert_sequence(
            SequenceEntry(name="Apt_View", sequence="ATGCGATC", author_name="researcher_alpha")
        )
        reg.upsert_protein(ProteinEntry(name="Prot_View", mw_kda=55.0))
        reg.upsert_resource(LabResourceEntry(name="Res_View", category="buffer"))

        conn = reg._connect()
        try:
            rows = conn.execute("SELECT * FROM v_catalog_unified").fetchall()
            sources = {r["source_table"] for r in rows}
            self.assertEqual(sources, {"sequence", "protein", "lab_resource"})
            apt_row = [r for r in rows if r["name"] == "Apt_View"][0]
            self.assertEqual(apt_row["owner_initials"], "RA")
            self.assertEqual(apt_row["owner_has_left_lab"], 0)
        finally:
            conn.close()

    def test_format_bench_card_markdown_and_text_with_alumni_status(self) -> None:
        upsert_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
        )
        mark_user_left_lab("researcher_alpha", left_date="2026-12-01", db_path=self.db_path)
        t = TubeRecord(
            tube_id="T_DYE",
            sample_name="6X DNA Loading Dye",
            sample_type="Loading Buffer",
            volume_ul=10000.0,
            volume_unit="mL",
            concentration_value=6.0,
            concentration_unit="X",
            maker_id="researcher_alpha",
            owner_id="researcher_alpha",
            is_communal=True,
            box_label="Bench Box",
            slot="A1",
        )
        md = format_bench_card(t, fmt="markdown", user_db_path=self.db_path)
        self.assertIn("Researcher Alpha (RA)", md)
        self.assertIn("Alumni", md)
        self.assertIn("Communal", md)
        self.assertIn("60.0 mL", md)
        self.assertIn("2.0 uL", md)

        txt = format_bench_card(t, fmt="text", user_db_path=self.db_path)
        self.assertIn("=== BENCH CARD:", txt)
        self.assertIn("Bench Box > A1", txt)

    def test_cli_export_fasta_and_registry_import_fasta(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "CLI_Seq_1",
                "--type",
                "Aptamer",
                "--seq",
                "GGGAAAUUUCCCGGG",
                "--cycle",
                "R4",
                "--box-label",
                "SeqBox",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        fa_path = str(self.tmp_path / "cli_export.fasta")
        exp = _run_cli_json(
            ["tube", "export-fasta", "--out", fa_path, "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(exp["record_count"], 1)
        self.assertTrue(os.path.isfile(fa_path))

        db2 = str(self.tmp_path / "db2.sqlite3")
        imp = _run_cli_json(
            ["registry", "import-fasta", "-i", fa_path, "--db", db2, "--json"]
        )
        self.assertEqual(imp["imported_count"], 1)
        reg2 = LabResourceRegistry(db2)
        self.assertEqual(reg2.lookup_by_name("CLI_Seq_1")["sequence"], "GGGAAAUUUCCCGGG")

    def test_cli_registry_import_genbank(self) -> None:
        gb_path = str(self.tmp_path / "test_vec.gb")
        Path(gb_path).write_text(
            "LOCUS       pVec9 12 bp DNA circular 01-JAN-2026\nORIGIN\n 1 aattccggaatt\n//\n",
            encoding="utf-8",
        )
        res = _run_cli_json(
            ["registry", "import-genbank", "-i", gb_path, "--db", self.db_path, "--json"]
        )
        self.assertEqual(res["imported_count"], 1)
        reg = LabResourceRegistry(self.db_path)
        self.assertIsNotNone(reg.lookup_by_name("pVec9"))

    def test_cli_export_and_import_profile_benchling(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "10% APS",
                "--volume",
                "500",
                "--box-label",
                "GelBox",
                "--create-box",
                "--field",
                "lot_note=fresh",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        prof_csv = str(self.tmp_path / "benchling.csv")
        exp = _run_cli_json(
            [
                "tube",
                "export-profile",
                "--profile",
                "benchling",
                "--out",
                prof_csv,
                "--inventory",
                self.inv_path,
                "--json",
            ]
        )
        self.assertEqual(exp["row_count"], 1)

        inv2 = str(self.tmp_path / "inv2.json")
        imp = _run_cli_json(
            [
                "tube",
                "import-profile",
                "--profile",
                "benchling",
                "-i",
                prof_csv,
                "--inventory",
                inv2,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(imp["merge_stats"]["inserted"], 1)

    def test_cli_bench_card(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "CardSample",
                "--volume",
                "40",
                "--box-label",
                "BoxC",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        res = _run_cli_json(
            [
                "tube",
                "bench-card",
                "--query",
                "CardSample",
                "--format",
                "markdown",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertIn("CardSample", res["card"])


if __name__ == "__main__":
    unittest.main()
