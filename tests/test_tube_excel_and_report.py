"""Sprint 2 unit tests for Excel box/reagent/mass sheets, custom column round-trip, and LabReport."""

from __future__ import annotations

import dataclasses
import os
import tempfile
import unittest
from unittest import mock

import biolabcalc  # noqa: F401 - ensures Windows mimetypes registry guard runs first
from biolabcalc.lab_report import LabReport, TubeLogRecord
from biolabcalc.resource_registry import LabResourceRegistry, SequenceEntry
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord

try:
    import openpyxl
except ImportError:
    openpyxl = None

from biolabcalc.excel_extension import (
    BOX_COLOR_HEX,
    batch_import_directory_of_excel_sheets,
    batch_import_tubes_from_excel,
    batch_import_tubes_from_excel_bytes,
    export_tube_inventory_to_excel,
    export_tube_inventory_to_excel_bytes,
    generate_box_logging_sheet,
    generate_box_logging_sheet_bytes,
    generate_general_reagents_sheet,
    generate_general_reagents_sheet_bytes,
    generate_lab_notebook_template,
    generate_mass_box_logging_sheets,
    generate_mass_box_logging_sheets_bytes,
)


class TestLabReportTubeLogging(unittest.TestCase):
    def test_tube_log_record_frozen_and_tuple_coercion(self) -> None:
        rec = TubeLogRecord(
            tube_id="T1",
            sample_name="pUC19",
            alt_names=["pUC19_wt", "Vec1"],  # type: ignore[arg-type]
            cycle_number="R5",
            custom_fields={"target": "LacZ"},  # type: ignore[arg-type]
        )
        self.assertIsInstance(rec.alt_names, tuple)
        self.assertIsInstance(rec.custom_fields, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rec.sample_name = "Other"  # type: ignore[misc]

    def test_lab_report_record_tube_markdown_html_and_json_roundtrip(self) -> None:
        rep = LabReport(title="SELEX R5 Prep", experimenter="kabe89", project="GluK2")
        tube = TubeRecord(
            tube_id="T_R5",
            sample_name="Aptamer_R5",
            sample_type="Aptamer (RNA)",
            alt_names=("FN58",),
            cycle_number="R5",
            sequence="GGGAGGCUUCGAU",
            composition_summary="20 mM HEPES pH 7.4",
            box_label="Aptamers",
            box_color="pink",
            freezer_location="Freezer 2",
            slot="B2",
            volume_ul=80.0,
            concentration_value=50.0,
            concentration_unit="uM",
            custom_fields={"target": "<script>alert(1)</script>"},  # type: ignore[arg-type]
        )
        logged = rep.record_tube(tube)
        self.assertEqual(logged.cycle_number, "R5")
        self.assertEqual(len(rep.tubes), 1)

        md = rep.to_markdown()
        self.assertIn("Logged Tubes & Reagents", md)
        self.assertIn("Aptamer_R5", md)
        self.assertIn("R5", md)

        html_out = rep.to_html()
        self.assertIn("Logged Tubes &amp; Reagents" if "&amp;" in html_out else "Logged Tubes & Reagents", html_out)
        self.assertNotIn("<script>alert(1)</script>", html_out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_out)

        j_str = rep.to_json()
        rep2 = LabReport.from_json(j_str)
        self.assertEqual(len(rep2.tubes), 1)
        self.assertEqual(rep2.tubes[0].cycle_number, "R5")
        self.assertEqual(rep2.tubes[0].alt_names, ("FN58",))

    def test_lab_report_record_tube_keyword_args(self) -> None:
        rep = LabReport()
        rec = rep.record_tube(
            tube_id="T_K1",
            sample_name="10% APS",
            sample_type="Reagent",
            volume_ul=10_000.0,
            volume_unit="mL",
            concentration_value=10.0,
            concentration_unit="% w/v",
            custom_fields={"batch": "A1"},
        )
        self.assertEqual(rec.tube_id, "T_K1")
        self.assertEqual(rec.custom_fields, (("batch", "A1"),))


@unittest.skipIf(openpyxl is None, "openpyxl not installed")
class TestTubeExcelAndReport(unittest.TestCase):
    def test_pink_81_slot_freezer2_plasmid_box_sheet_structure_and_print_setup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg_db = os.path.join(tmpdir, "reg.sqlite3")
            reg = LabResourceRegistry(reg_db)
            reg.seed_common_reagents()
            reg.upsert_sequence(SequenceEntry(name="pUC19", biomolecule_type="Plasmid", sequence="ATGC" * 50))

            out_xlsx = os.path.join(tmpdir, "Freezer2_Plasmid_Box.xlsx")
            tubes = [
                TubeRecord(
                    tube_id="P1",
                    sample_name="pUC19",
                    sample_type="Plasmid",
                    cycle_number="R1",
                    slot="A1",
                    volume_ul=100.0,
                    concentration_value=500.0,
                    concentration_unit="ng/uL",
                    custom_fields={"resistance": "AmpR"},  # type: ignore[arg-type]
                )
            ]
            generate_box_logging_sheet(
                output_path=out_xlsx,
                box_label="Plasmid Box",
                freezer_name="Freezer 2",
                color_tag="pink",
                slots=81,
                storage_temp="-80C",
                existing_tubes=tubes,
                registry_db_path=reg_db,
            )

            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertIn("Box_Log_Sheet", wb.sheetnames)
                self.assertIn("Box_Grid_Map", wb.sheetnames)
                self.assertIn("Sequence_Resource_Catalog", wb.sheetnames)
                self.assertIn("_Dropdown_Lists", wb.sheetnames)
                self.assertIn("_BioLabCalc_Meta", wb.sheetnames)

                self.assertEqual(wb["_Dropdown_Lists"].sheet_state, "hidden")
                self.assertEqual(wb["_BioLabCalc_Meta"].sheet_state, "hidden")
                self.assertEqual(wb["Box_Log_Sheet"].sheet_properties.tabColor.rgb[-6:], BOX_COLOR_HEX["pink"])

                ws = wb["Box_Log_Sheet"]
                self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
                self.assertEqual(ws.page_setup.fitToWidth, 1)

                # Pre-numbered 81 slots A1..I9
                self.assertEqual(ws.cell(row=5, column=1).value, "A1")
                self.assertEqual(ws.cell(row=85, column=1).value, "I9")
                self.assertEqual(ws.cell(row=5, column=5).value, "pUC19")

                # Verify hidden-sheet DataValidation references _Dropdown_Lists (never >255 inline)
                dvs = list(ws.data_validations.dataValidation)
                self.assertGreater(len(dvs), 0)
                self.assertTrue(all("_Dropdown_Lists" in str(dv.formula1) for dv in dvs))

                # Verify Box_Grid_Map has 9x9 live formulas and landscape 1x1 fit
                ws_map = wb["Box_Grid_Map"]
                self.assertEqual(ws_map.page_setup.fitToWidth, 1)
                self.assertEqual(ws_map.page_setup.fitToHeight, 1)
                self.assertIn("INDEX('Box_Log_Sheet'", str(ws_map.cell(row=5, column=2).value))
            finally:
                wb.close()

    def test_100_slot_box_without_sequence_column_and_loading_dye_formula(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "box100.xlsx")
            t = TubeRecord(
                tube_id="LD6",
                sample_name="6X DNA Loading Dye",
                sample_type="Loading Dye",
                slot="A1",
                volume_ul=5000.0,
                volume_unit="mL",
                concentration_value=6.0,
                concentration_unit="X",
            )
            generate_box_logging_sheet(
                output_path=out_xlsx,
                box_label="Dyes",
                freezer_name="4C Fridge",
                slots=100,
                include_sequence_column=False,
                existing_tubes=[t],
            )
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertNotIn("Optional Inline Sequence (DNA/RNA/AA)", headers)
                self.assertEqual(ws.cell(row=104, column=1).value, "J10")
                load_col = headers.index("Loading Buf uL / 10uL Sample") + 1
                self.assertIn("10/(", str(ws.cell(row=5, column=load_col).value))
            finally:
                wb.close()

    def test_safe_text_prevents_name_errors_for_minus80c_and_plus_kan50(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "safe_text.xlsx")
            t = TubeRecord(
                tube_id="-80C_T1",
                sample_name="+Kan50",
                alt_names=("=SUM(1,2)",),
                slot="A1",
                notes="-80C glycerol stock",
            )
            generate_box_logging_sheet(output_path=out_xlsx, existing_tubes=[t])
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                self.assertEqual(ws.cell(row=5, column=2).data_type, "s")
                self.assertEqual(ws.cell(row=5, column=5).data_type, "s")
                self.assertEqual(ws.cell(row=5, column=5).value, "+Kan50")
                self.assertEqual(ws.cell(row=5, column=6).data_type, "s")
            finally:
                wb.close()

    def test_box_logging_sheet_bytes_returns_valid_xlsx(self) -> None:
        raw = generate_box_logging_sheet_bytes(box_label="BytesBox", freezer_name="F1")
        self.assertTrue(raw.startswith(b"PK\x03\x04"))

    def test_general_reagents_sheet_and_scalable_buffer_compositions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg_db = os.path.join(tmpdir, "reg.sqlite3")
            reg = LabResourceRegistry(reg_db)
            reg.seed_common_reagents()

            out_xlsx = os.path.join(tmpdir, "General_Reagents_and_Buffers.xlsx")
            reagents = [
                TubeRecord(
                    tube_id="R-APS",
                    sample_name="10% APS",
                    sample_type="Reagent",
                    volume_ul=10_000.0,
                    volume_unit="mL",
                    concentration_value=10.0,
                    concentration_unit="% w/v",
                    freezer_location="4C Fridge",
                ),
                TubeRecord(
                    tube_id="R-6X",
                    sample_name="6X DNA Loading Dye",
                    sample_type="Loading Dye",
                    volume_ul=50_000.0,
                    volume_unit="mL",
                    concentration_value=6.0,
                    concentration_unit="X",
                ),
            ]
            generate_general_reagents_sheet(
                output_path=out_xlsx,
                existing_reagents=reagents,
                registry_db_path=reg_db,
            )

            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertIn("General_Reagents_Log", wb.sheetnames)
                self.assertIn("Buffer_Compositions", wb.sheetnames)
                self.assertIn("Sequence_Resource_Catalog", wb.sheetnames)

                ws_comp = wb["Buffer_Compositions"]
                self.assertEqual(ws_comp["B4"].value, 1000.0)
                comp_names = [ws_comp.cell(row=r, column=1).value for r in range(7, ws_comp.max_row + 1)]
                self.assertIn("10X TBE", comp_names)
                self.assertIn("6X DNA Loading Dye", comp_names)
                self.assertIn("$B$4", str(ws_comp.cell(row=7, column=9).value))
            finally:
                wb.close()

            raw_bytes = generate_general_reagents_sheet_bytes(registry_db_path=reg_db)
            self.assertTrue(raw_bytes.startswith(b"PK\x03\x04"))

    def test_mass_generation_per_box_with_general_reagents_folder_and_hyperlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            specs = [
                FreezerBoxSpec.from_slot_count("Plasmid Box", "Freezer 2", slots=81, color_tag="pink", box_id="b_plasmid"),
                FreezerBoxSpec.from_slot_count("Protein Box", "Freezer 1", slots=100, color_tag="blue", box_id="b_protein"),
            ]
            res = generate_mass_box_logging_sheets(
                box_specs=specs,
                output_dir=tmpdir,
                mode="per_box",
                include_general_reagents_folder=True,
                tubes_by_box={"b_plasmid": [TubeRecord(tube_id="T1", sample_name="pET28a", slot="A1")]},
                general_reagents=[TubeRecord(tube_id="R1", sample_name="10% APS", volume_ul=10_000.0, volume_unit="mL")],
            )
            self.assertEqual(res["mode"], "per_box")
            self.assertTrue(os.path.isfile(res["master_index_path"]))
            self.assertTrue(os.path.isfile(res["general_reagents_path"]))
            self.assertIn("General_Reagents", res["general_reagents_path"])

            wb_idx = openpyxl.load_workbook(res["master_index_path"], data_only=False)
            try:
                ws = wb_idx["Master_Freezer_Index"]
                links = [str(ws.cell(row=r, column=5).value) for r in range(4, 7)]
                self.assertTrue(any("HYPERLINK" in l and "Plasmid" in l for l in links))
                self.assertTrue(any("HYPERLINK" in l and "General_Reagents" in l for l in links))
            finally:
                wb_idx.close()

    def test_mass_generation_combined_workbook_and_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            specs = [
                {"box_label": "Box Alpha", "freezer_name": "Freezer 1", "slots": 81, "color_tag": "green"},
                {"box_label": "Box Beta", "freezer_name": "Freezer 2", "slots": 81, "color_tag": "orange"},
            ]
            out_xlsx = os.path.join(tmpdir, "combined.xlsx")
            res = generate_mass_box_logging_sheets(
                box_specs=specs,
                output_dir=out_xlsx,
                mode="combined",
                include_general_reagents_folder=True,
            )
            self.assertEqual(res["output_path"], os.path.abspath(out_xlsx))
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertIn("Master_Search_Index", wb.sheetnames)
                self.assertIn("General_Reagents_Log", wb.sheetnames)
                self.assertIn("Buffer_Compositions", wb.sheetnames)
                self.assertIn("Log_Box Alpha", wb.sheetnames)
                self.assertIn("Map_Box Alpha", wb.sheetnames)
            finally:
                wb.close()

            raw = generate_mass_box_logging_sheets_bytes(specs)
            self.assertTrue(raw.startswith(b"PK\x03\x04"))

    def test_custom_excel_column_capture_and_shorthand_parsing_on_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "custom_box.xlsx")
            generate_box_logging_sheet(
                output_path=out_xlsx,
                box_label="SELEX Box",
                freezer_name="Freezer 2",
                color_tag="pink",
            )
            # Simulate bench scientist filling rows and adding an arbitrary new column on the right
            wb = openpyxl.load_workbook(out_xlsx)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                name_col = headers.index("Sample / Reagent Name") + 1
                cycle_col = headers.index("Cycle / Round #") + 1
                cf1_col = headers.index("Custom Field 1 (Rename Me)") + 1
                extra_col = ws.max_column + 1

                # Row 5: Shorthand "10% APS" with blank conc/unit + renamed Custom Field
                ws.cell(row=4, column=cf1_col, value="Target Protein")
                ws.cell(row=5, column=name_col, value="10% APS")
                ws.cell(row=5, column=cycle_col, value="Batch4")
                ws.cell(row=5, column=cf1_col, value="PAGE Gel")

                # Row 6: Brand new extra column added by user to the far right
                ws.cell(row=4, column=extra_col, value="KD_nM")
                ws.cell(row=6, column=name_col, value="Aptamer_Lead")
                ws.cell(row=6, column=cycle_col, value="R5")
                ws.cell(row=6, column=extra_col, value=12.5)
                wb.save(out_xlsx)
            finally:
                wb.close()

            tubes = batch_import_tubes_from_excel(out_xlsx)
            self.assertEqual(len(tubes), 2)

            aps = tubes[0]
            self.assertEqual(aps.sample_name, "10% APS")
            self.assertAlmostEqual(aps.concentration_value, 10.0)
            self.assertEqual(aps.concentration_unit, "% w/v")
            self.assertAlmostEqual(aps.effective_mw_da, 228.20, places=2)
            self.assertEqual(aps.cycle_number, "Batch4")
            self.assertEqual(aps.custom_fields_dict()["Target Protein"], "PAGE Gel")

            apt = tubes[1]
            self.assertEqual(apt.cycle_number, "R5")
            self.assertEqual(apt.custom_fields_dict()["KD_nM"], 12.5)

    def test_recursive_import_directory_ignores_lockfiles_and_registers_sequences(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg_db = os.path.join(tmpdir, "reg.sqlite3")
            specs = [
                FreezerBoxSpec.from_slot_count("Plasmid Box", "Freezer 2", slots=81, color_tag="pink", box_id="b1")
            ]
            t_plasmid = TubeRecord(
                tube_id="P-01",
                sample_name="pET_GluK2",
                sample_type="Plasmid",
                sequence="ATGGTGAGCAAGGGCGAG",
                slot="A1",
                volume_ul=50.0,
                custom_fields={"Host": "BL21"},  # type: ignore[arg-type]
            )
            t_reagent = TubeRecord(
                tube_id="R-01",
                sample_name="0.5 M EDTA pH 8.0",
                sample_type="Buffer",
                volume_ul=500_000.0,
                volume_unit="mL",
            )
            generate_mass_box_logging_sheets(
                box_specs=specs,
                output_dir=tmpdir,
                mode="per_box",
                include_general_reagents_folder=True,
                tubes_by_box={"b1": [t_plasmid]},
                general_reagents=[t_reagent],
                registry_db_path=reg_db,
            )
            # Create an Excel lockfile that must be skipped cleanly
            with open(os.path.join(tmpdir, "~$temp_lock.xlsx"), "wb") as lf:
                lf.write(b"not a real zip")

            res = batch_import_directory_of_excel_sheets(
                directory_path=tmpdir,
                conflict_policy="upsert",
                auto_register_sequences=True,
                registry_db_path=reg_db,
            )
            self.assertEqual(len(res["files_imported"]), 2)  # 1 box sheet + 1 General_Reagents sheet
            self.assertEqual(res["tubes_imported"], 2)
            self.assertEqual(res["registered_sequences"], 1)

            reg = LabResourceRegistry(reg_db)
            hit = reg.lookup_by_name("pET_GluK2")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["sequence"], "ATGGTGAGCAAGGGCGAG")

    def test_export_tube_inventory_roundtrip_preserves_custom_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            inv = TubeInventory(
                tubes=(
                    TubeRecord(
                        tube_id="T1",
                        sample_name="6X DNA Loading Dye",
                        sample_type="Loading Dye",
                        volume_ul=10_000.0,
                        volume_unit="mL",
                        concentration_value=6.0,
                        concentration_unit="X",
                        custom_fields={"Bench": "Gel Station 2"},  # type: ignore[arg-type]
                    ),
                )
            )
            out_xlsx = os.path.join(tmpdir, "master_export.xlsx")
            export_tube_inventory_to_excel(inv, out_xlsx)

            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertIn("Master_Tube_Log", wb.sheetnames)
                self.assertIn("Summary_By_Box", wb.sheetnames)
                ws = wb["Master_Tube_Log"]
                headers = [ws.cell(row=3, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertIn("Bench", headers)
            finally:
                wb.close()

            reimported = batch_import_tubes_from_excel(out_xlsx)
            self.assertEqual(len(reimported), 1)
            self.assertEqual(reimported[0].custom_fields_dict()["Bench"], "Gel Station 2")

            raw = export_tube_inventory_to_excel_bytes(inv)
            parsed = batch_import_tubes_from_excel_bytes(raw)
            self.assertEqual(len(parsed), 1)

    def test_lab_notebook_template_has_12_tabs_including_tube_freezer_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "template12.xlsx")
            generate_lab_notebook_template(out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertGreaterEqual(len(wb.sheetnames), 12)
                self.assertIn("Tube_Freezer_Inventory", wb.sheetnames)
            finally:
                wb.close()

    def test_lab_report_to_excel_includes_tube_inventory_tab(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rep = LabReport(title="Cloning & Stock Check")
            rep.record_tube(
                tube_id="T99",
                sample_name="-80C_Glycerol",
                cycle_number="P2",
                custom_fields={"antibiotic": "+Kan50"},
            )
            out_xlsx = os.path.join(tmpdir, "report_with_tubes.xlsx")
            rep.to_excel(out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                self.assertIn("Lab_Report", wb.sheetnames)
                self.assertIn("Tube_Inventory", wb.sheetnames)
                ws = wb["Tube_Inventory"]
                self.assertEqual(ws.cell(row=4, column=2).data_type, "s")
                self.assertEqual(ws.cell(row=4, column=2).value, "-80C_Glycerol")
                self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
                self.assertEqual(ws.page_setup.fitToWidth, 1)
            finally:
                wb.close()

    def test_batch_import_error_guards(self) -> None:
        with self.assertRaises(ValueError):
            batch_import_tubes_from_excel("bad\npath.xlsx")
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(FileNotFoundError):
                batch_import_tubes_from_excel(os.path.join(tmpdir, "missing.xlsx"))
            with self.assertRaises(FileNotFoundError):
                batch_import_directory_of_excel_sheets(os.path.join(tmpdir, "missing_dir"))
            with self.assertRaises(ValueError):
                generate_mass_box_logging_sheets([], tmpdir, mode="invalid_mode")

    def test_box_sheet_aps_percent_wv_and_tbe_x_fold_formulas(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "reagent_formulas.xlsx")
            tubes = [
                TubeRecord(tube_id="T1", sample_name="APS", slot="A1", volume_ul=10_000.0, volume_unit="mL", concentration_value=10.0, concentration_unit="% w/v"),
                TubeRecord(tube_id="T2", sample_name="10X TBE", slot="A2", volume_ul=2_000_000.0, volume_unit="L", concentration_value=10.0, concentration_unit="X", tube_type="2 L bottle"),
            ]
            generate_box_logging_sheet(output_path=out_xlsx, existing_tubes=tubes)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                ng_col = headers.index("Est. Amount (ng)") + 1
                work_col = headers.index("Est. 1X Working Vol (mL)") + 1
                self.assertIn("\"% w/v\"", str(ws.cell(row=5, column=ng_col).value))
                self.assertIn("\"X\"", str(ws.cell(row=6, column=work_col).value))
                self.assertEqual(ws.cell(row=6, column=headers.index("Vol Unit") + 1).value, "L")
                self.assertEqual(ws.cell(row=6, column=headers.index("Volume") + 1).value, 2.0)
            finally:
                wb.close()

    def test_box_sheet_conditional_formatting_rules_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "cf_rules.xlsx")
            generate_box_logging_sheet(output_path=out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                self.assertGreaterEqual(sum(len(cf.rules) for cf in ws.conditional_formatting), 3)
            finally:
                wb.close()

    def test_import_directory_conflict_policies_skip_and_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            spec = FreezerBoxSpec.from_slot_count("Box1", "Freezer 1", box_id="b1")
            t1 = TubeRecord(tube_id="T1", sample_name="Original", box_id="b1", slot="A1", volume_ul=50.0)
            generate_box_logging_sheet(
                output_path=os.path.join(tmpdir, "box1.xlsx"),
                box_spec=spec,
                existing_tubes=[TubeRecord(tube_id="T1", sample_name="Updated", box_id="b1", slot="A1", volume_ul=90.0)],
            )
            inv = TubeInventory(boxes=(spec,), tubes=(t1,))
            res_skip = batch_import_directory_of_excel_sheets(tmpdir, existing_inventory=inv, conflict_policy="skip")
            self.assertEqual(res_skip["stats"]["skipped"], 1)
            self.assertEqual(res_skip["inventory"].get_tube("T1").sample_name, "Original")

            with self.assertRaises(ValueError):
                batch_import_directory_of_excel_sheets(tmpdir, existing_inventory=inv, conflict_policy="error")

    def test_general_reagents_custom_columns_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "gen_custom.xlsx")
            t = TubeRecord(
                tube_id="R-99",
                sample_name="10X PBS",
                sample_type="Buffer",
                volume_ul=4_000_000.0,
                volume_unit="L",
                concentration_value=10.0,
                concentration_unit="X",
                custom_fields={"Sterile Filtered": "0.22 um"},  # type: ignore[arg-type]
            )
            generate_general_reagents_sheet(output_path=out_xlsx, existing_reagents=[t])
            parsed = batch_import_tubes_from_excel(out_xlsx)
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0].custom_fields_dict()["Sterile Filtered"], "0.22 um")

    def test_export_empty_tube_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "empty.xlsx")
            export_tube_inventory_to_excel(TubeInventory(), out_xlsx)
            self.assertEqual(batch_import_tubes_from_excel(out_xlsx), [])

    def test_lab_report_from_legacy_json_without_tubes_key(self) -> None:
        rep = LabReport.from_json('{"title": "Legacy", "records": []}')
        self.assertEqual(rep.title, "Legacy")
        self.assertEqual(rep.tubes, [])

    def test_lab_report_tube_log_record_nullable_fields(self) -> None:
        rep = LabReport()
        rec = rep.record_tube(sample_name="MinimalTube")
        self.assertEqual(rec.sample_name, "MinimalTube")
        self.assertIsNone(rec.cycle_number)
        self.assertEqual(rec.custom_fields, ())

    def test_box_sheet_pre_existing_custom_fields_render_as_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "existing_cf.xlsx")
            t = TubeRecord(
                tube_id="T1",
                sample_name="PrimerA",
                slot="A1",
                custom_fields={"Tm_C": 62.5, "Purification": "HPLC"},  # type: ignore[arg-type]
            )
            generate_box_logging_sheet(output_path=out_xlsx, existing_tubes=[t])
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertIn("Tm_C", headers)
                self.assertIn("Purification", headers)
            finally:
                wb.close()

    def test_per_box_mass_generation_without_general_reagents_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            specs = [FreezerBoxSpec.from_slot_count("OnlyBox", "Freezer 1", color_tag="purple")]
            res = generate_mass_box_logging_sheets(
                specs,
                tmpdir,
                mode="per_box",
                include_general_reagents_folder=False,
            )
            self.assertIsNone(res["general_reagents_path"])
            self.assertEqual(len(res["files"]), 1)

    def test_box_log_sheet_header_contains_cycle_and_sequence_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "hdrs.xlsx")
            generate_box_logging_sheet(output_path=out_xlsx, include_sequence_column=True)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertIn("Cycle / Round #", headers)
                self.assertIn("Optional Inline Sequence (DNA/RNA/AA)", headers)
                self.assertIn("Buffer / Composition", headers)
            finally:
                wb.close()

    def test_box_sheet_auto_discovers_default_registry_db_and_trims_mw_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg_db = os.path.join(tmpdir, ".biolabcalc_data", "lab_registry.sqlite3")
            os.makedirs(os.path.dirname(reg_db), exist_ok=True)
            reg = LabResourceRegistry(reg_db)
            saved_seq = reg.upsert_sequence(
                SequenceEntry(
                    name="Synth_Target_01",
                    biomolecule_type="Aptamer (RNA)",
                    length_nt=24,
                    mw_da=8000.0,
                )
            )
            self.assertIsNotNone(saved_seq.mw_da)

            out_xlsx = os.path.join(tmpdir, "auto_db_box.xlsx")
            reag_xlsx = os.path.join(tmpdir, "auto_db_reagents.xlsx")
            with mock.patch.dict(os.environ, {"BIOLABCALC_REGISTRY_DB": reg_db}):
                generate_box_logging_sheet(
                    output_path=out_xlsx,
                    existing_tubes=[
                        TubeRecord(
                            tube_id="T1",
                            sample_name="Synth_Target_01 ",
                            sample_type="Aptamer (RNA)",
                            slot="A1",
                        )
                    ],
                    registry_db_path=None,
                )
                generate_general_reagents_sheet(
                    output_path=reag_xlsx,
                    registry_db_path=None,
                )
                parsed = batch_import_tubes_from_excel(out_xlsx, registry_db_path=None)

            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                cat_ws = wb["Sequence_Resource_Catalog"]
                cat_names = [
                    (cat_ws.cell(row=r, column=1).value, cat_ws.cell(row=r, column=9).value)
                    for r in range(5, cat_ws.max_row + 1)
                ]
                matching_rows = [mw for name, mw in cat_names if name == "Synth_Target_01"]
                self.assertEqual(len(matching_rows), 1)
                self.assertAlmostEqual(float(matching_rows[0]), float(saved_seq.mw_da), places=2)

                log_ws = wb["Box_Log_Sheet"]
                headers = [log_ws.cell(row=4, column=c).value for c in range(1, log_ws.max_column + 1)]
                seq_col = headers.index("Optional Inline Sequence (DNA/RNA/AA)") + 1
                mw_src_col = headers.index("MW Source") + 1
                eff_mw_col = headers.index("Effective MW (Da)") + 1
                seq_formula = str(log_ws.cell(row=5, column=seq_col).value)
                mw_src_formula = str(log_ws.cell(row=5, column=mw_src_col).value)
                eff_mw_formula = str(log_ws.cell(row=5, column=eff_mw_col).value)
                self.assertIn("$G$5:$G$", seq_formula)
                self.assertIn("MATCH(TRIM(", seq_formula)
                self.assertIn("ISTEXT(IFERROR(", seq_formula)
                self.assertIn("MATCH(TRIM(", mw_src_formula)
                self.assertIn("N(IFERROR(", mw_src_formula)
                self.assertIn(")>0", mw_src_formula)
                self.assertIn("MATCH(TRIM(", eff_mw_formula)
                self.assertIn("N(IFERROR(", eff_mw_formula)
                self.assertIn(")>0", eff_mw_formula)
            finally:
                wb.close()

            wb_reag = openpyxl.load_workbook(reag_xlsx, data_only=False)
            try:
                reag_cat_ws = wb_reag["Sequence_Resource_Catalog"]
                reag_cat_names = [
                    reag_cat_ws.cell(row=r, column=1).value
                    for r in range(5, reag_cat_ws.max_row + 1)
                ]
                self.assertIn("Synth_Target_01", reag_cat_names)
                reag_ws = wb_reag["General_Reagents_Log"]
                reag_headers = [reag_ws.cell(row=4, column=c).value for c in range(1, reag_ws.max_column + 1)]
                reag_eff_col = reag_headers.index("Effective MW (Da)") + 1
                reag_eff_formula = str(reag_ws.cell(row=5, column=reag_eff_col).value)
                self.assertIn("MATCH(TRIM(", reag_eff_formula)
                self.assertIn("N(IFERROR(", reag_eff_formula)
                self.assertIn(")>0", reag_eff_formula)
            finally:
                wb_reag.close()

            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0].sample_name, "Synth_Target_01")
            self.assertAlmostEqual(float(parsed[0].effective_mw_da), float(saved_seq.mw_da), places=2)

    def test_thermofisher_legacy_mw_and_a260_concentration_excel_formulas(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xlsx = os.path.join(tmpdir, "thermo_legacy_box.xlsx")
            tubes = [
                TubeRecord(
                    tube_id="T_RNA",
                    sample_name="Synth_RNA_24",
                    sample_type="Aptamer (RNA)",
                    slot="A1",
                    length_bp=24,
                    volume_ul=500.0,
                    concentration_value=8.0,
                    concentration_unit="uM",
                ),
                TubeRecord(
                    tube_id="T_A260",
                    sample_name="Synth_DNA_100",
                    sample_type="dsDNA",
                    slot="A2",
                    length_bp=100,
                    volume_ul=100.0,
                    concentration_value=2.0,
                    concentration_unit="A260",
                ),
            ]
            # Validate Python-side ThermoFisher length MW & A260 conversion helpers
            self.assertAlmostEqual(tubes[0].calculate_effective_mw_da("thermofisher_legacy"), (24 * 320.5) + 159.0, places=2)
            self.assertAlmostEqual(tubes[1].calculate_effective_mw_da("thermofisher_legacy"), (100 * 607.4) + 157.9, places=2)
            self.assertAlmostEqual(tubes[1].estimated_conc_ng_ul, 100.0, places=2)

            generate_box_logging_sheet(
                output_path=out_xlsx,
                existing_tubes=tubes,
                calc_method="thermofisher_legacy",
            )
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            try:
                log_ws = wb["Box_Log_Sheet"]
                headers = [log_ws.cell(row=4, column=c).value for c in range(1, log_ws.max_column + 1)]
                self.assertIn("Est. Conc (ng/uL)", headers)
                eff_mw_col = headers.index("Effective MW (Da)") + 1
                est_conc_col = headers.index("Est. Conc (ng/uL)") + 1
                eff_mw_formula = str(log_ws.cell(row=5, column=eff_mw_col).value)
                est_conc_formula = str(log_ws.cell(row=5, column=est_conc_col).value)
                self.assertIn("320.5)+159", eff_mw_formula)
                self.assertIn("607.4)+157.9", eff_mw_formula)
                self.assertIn("\"A260\"", est_conc_formula)
                meta_ws = wb["_BioLabCalc_Meta"]
                meta_map = {
                    meta_ws.cell(row=r, column=1).value: meta_ws.cell(row=r, column=2).value
                    for r in range(2, meta_ws.max_row + 1)
                }
                self.assertEqual(meta_map.get("calc_method"), "thermofisher_legacy")
            finally:
                wb.close()

    def test_tube_nmol_and_excel_autofill_status_cycle_fractions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            t_nmol = TubeRecord(
                tube_id="T_NMOL",
                sample_name="Synth_Control_R5 Elution",
                sample_type="Aptamer (RNA)",
                mw_da=8000.0,
                volume_ul=500.0,
                concentration_value=8.0,
                concentration_unit="uM",
            )
            self.assertAlmostEqual(float(t_nmol.total_amount_pmol), 4000.0, places=3)
            self.assertAlmostEqual(float(t_nmol.total_amount_nmol), 4.0, places=4)
            self.assertAlmostEqual(float(t_nmol.calculate_total_amount_nmol("thermofisher_legacy")), 4.0, places=4)

            box_xlsx = os.path.join(tmpdir, "autofill_box.xlsx")
            generate_box_logging_sheet(output_path=box_xlsx, existing_tubes=[t_nmol])
            wb = openpyxl.load_workbook(box_xlsx, data_only=False)
            try:
                ws = wb["Box_Log_Sheet"]
                headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
                self.assertIn("Est. Moles (nmol)", headers)
                status_col = headers.index("Status") + 1
                type_col = headers.index("Sample Type") + 1
                cyc_col = headers.index("Cycle / Round #") + 1
                nmol_col = headers.index("Est. Moles (nmol)") + 1
                comp_col = headers.index("Buffer / Composition") + 1
                name_col = headers.index("Sample / Reagent Name") + 1
                vol_col = headers.index("Volume") + 1

                # Row 5 (active tube without explicit status/cycle/composition) & Row 6 (empty slot) get dynamic formulas
                row5_status = str(ws.cell(row=5, column=status_col).value)
                row6_status = str(ws.cell(row=6, column=status_col).value)
                row5_cyc = str(ws.cell(row=5, column=cyc_col).value)
                row6_type = str(ws.cell(row=6, column=type_col).value)
                row5_nmol = str(ws.cell(row=5, column=nmol_col).value)
                row5_comp = str(ws.cell(row=5, column=comp_col).value)
                self.assertTrue(row5_status.startswith("=IF("))
                self.assertIn("Low Vol", row5_status)
                self.assertIn("Expired", row6_status)
                self.assertIn("Elution", row5_cyc)
                self.assertIn("Flow-Through", row5_cyc)
                self.assertTrue(row6_type.startswith("=IF("))
                self.assertIn("/1000", row5_nmol)
                self.assertIn("ISTEXT(IFERROR(", row5_comp)

                # Simulate user typing purification fraction sample names in empty slots
                ws.cell(row=6, column=name_col, value="R5 Elution")
                ws.cell(row=6, column=vol_col, value=120)
                ws.cell(row=7, column=name_col, value="Round 7 Flow Through")
                ws.cell(row=7, column=vol_col, value=300)
                wb.save(box_xlsx)
            finally:
                wb.close()

            imported = batch_import_tubes_from_excel(box_xlsx)
            by_name = {t.sample_name: t for t in imported}
            self.assertIn("R5 Elution", by_name)
            self.assertEqual(by_name["R5 Elution"].cycle_number, "R5 Elution")
            self.assertEqual(by_name["R5 Elution"].custom_fields_dict().get("fraction_point"), "Elution")
            self.assertIn("Round 7 Flow Through", by_name)
            self.assertEqual(by_name["Round 7 Flow Through"].cycle_number, "R7 Flow-Through")
            self.assertEqual(by_name["Round 7 Flow Through"].custom_fields_dict().get("fraction_point"), "Flow-Through")

            master_xlsx = os.path.join(tmpdir, "master_nmol.xlsx")
            export_tube_inventory_to_excel([t_nmol], master_xlsx)
            wb_m = openpyxl.load_workbook(master_xlsx, data_only=False)
            try:
                m_ws = wb_m["Master_Tube_Log"]
                m_headers = [m_ws.cell(row=3, column=c).value for c in range(1, m_ws.max_column + 1)]
                self.assertIn("Est. Moles (pmol)", m_headers)
                self.assertIn("Est. Moles (nmol)", m_headers)
                self.assertAlmostEqual(float(m_ws.cell(row=4, column=m_headers.index("Est. Moles (nmol)") + 1).value), 4.0, places=4)
            finally:
                wb_m.close()


if __name__ == "__main__":
    unittest.main()
