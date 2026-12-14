"""CLI and Web UI tests for BioLabCalc Tube/Reagent Freezer Inventory and Registry (Sprint 4)."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

import biolabcalc  # noqa: F401 - ensure Windows registry mime guard runs before optional imports
from biolabcalc.cli import build_parser, main as cli_main
from biolabcalc.resource_registry import LabResourceRegistry
from biolabcalc.tube_inventory import TubeInventory

try:
    import openpyxl
except ImportError:
    openpyxl = None


def _run_cli(argv: List[str]) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli_main(argv)
    return buf.getvalue()


def _run_cli_json(argv: List[str]) -> dict:
    raw = _run_cli(argv)
    return json.loads(raw)


class TestCLIRegistryCommands(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = str(self.tmp_path / "lab_registry.sqlite3")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parser_registers_tube_and_registry(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["registry", "init", "--db", self.db_path, "--json"])
        self.assertEqual(args.command, "registry")
        self.assertEqual(args.registry_action, "init")
        targs = parser.parse_args(["tube", "list", "--json"])
        self.assertEqual(targs.command, "tube")
        self.assertEqual(targs.tube_action, "list")

    def test_registry_init_and_seed_acronyms(self) -> None:
        res_init = _run_cli_json(["registry", "init", "--db", self.db_path, "--json"])
        self.assertEqual(res_init["status"], "success")
        self.assertTrue(os.path.isfile(self.db_path))

        res_seed = _run_cli_json(["registry", "seed-acronyms", "--db", self.db_path, "--json"])
        self.assertEqual(res_seed["status"], "success")
        self.assertGreaterEqual(res_seed["seeded_count"], 15)

    def test_registry_scale_buffer_10x_tbe_to_2l(self) -> None:
        _run_cli_json(["registry", "seed-acronyms", "--db", self.db_path, "--json"])
        res = _run_cli_json(
            ["registry", "scale-buffer", "--name", "10X TBE", "--volume-ml", "2000", "--db", self.db_path, "--json"]
        )
        recipe = res["recipe"]
        self.assertEqual(recipe["target_volume_ml"], 2000.0)
        by_name = {c["component_name"]: c for c in recipe["components"]}
        self.assertIn("Tris", by_name)
        self.assertAlmostEqual(by_name["Tris"]["mass_g"], 215.6292, places=1)
        self.assertIn("Boric Acid", by_name)

    def test_registry_add_seq_protein_resource_and_search(self) -> None:
        _run_cli_json(
            [
                "registry",
                "add-seq",
                "--name",
                "GluK2_R5_CloneA",
                "--seq",
                "GGGAGGACGAUGCG",
                "--alt-names",
                "GK2-5A, Clone5A",
                "--kind",
                "Aptamer",
                "--cycle",
                "R5",
                "--field",
                "Kd_nM=12.5",
                "--db",
                self.db_path,
                "--json",
            ]
        )
        _run_cli_json(
            [
                "registry",
                "add-protein",
                "--name",
                "T7 RNA Polymerase",
                "--alt-names",
                "T7 RNAP",
                "--protein-type",
                "Enzyme",
                "--mw-kda",
                "98.8",
                "--db",
                self.db_path,
                "--json",
            ]
        )
        _run_cli_json(
            [
                "registry",
                "add-resource",
                "--name",
                "Custom Binding Buffer",
                "--category",
                "buffer",
                "--ph",
                "7.4",
                "--component",
                "HEPES:20:mM:238.3",
                "--component",
                "NaCl:150:mM:58.44",
                "--db",
                self.db_path,
                "--json",
            ]
        )

        hits_alias = _run_cli_json(
            ["registry", "search", "--query", "Clone5A", "--db", self.db_path, "--json"]
        )
        self.assertEqual(hits_alias["count"], 1)
        self.assertEqual(hits_alias["results"][0]["name"], "GluK2_R5_CloneA")

        hits_seq = _run_cli_json(
            ["registry", "search", "--query", "AGGACGA", "--db", self.db_path, "--json"]
        )
        self.assertEqual(hits_seq["count"], 1)

        hits_field = _run_cli_json(
            ["registry", "search", "--query", "12.5", "--db", self.db_path, "--json"]
        )
        self.assertEqual(hits_field["count"], 1)

    def test_registry_import_legacy_aptamers_readonly(self) -> None:
        legacy_db = str(self.tmp_path / "legacy_aptamers.sqlite3")
        conn = sqlite3.connect(legacy_db)
        try:
            conn.execute(
                "CREATE TABLE aptamers (name TEXT, sequence TEXT, cycle TEXT, target TEXT, notes TEXT)"
            )
            conn.execute(
                "INSERT INTO aptamers VALUES ('LegacyApt7', 'ACGTACGTACGT', 'R7', 'GluA1', 'from legacy')"
            )
            conn.commit()
        finally:
            conn.close()

        res = _run_cli_json(
            [
                "registry",
                "import-legacy-aptamers",
                "--source-db",
                legacy_db,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res["imported_count"], 1)

        hits = _run_cli_json(
            ["registry", "search", "--query", "LegacyApt7", "--db", self.db_path, "--json"]
        )
        self.assertEqual(hits["count"], 1)

    def test_registry_export_catalog_csv_and_json(self) -> None:
        _run_cli_json(["registry", "seed-acronyms", "--db", self.db_path, "--json"])
        csv_out = str(self.tmp_path / "cat.csv")
        json_out = str(self.tmp_path / "cat.json")
        res_csv = _run_cli_json(
            ["registry", "export-catalog", "-o", csv_out, "--db", self.db_path, "--json"]
        )
        self.assertGreaterEqual(res_csv["row_count"], 15)
        self.assertTrue(os.path.isfile(csv_out))

        res_json = _run_cli_json(
            ["registry", "export-catalog", "-o", json_out, "--db", self.db_path, "--json"]
        )
        self.assertEqual(res_json["row_count"], res_csv["row_count"])
        with open(json_out, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertIn("catalog", data)


class TestCLITubeCommands(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = str(self.tmp_path / "lab_registry.sqlite3")
        self.inv_path = str(self.tmp_path / "tube_inventory.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tube_add_shorthand_loading_dye_and_aliquots(self) -> None:
        res_dye = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "6X DNA Loading Dye",
                "--volume",
                "10",
                "--vol-unit",
                "mL",
                "--box-label",
                "Bench Buffer Box",
                "--create-box",
                "--freezer",
                "4°C Fridge",
                "--slot",
                "A1",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_dye["added_count"], 1)
        t = res_dye["tubes"][0]
        self.assertEqual(t["concentration_value"], 6.0)
        self.assertEqual(t["concentration_unit"], "X")
        self.assertAlmostEqual(t["working_volume_1x_ml"], 60.0, places=2)
        self.assertAlmostEqual(t["loading_buffer_add_per_10ul_sample_ul"], 2.0, places=2)

        res_aps = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "10% APS",
                "--alt-names",
                "Ammonium Persulfate, APS-10",
                "--cycle",
                "R5",
                "--seq",
                "GCGTTTACG",
                "--volume",
                "500",
                "--vol-unit",
                "uL",
                "--aliquots",
                "4",
                "--box-label",
                "Aptamer Box 1",
                "--create-box",
                "--freezer",
                "-20°C Freezer",
                "--field",
                "target=GluK2",
                "--field",
                "buffer_lot=LOT-99",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_aps["added_count"], 4)
        self.assertEqual(res_aps["tubes"][0]["concentration_value"], 10.0)
        self.assertAlmostEqual(res_aps["tubes"][0]["mw_da"], 228.2, places=1)
        self.assertEqual([x["slot"] for x in res_aps["tubes"]], ["A1", "A2", "A3", "A4"])

    def test_tube_search_by_alias_cycle_seq_and_custom_field(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "Pool-C9",
                "--alt-names",
                "SelectRound9, SR9",
                "--type",
                "Aptamer",
                "--cycle",
                "R9",
                "--seq",
                "AAACCCGGGTTT",
                "--volume",
                "50",
                "--box-label",
                "SELEX Box",
                "--create-box",
                "--field",
                "affinity_uM=0.045",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )

        # Alias search
        r_alias = _run_cli_json(["tube", "search", "--query", "SelectRound9", "--inventory", self.inv_path, "--json"])
        self.assertEqual(r_alias["count"], 1)

        # Cycle search
        r_cycle = _run_cli_json(["tube", "search", "--cycle", "R9", "--inventory", self.inv_path, "--json"])
        self.assertEqual(r_cycle["count"], 1)

        # Sequence substring search
        r_seq = _run_cli_json(["tube", "search", "--seq-query", "CCCGGG", "--inventory", self.inv_path, "--json"])
        self.assertEqual(r_seq["count"], 1)

        # Custom field search
        r_cf = _run_cli_json(["tube", "search", "--query", "0.045", "--inventory", self.inv_path, "--json"])
        self.assertEqual(r_cf["count"], 1)

    def test_tube_consume_move_and_box_map(self) -> None:
        added = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "T7 RNAP Stock",
                "--type",
                "Protein",
                "--protein-type",
                "Enzyme",
                "--volume",
                "100",
                "--box-label",
                "Enzyme Box",
                "--create-box",
                "--slot",
                "B2",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        tube_id = added["tubes"][0]["tube_id"]

        consumed = _run_cli_json(
            ["tube", "consume", "--tube-id", tube_id, "--amount", "25", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(consumed["tube"]["volume_ul"], 75.0)
        self.assertEqual(consumed["tube"]["freeze_thaw_cycles"], 1)

        moved = _run_cli_json(
            ["tube", "move", "--tube-id", tube_id, "--to-slot", "C4", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(moved["tube"]["slot"], "C4")

        bmap = _run_cli_json(["tube", "box-map", "--box", "Enzyme Box", "--inventory", self.inv_path, "--json"])
        self.assertEqual(bmap["occupied"], 1)
        self.assertIsNotNone(bmap["slots"]["C4"])
        self.assertIsNone(bmap["slots"]["B2"])

        ascii_map = _run_cli(["tube", "box-map", "--box", "Enzyme Box", "--inventory", self.inv_path])
        self.assertIn("T7 RNAP St", ascii_map)

    def test_tube_import_csv(self) -> None:
        csv_file = self.tmp_path / "tubes.csv"
        with open(csv_file, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["sample_name", "sample_type", "box_label", "freezer_location", "slot", "volume_ul"])
            w.writerow(["4X Laemmli SDS Loading Buffer", "Buffer", "Gel Reagents", "4°C Fridge", "A1", "2000"])
            w.writerow(["=1+1", "Reagent", "Gel Reagents", "4°C Fridge", "A2", "500"])

        res = _run_cli_json(
            ["tube", "import-csv", "-i", str(csv_file), "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(res["imported_rows"], 2)
        self.assertEqual(res["merge_stats"]["inserted"], 2)

        listed = _run_cli_json(["tube", "list", "--inventory", self.inv_path, "--json"])
        self.assertEqual(listed["count"], 2)
        laemmli = [t for t in listed["tubes"] if "Laemmli" in t["sample_name"]][0]
        self.assertEqual(laemmli["concentration_value"], 4.0)
        self.assertEqual(laemmli["concentration_unit"], "X")

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_tube_new_box_sheet_new_reagents_sheet_and_export_excel(self) -> None:
        box_xlsx = str(self.tmp_path / "box_log.xlsx")
        reag_xlsx = str(self.tmp_path / "reagents.xlsx")
        exp_xlsx = str(self.tmp_path / "export_inv.xlsx")

        res_box = _run_cli_json(
            [
                "tube",
                "new-box-sheet",
                "--box-label",
                "Aptamer Box 3",
                "--box-color",
                "green",
                "--slots",
                "81",
                "--freezer",
                "-80°C Vault",
                "-o",
                box_xlsx,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertTrue(os.path.isfile(box_xlsx))
        self.assertEqual(res_box["box"]["color_tag"], "green")

        _run_cli_json(
            [
                "tube",
                "new-reagents-sheet",
                "-o",
                reag_xlsx,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertTrue(os.path.isfile(reag_xlsx))

        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "10X TBE",
                "--volume",
                "1000",
                "--vol-unit",
                "mL",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        res_exp = _run_cli_json(
            ["tube", "export-excel", "-o", exp_xlsx, "--inventory", self.inv_path, "--db", self.db_path, "--json"]
        )
        self.assertTrue(os.path.isfile(exp_xlsx))
        self.assertEqual(res_exp["tube_count"], 1)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_tube_mass_box_sheets_and_recursive_import_dir(self) -> None:
        sheets_dir = self.tmp_path / "freezer_sheets"
        res_mass = _run_cli_json(
            [
                "tube",
                "mass-box-sheets",
                "--count",
                "3",
                "--prefix",
                "RackA",
                "--freezer",
                "-80°C Cryo",
                "--slots",
                "81",
                "--include-reagents-folder",
                "-o",
                str(sheets_dir),
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_mass["box_count"], 3)
        self.assertTrue((sheets_dir / "Master_Freezer_Index.xlsx").is_file())
        self.assertTrue((sheets_dir / "General_Reagents").is_dir())

        # Modify first box workbook with a sample & sequence, then import whole directory
        box1_file = sorted(sheets_dir.glob("*RackA-01*.xlsx"))[0]
        wb = openpyxl.load_workbook(str(box1_file))
        try:
            ws = wb.active
            col_by_hdr = {}
            for col_i in range(1, ws.max_column + 1):
                hv = ws.cell(row=4, column=col_i).value
                if hv:
                    col_by_hdr[str(hv).strip().lower()] = col_i
            name_col = next(c for h, c in col_by_hdr.items() if "sample name" in h or "reagent name" in h)
            type_col = next(c for h, c in col_by_hdr.items() if "sample type" in h or "category" in h)
            cycle_col = next(c for h, c in col_by_hdr.items() if "cycle" in h)
            seq_col = next(c for h, c in col_by_hdr.items() if "sequence" in h)
            vol_col = next(c for h, c in col_by_hdr.items() if h == "volume" or h.startswith("volume"))
            # Row 5 is the first data row in Tube_Logging_Sheet (Slot A1)
            ws.cell(row=5, column=name_col, value="CliRound6_Apt")
            ws.cell(row=5, column=type_col, value="Aptamer")
            ws.cell(row=5, column=cycle_col, value="R6")
            ws.cell(row=5, column=seq_col, value="GGGAAAUUUCCC")
            ws.cell(row=5, column=vol_col, value=120.0)
            wb.save(str(box1_file))
        finally:
            wb.close()

        res_imp = _run_cli_json(
            [
                "tube",
                "import-dir",
                "-i",
                str(sheets_dir),
                "--auto-register-seqs",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertGreaterEqual(res_imp["file_count"], 3)
        self.assertGreaterEqual(res_imp["tube_count"], 1)

        reg = LabResourceRegistry(self.db_path)
        found = reg.lookup_by_name("CliRound6_Apt")
        self.assertIsNotNone(found)
        self.assertEqual(found["sequence"], "GGGAAAUUUCCC")

        # Cleanup handles before TemporaryDirectory exits
        inv = TubeInventory.from_json(self.inv_path)
        self.assertGreaterEqual(len(inv.boxes), 3)

    def test_tube_consume_to_zero_marks_depleted(self) -> None:
        res = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "10% SDS",
                "--volume",
                "50",
                "--box-label",
                "Buffer Box",
                "--create-box",
                "--slot",
                "A1",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        tid = res["tubes"][0]["tube_id"]
        done = _run_cli_json(
            ["tube", "consume", "--tube-id", tid, "--amount", "50", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(done["tube"]["volume_ul"], 0.0)
        self.assertEqual(done["tube"]["status"], "Depleted")

    def test_tube_consume_ml_unit_conversion(self) -> None:
        res = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "0.5 M EDTA pH 8.0",
                "--volume",
                "5",
                "--vol-unit",
                "mL",
                "--box-label",
                "Reagent Box",
                "--create-box",
                "--slot",
                "A1",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        tid = res["tubes"][0]["tube_id"]
        done = _run_cli_json(
            [
                "tube",
                "consume",
                "--tube-id",
                tid,
                "--amount",
                "2",
                "--unit",
                "mL",
                "--no-freeze-thaw",
                "--inventory",
                self.inv_path,
                "--json",
            ]
        )
        self.assertEqual(done["tube"]["volume_ul"], 3000.0)
        self.assertEqual(done["tube"]["freeze_thaw_cycles"], 0)

    def test_tube_list_filters_by_type_and_freezer(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "Apt-1",
                "--type",
                "Aptamer",
                "--freezer",
                "-80°C A",
                "--box-label",
                "B1",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "1X PBS",
                "--type",
                "Buffer",
                "--freezer",
                "4°C Fridge",
                "--box-label",
                "B2",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        only_apt = _run_cli_json(
            ["tube", "list", "--type", "Aptamer", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(only_apt["count"], 1)
        self.assertEqual(only_apt["tubes"][0]["sample_name"], "Apt-1")

        only_fridge = _run_cli_json(
            ["tube", "list", "--freezer", "4°C Fridge", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(only_fridge["count"], 1)
        self.assertEqual(only_fridge["tubes"][0]["sample_name"], "1X PBS")

    def test_tube_box_map_10x10_capacity_and_text_output(self) -> None:
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "Primer-F1",
                "--type",
                "Primer",
                "--slots",
                "100",
                "--slot",
                "J10",
                "--box-label",
                "Primer 100Box",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        bmap = _run_cli_json(
            ["tube", "box-map", "--box", "Primer 100Box", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(bmap["capacity"], 100)
        self.assertEqual(bmap["occupied"], 1)
        self.assertIsNotNone(bmap["slots"]["J10"])

    def test_registry_search_category_filter(self) -> None:
        _run_cli_json(["registry", "seed-acronyms", "--db", self.db_path, "--json"])
        _run_cli_json(
            [
                "registry",
                "add-seq",
                "--name",
                "R10_Seq",
                "--seq",
                "GGTTGGTGTGGTTGG",
                "--kind",
                "Aptamer",
                "--db",
                self.db_path,
                "--json",
            ]
        )
        seqs = _run_cli_json(
            ["registry", "search", "--category", "Aptamer", "--db", self.db_path, "--json"]
        )
        self.assertEqual(seqs["count"], 1)
        self.assertEqual(seqs["results"][0]["name"], "R10_Seq")

    def test_cli_help_lists_tube_and_registry(self) -> None:
        parser = build_parser()
        help_text = parser.format_help()
        self.assertIn("tube", help_text)
        self.assertIn("registry", help_text)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_tube_mass_box_sheets_combined_and_no_reagents_folder(self) -> None:
        combined_xlsx = str(self.tmp_path / "combined_boxes.xlsx")
        res_c = _run_cli_json(
            [
                "tube",
                "mass-box-sheets",
                "--count",
                "2",
                "--layout",
                "combined",
                "--no-reagents-folder",
                "-o",
                combined_xlsx,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_c["mode"], "combined")
        self.assertTrue(os.path.isfile(combined_xlsx))

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_tube_import_excel_conflict_policies(self) -> None:
        exp_xlsx = str(self.tmp_path / "roundtrip.xlsx")
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "T4 DNA Ligase",
                "--volume",
                "100",
                "--box-label",
                "Enzymes",
                "--create-box",
                "--slot",
                "A1",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        _run_cli_json(
            ["tube", "export-excel", "-o", exp_xlsx, "--inventory", self.inv_path, "--db", self.db_path, "--json"]
        )
        res_skip = _run_cli_json(
            [
                "tube",
                "import-excel",
                "-i",
                exp_xlsx,
                "--conflict",
                "skip",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_skip["merge_stats"]["skipped"], 1)
        res_ups = _run_cli_json(
            [
                "tube",
                "import-excel",
                "-i",
                exp_xlsx,
                "--conflict",
                "upsert",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(res_ups["merge_stats"]["updated"], 1)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_tube_sync_excel_updates_json_registry_and_eln_db(self) -> None:
        from biolabcalc.eln.storage.sqlite_store import SQLiteStore

        exp_xlsx = str(self.tmp_path / "sync_roundtrip.xlsx")
        eln_db = str(self.tmp_path / "eln_sync.sqlite")
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "T7 RNAP Stock",
                "--type",
                "Protein",
                "--seq",
                "MNTINIAKNDFSDIELAAIPFNTLADHYGERLAREQLALEHESYEMGEARFRKMFERQLKAGEVADNAAAKPLITTL",
                "--volume",
                "50",
                "--box-label",
                "Enzymes",
                "--create-box",
                "--box-type",
                "half_box",
                "--slot",
                "A1",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        _run_cli_json(
            ["tube", "export-excel", "-o", exp_xlsx, "--inventory", self.inv_path, "--db", self.db_path, "--json"]
        )
        wb = openpyxl.load_workbook(exp_xlsx)
        try:
            ws = wb["Master_Tube_Log"]
            hdr = {str(ws.cell(row=3, column=c).value or "").strip().lower(): c for c in range(1, ws.max_column + 1)}
            ws.cell(row=4, column=hdr["volume"], value=120.0)
            ws.cell(row=4, column=hdr["notes"], value="Updated via Excel sheet")
            wb.save(exp_xlsx)
        finally:
            wb.close()

        synced = _run_cli_json(
            [
                "tube",
                "sync-excel",
                "-i",
                exp_xlsx,
                "--conflict",
                "upsert",
                "--eln-db",
                eln_db,
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(synced["merge_stats"]["updated"], 1)
        self.assertEqual(synced["registered_sequences"], 1)
        self.assertEqual(synced["eln_sync_stats"]["inserted"], 1)

        # Verify updated JSON inventory + ELN SQLite store
        listed = _run_cli_json(
            ["tube", "search", "--query", "T7 RNAP Stock", "--inventory", self.inv_path, "--db", self.db_path, "--json"]
        )
        self.assertAlmostEqual(listed["tubes"][0]["volume_ul"], 120.0)
        store = SQLiteStore(db_path=eln_db)
        try:
            eln_tubes = store.list_entities("inventory_tube")
            self.assertTrue(any(t.get("sample_name") == "T7 RNAP Stock" and t.get("volume_ul") == 120.0 for t in eln_tubes))
        finally:
            store.close()

    def test_anonymized_defaults_across_src(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        for rel in (
            "src/biolabcalc/cli.py",
            "src/biolabcalc/cli_inventory.py",
            "src/biolabcalc/eln/api/auth.py",
            "src/biolabcalc/eln/schema/seed_data.py",
            "src/biolabcalc/eln/web/templates/index.html",
            "src/biolabcalc/eln/web/static/freezer_grid.js",
        ):
            txt = (repo_root / rel).read_text(encoding="utf-8")
            legacy_default_name = bytes.fromhex("4b796c65204c696e696e676572").decode("utf-8")
            for forbidden in (legacy_default_name, "Dr. Jane Doe", "Dr. Elena Rostova", "Dr. Marcus Bell", "eleanor.vance", "Alex Student"):
                self.assertNotIn(forbidden, txt, f"Found non-anonymized default {forbidden!r} in {rel}")


class TestELNWebFreezerUIWiring(unittest.TestCase):
    def setUp(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        self.static_dir = repo_root / "src" / "biolabcalc" / "eln" / "web" / "static"

    def test_api_client_exposes_freezer_crud_and_excel_urls(self) -> None:
        api_js = (self.static_dir / "api_client.js").read_text(encoding="utf-8")
        for needle in (
            "patch(path,",
            "createBox(payload)",
            "searchTubes(query",
            "placeAliquots(payload)",
            "updateTube(tubeId, payload)",
            "consumeTube(tubeId, payload)",
            "deleteTube(tubeId)",
            "getInventoryExcelUrl()",
            "getGeneralReagentsExcelUrl()",
            "getBoxExcelUrl(boxId)",
            "getBoxTemplateExcelUrl(boxId)",
            "importExcel(",
            "importCsv(",
        ):
            self.assertIn(needle, api_js)

    def test_freezer_grid_supports_box_grid_unwrap_modal_search_and_xss_escape(self) -> None:
        grid_js = (self.static_dir / "freezer_grid.js").read_text(encoding="utf-8")
        for needle in (
            "payload.box_grid",
            "Array.isArray(grid.grid)",
            "color_tag",
            "box_label",
            "_tubeMatchesQuery(",
            "freezer-tube-search",
            "+ Log Tube / Reagent",
            "+ Add Custom Field",
            "Download Box Sheet (.xlsx)",
            "General Reagents (.xlsx)",
            "Export All (.xlsx)",
            "btn-import-xlsx",
            "Sync Excel (.xlsx) -> DB",
            "consumeTube",
            "this._escapeHtml(",
        ):
            self.assertIn(needle, grid_js)


if __name__ == "__main__":
    unittest.main()
