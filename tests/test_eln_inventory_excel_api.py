"""Sprint 3 unit & API tests for expanded ELN InventoryService, SQLite persistence, and binary Excel REST API."""

from __future__ import annotations

import os
import tempfile
import unittest

import biolabcalc  # noqa: F401 - ensures Windows mimetypes guard runs before openpyxl

try:
    import openpyxl
except ImportError:
    openpyxl = None

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import Box, InventoryService, Tube, get_inventory_service
from biolabcalc.eln.storage.sqlite_store import SQLiteStore, get_sqlite_store, reset_sqlite_store


RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}
ALUMNI_HDR = {"Authorization": "Bearer token-alumni-readonly"}
STUDENT_HDR = {"Authorization": "Bearer token-rotation-student"}


class TestELNInventoryExcelAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("BIOLABCALC_HOME")
        os.environ["BIOLABCALC_HOME"] = self._tmpdir.name
        reset_sqlite_store()
        get_inventory_service().clear_for_testing()
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        try:
            get_inventory_service().clear_for_testing()
        except Exception:
            pass
        try:
            get_sqlite_store().close()
        except Exception:
            pass
        reset_sqlite_store()
        if self._old_home is not None:
            os.environ["BIOLABCALC_HOME"] = self._old_home
        else:
            os.environ.pop("BIOLABCALC_HOME", None)
        self._tmpdir.cleanup()

    def test_backward_compatible_box_and_tube_deserialization(self) -> None:
        legacy_box = Box.from_dict(
            {
                "box_id": "B-OLD",
                "rack_id": "RACK-A",
                "name": "Legacy Plasmids",
                "box_type": "9x9",
                "row_count": 9,
                "col_count": 9,
                "temperature_target": "-80C",
            }
        )
        self.assertEqual(legacy_box.box_label, "Legacy Plasmids")
        self.assertEqual(legacy_box.color_tag, "blue")

        legacy_tube = Tube.from_dict(
            {
                "tube_id": "T-OLD",
                "barcode": "BC-1",
                "sample_name": "pET28",
                "box_id": "B-OLD",
                "slot": "A1",
                "volume_ul": 40.0,
            }
        )
        self.assertEqual(legacy_tube.volume_unit, "uL")
        self.assertEqual(legacy_tube.custom_fields, {})
        self.assertEqual(legacy_tube.alt_names, [])

    def test_sqlite_persistence_across_restart_preserves_rich_fields(self) -> None:
        db_path = os.path.join(self._tmpdir.name, "persist.sqlite3")
        store1 = SQLiteStore(db_path=db_path)
        try:
            svc1 = InventoryService(store=store1)
            box = svc1.create_box("RACK-A", "SELEX Box", color_tag="pink", box_label="Plasmid Pink")
            tube = svc1.place_tube(
                box_id=box.box_id,
                slot="B3",
                sample_name="Aptamer_Lead",
                volume_ul=75.0,
                sample_type="Aptamer (RNA)",
                alt_names=["FN58", "GluK2_Binder"],
                sequence="GGGAGGCUUCGAU",
                cycle_number="R5",
                composition_summary="20 mM HEPES pH 7.4",
                custom_fields={"target": "GluK2", "kd_nm": 14.2},
            )
        finally:
            store1.close()

        store2 = SQLiteStore(db_path=db_path)
        try:
            svc2 = InventoryService(store=store2)
            loaded_tube = svc2.get_tube(tube.tube_id)
            self.assertIsNotNone(loaded_tube)
            self.assertEqual(loaded_tube.cycle_number, "R5")
            self.assertEqual(loaded_tube.alt_names, ["FN58", "GluK2_Binder"])
            self.assertEqual(loaded_tube.custom_fields["target"], "GluK2")
            grid = svc2.get_box_grid(box.box_id)
            self.assertEqual(grid["color_tag"], "pink")
            self.assertEqual(grid["box_label"], "Plasmid Pink")
        finally:
            store2.close()

    def test_create_box_and_general_reagents_container_via_api(self) -> None:
        res_pink = self.client.post(
            "/api/inventory/boxes",
            payload={
                "rack_id": "RACK-A",
                "name": "Plasmid Archive",
                "box_label": "Freezer2 Plasmids",
                "color_tag": "pink",
                "box_type": "9x9",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_pink["status_code"], 200)
        self.assertEqual(res_pink["json"]["box"]["color_tag"], "pink")

        res_gen = self.client.post(
            "/api/inventory/boxes",
            payload={
                "rack_id": "RACK-A",
                "name": "4C Gel Reagents",
                "box_type": "general_reagents",
                "color_tag": "teal",
                "temperature_target": "4C",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_gen["status_code"], 200)
        gen_box_id = res_gen["json"]["box"]["box_id"]

        # Non-grid bottle slot works for general_reagents container
        res_bottle = self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": gen_box_id,
                "slot": "Shelf-1-Bottle-A",
                "sample_name": "10% APS",
                "volume": 50.0,
                "volume_unit": "mL",
                "sample_type": "Reagent",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_bottle["status_code"], 200)
        t_aps = res_bottle["json"]["tube"]
        self.assertAlmostEqual(t_aps["volume_ul"], 50_000.0)
        self.assertAlmostEqual(t_aps["concentration_value"], 10.0)
        self.assertEqual(t_aps["concentration_unit"], "% w/v")
        self.assertAlmostEqual(t_aps["mw_da"], 228.20, places=2)

    def test_place_aliquots_and_search_by_alias_cycle_custom_fields_and_sequence(self) -> None:
        res_aliq = self.client.post(
            "/api/inventory/tubes/aliquots",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slots": ["B1", "B2", "B3"],
                "sample_name": "SELEX_Aptamer",
                "volume_each_ul": 25.0,
                "sample_type": "Aptamer (RNA)",
                "alt_names": ["FN58", "R8_Lead"],
                "cycle_number": "R8",
                "sequence": "GGGAGGCUUCGAU",
                "composition_summary": "20 mM HEPES + 150 mM NaCl",
                "custom_fields": {"target": "GluK2", "assay": "SPR"},
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_aliq["status_code"], 200)
        self.assertEqual(res_aliq["json"]["count"], 3)

        # Search by alias
        by_alias = self.client.get("/api/inventory/tubes?q=FN58")
        self.assertEqual(by_alias["status_code"], 200)
        self.assertEqual(by_alias["json"]["count"], 3)

        # Search by cycle_number
        by_cycle = self.client.get("/api/inventory/tubes?cycle_number=R8")
        self.assertEqual(by_cycle["json"]["count"], 3)

        # Search by custom field value
        by_cf = self.client.get("/api/inventory/tubes?q=SPR")
        self.assertEqual(by_cf["json"]["count"], 3)

        # Search by sequence substring
        by_seq = self.client.get("/api/inventory/tubes?seq_query=GCUUCG")
        self.assertEqual(by_seq["json"]["count"], 3)

        # Search via /api/v1 alias
        v1_res = self.client.get("/api/v1/inventory/tubes?q=HEPES")
        self.assertEqual(v1_res["status_code"], 200)
        self.assertEqual(v1_res["json"]["count"], 3)

    def test_update_patch_consume_and_delete_tube_lifecycle(self) -> None:
        placed = self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "C1",
                "sample_name": "pUC19_Stock",
                "volume_ul": 20.0,
                "cycle_number": "P1",
            },
            headers=RESEARCHER_HDR,
        )
        tid = placed["json"]["tube"]["tube_id"]

        patched = self.client.request(
            "PATCH",
            f"/api/inventory/tubes/{tid}",
            payload={"cycle_number": "P2", "custom_fields": {"host": "DH5a"}},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(patched["status_code"], 200)
        self.assertEqual(patched["json"]["tube"]["cycle_number"], "P2")
        self.assertEqual(patched["json"]["tube"]["custom_fields"]["host"], "DH5a")

        consumed = self.client.post(
            f"/api/inventory/tubes/{tid}/consume",
            payload={"volume_ul": 18.0, "increment_freeze_thaw": True},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(consumed["status_code"], 200)
        self.assertAlmostEqual(consumed["json"]["tube"]["volume_ul"], 2.0)
        self.assertEqual(consumed["json"]["tube"]["freeze_thaw_cycles"], 1)
        self.assertEqual(consumed["json"]["tube"]["status"], "Low Vol")

        deleted = self.client.request("DELETE", f"/api/inventory/tubes/{tid}", headers=RESEARCHER_HDR)
        self.assertEqual(deleted["status_code"], 200)
        self.assertTrue(deleted["json"]["deleted"])
        self.assertIsNone(get_inventory_service().get_tube(tid))

    def test_consume_negative_or_missing_tube_errors(self) -> None:
        neg = self.client.post(
            "/api/inventory/tubes/TUBE-T7RNAP-001/consume",
            payload={"volume_ul": -5.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(neg["status_code"], 400)

        missing = self.client.post(
            "/api/inventory/tubes/NO-SUCH-TUBE/consume",
            payload={"volume_ul": 5.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(missing["status_code"], 404)

    def test_rbac_enforcement_on_mutating_inventory_endpoints(self) -> None:
        # Guest & Alumni rejected on place
        for hdr in ({}, ALUMNI_HDR):
            r = self.client.post(
                "/api/inventory/tubes",
                payload={"box_id": "BOX-T7RNAP-01", "slot": "D1", "sample_name": "X", "volume_ul": 10},
                headers=hdr,
            )
            self.assertEqual(r["status_code"], 403)

        # Rotation student has PERM_INVENTORY_PLACE, lacks PERM_INVENTORY_MOVE (consume/delete)
        r_consume = self.client.post(
            "/api/inventory/tubes/TUBE-T7RNAP-001/consume",
            payload={"volume_ul": 5.0},
            headers=STUDENT_HDR,
        )
        self.assertEqual(r_consume["status_code"], 403)

        r_del = self.client.request("DELETE", "/api/inventory/tubes/TUBE-T7RNAP-001", headers=STUDENT_HDR)
        self.assertEqual(r_del["status_code"], 403)

    def test_import_csv_route_parses_shorthand_and_custom_columns(self) -> None:
        csv_text = (
            "sample_name,slot,volume,volume_unit,cycle_number,Target\n"
            "0.5 M EDTA pH 8.0,E1,100,mL,Batch2,Chelator\n"
            "6X DNA Loading Dye,E2,10,mL,Batch3,Agarose\n"
        )
        res = self.client.post(
            "/api/inventory/import/csv",
            payload={"csv_text": csv_text, "box_id": "BOX-T7RNAP-01"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res["status_code"], 200)
        self.assertEqual(res["json"]["import_stats"]["inserted"], 2)

        edta = self.client.get("/api/inventory/tubes?q=Chelator")
        self.assertEqual(edta["json"]["count"], 1)
        self.assertAlmostEqual(edta["json"]["tubes"][0]["concentration_value"], 0.5)
        self.assertEqual(edta["json"]["tubes"][0]["concentration_unit"], "M")

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_binary_export_master_inventory_excel(self) -> None:
        res = self.client.get("/api/inventory/export/excel")
        self.assertEqual(res["status_code"], 200)
        self.assertTrue(res["body"].startswith(b"PK\x03\x04"))
        self.assertIn("spreadsheetml", res["headers"].get("content-type", ""))
        self.assertIn("attachment", res["headers"].get("content-disposition", ""))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_binary_export_single_box_and_template_excel(self) -> None:
        res_pop = self.client.get("/api/inventory/boxes/BOX-T7RNAP-01/export/excel")
        self.assertEqual(res_pop["status_code"], 200)
        self.assertTrue(res_pop["body"].startswith(b"PK\x03\x04"))

        res_tpl = self.client.get("/api/inventory/boxes/BOX-T7RNAP-01/template/excel?include_seq=false")
        self.assertEqual(res_tpl["status_code"], 200)
        self.assertTrue(res_tpl["body"].startswith(b"PK\x03\x04"))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_binary_export_general_reagents_excel(self) -> None:
        self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "F1",
                "sample_name": "10X TBE",
                "sample_type": "Buffer",
                "volume": 2.0,
                "volume_unit": "L",
            },
            headers=RESEARCHER_HDR,
        )
        res = self.client.get("/api/inventory/export/general-reagents/excel")
        self.assertEqual(res["status_code"], 200)
        self.assertTrue(res["body"].startswith(b"PK\x03\x04"))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_binary_export_mass_boxes_excel(self) -> None:
        res = self.client.post(
            "/api/inventory/export/mass-boxes",
            payload={"box_ids": ["BOX-T7RNAP-01"], "include_sequence_column": True},
        )
        self.assertEqual(res["status_code"], 200)
        self.assertTrue(res["body"].startswith(b"PK\x03\x04"))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_import_tubes_excel_bytes_roundtrip(self) -> None:
        svc = get_inventory_service()
        raw_xlsx = svc.export_box_logging_sheet_bytes("BOX-T7RNAP-01")
        stats = svc.import_tubes_excel_bytes(raw_xlsx, conflict_policy="upsert")
        self.assertGreaterEqual(stats["updated"], 1)

    def test_move_tube_updates_coordinates_and_audit_trail(self) -> None:
        res_box = self.client.post(
            "/api/inventory/boxes",
            payload={"rack_id": "RACK-A", "name": "Dest Box", "color_tag": "green"},
            headers=RESEARCHER_HDR,
        )
        dest_id = res_box["json"]["box"]["box_id"]
        res_move = self.client.post(
            "/api/inventory/tubes/TUBE-T7RNAP-001/move",
            payload={"target_box_id": dest_id, "target_slot": "D5", "reason": "Reorganizing"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_move["status_code"], 200)
        self.assertEqual(res_move["json"]["move_result"]["to_slot"], "D5")

    def test_resolve_lineage_and_box_grid_metadata(self) -> None:
        lin = self.client.get("/api/inventory/tubes/TUBE-T7RNAP-001/lineage")
        self.assertEqual(lin["status_code"], 200)
        self.assertIn("T7RNAP", lin["json"]["lineage"]["tube"]["sample_name"])

        grid = self.client.get("/api/inventory/boxes/BOX-T7RNAP-01/grid")
        self.assertEqual(grid["status_code"], 200)
        self.assertEqual(grid["json"]["box_grid"]["color_tag"], "blue")
        self.assertEqual(grid["json"]["box_grid"]["occupied_count"], 1)

    def test_import_csv_conflict_policies_skip_and_error(self) -> None:
        csv_text = "sample_name,slot,volume_ul\nOverrideName,A1,50\n"
        r_skip = self.client.post(
            "/api/inventory/import/csv",
            payload={"csv_text": csv_text, "box_id": "BOX-T7RNAP-01", "conflict_policy": "skip"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_skip["status_code"], 200)
        self.assertEqual(r_skip["json"]["import_stats"]["skipped"], 1)

        r_err = self.client.post(
            "/api/inventory/import/csv",
            payload={"csv_text": csv_text, "box_id": "BOX-T7RNAP-01", "conflict_policy": "error"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_err["status_code"], 400)

    def test_export_missing_box_returns_404(self) -> None:
        r = self.client.get("/api/inventory/boxes/MISSING-BOX/export/excel")
        self.assertEqual(r["status_code"], 404)

    def test_search_tubes_by_status_and_sample_type(self) -> None:
        self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "G1",
                "sample_name": "ZeroStock",
                "sample_type": "Protein",
                "volume_ul": 0.0,
            },
            headers=RESEARCHER_HDR,
        )
        res = self.client.get("/api/inventory/tubes?sample_type=Protein&status=Depleted")
        self.assertEqual(res["status_code"], 200)
        self.assertEqual(res["json"]["count"], 1)

    def test_spatial_hierarchy_and_box_metadata(self) -> None:
        res = self.client.get("/api/inventory/hierarchy")
        self.assertEqual(res["status_code"], 200)
        self.assertGreaterEqual(len(res["json"]["hierarchy"]), 1)

    def test_place_tube_lowercase_and_micro_volume_units(self) -> None:
        r_ml = self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "H1",
                "sample_name": "LowercaseMlBuffer",
                "volume": 1.5,
                "volume_unit": "ml",
                "buffer_or_solvent": "PBS pH 7.4",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_ml["status_code"], 200)
        tube = r_ml["json"]["tube"]
        self.assertAlmostEqual(tube["volume_ul"], 1500.0)
        self.assertEqual(tube["volume_unit"], "mL")
        self.assertEqual(tube["composition_summary"], "PBS pH 7.4")

        r_ul = self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "H2",
                "sample_name": "MicroUnitSample",
                "volume": 25.0,
                "volume_unit": "µL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_ul["status_code"], 200)
        self.assertEqual(r_ul["json"]["tube"]["volume_unit"], "uL")
        self.assertAlmostEqual(r_ul["json"]["tube"]["volume_ul"], 25.0)

        by_buf = self.client.get("/api/inventory/tubes?q=PBS")
        self.assertEqual(by_buf["status_code"], 200)
        self.assertGreaterEqual(by_buf["json"]["count"], 1)

    def test_place_aliquots_rejects_string_slots(self) -> None:
        r = self.client.post(
            "/api/inventory/tubes/aliquots",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slots": "A1",
                "sample_name": "BadSlots",
                "volume_each_ul": 10.0,
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r["status_code"], 400)

    def test_consume_volume_handles_none_volume_safely(self) -> None:
        from biolabcalc.eln.services.inventory_service import get_inventory_service

        svc = get_inventory_service()
        placed = svc.place_tube("BOX-T7RNAP-01", "H3", "NullVolSample", volume_ul=10.0)
        svc._tubes[placed.tube_id].volume_ul = None
        consumed = svc.consume_volume(placed.tube_id, 5.0)
        self.assertEqual(consumed.volume_ul, 0.0)
        self.assertEqual(consumed.status, "Depleted")

    def test_eln_half_box_and_tray_creation_slot_validation_and_missing_404s(self) -> None:
        hier = self.client.get("/api/inventory/hierarchy")["json"]["hierarchy"]
        rack_id = hier[0]["units"][0]["racks"][0]["rack_id"]

        r_half = self.client.post(
            "/api/inventory/boxes",
            payload={"rack_id": rack_id, "name": "Half Box 1", "box_type": "half_box"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_half["status_code"], 200)
        hb = r_half["json"]["box"]
        self.assertEqual((hb["box_type"], hb["row_count"], hb["col_count"]), ("5x9", 5, 9))

        ok_slot = self.client.post(
            "/api/inventory/tubes",
            payload={"box_id": hb["box_id"], "slot": "E9", "sample_name": "HalfEnd", "volume_ul": 20.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(ok_slot["status_code"], 200)
        bad_slot = self.client.post(
            "/api/inventory/tubes",
            payload={"box_id": hb["box_id"], "slot": "F1", "sample_name": "OutOfHalf", "volume_ul": 20.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(bad_slot["status_code"], 400)

        r_tray = self.client.post(
            "/api/inventory/boxes",
            payload={"rack_id": rack_id, "name": "PCR Tray 96", "box_type": "96-well"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_tray["status_code"], 200)
        tr = r_tray["json"]["box"]
        self.assertEqual((tr["box_type"], tr["row_count"], tr["col_count"]), ("8x12", 8, 12))
        ok_tray_slot = self.client.post(
            "/api/inventory/tubes",
            payload={"box_id": tr["box_id"], "slot": "H12", "sample_name": "TrayCorner", "volume_ul": 15.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(ok_tray_slot["status_code"], 200)
        bad_tray_slot = self.client.post(
            "/api/inventory/tubes",
            payload={"box_id": tr["box_id"], "slot": "H13", "sample_name": "TrayOOB", "volume_ul": 15.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(bad_tray_slot["status_code"], 400)

        # Missing-ID 404 consistency & strict base64 rejection
        self.assertEqual(self.client.get("/api/v1/purchases/PO-MISSING")["status_code"], 404)
        self.assertEqual(self.client.get("/api/v1/in-vivo/experiments/EXP-MISSING")["status_code"], 404)
        self.assertEqual(self.client.get("/api/v1/reports/progress/REP-MISSING")["status_code"], 404)
        bad_b64 = self.client.post(
            "/api/files/upload",
            payload={"filename": "bad.bin", "content_b64": "not!valid!b64"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(bad_b64["status_code"], 400)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_excel_import_updates_eln_database_and_linked_t7_rnap_search(self) -> None:
        import base64
        import io

        # Export BOX-T7RNAP-01 sheet, edit existing A1 tube + log a new tube in B3, upload via /import/excel
        resp_dl = self.client.get("/api/inventory/boxes/BOX-T7RNAP-01/export/excel")
        self.assertEqual(resp_dl["status_code"], 200)
        wb = openpyxl.load_workbook(io.BytesIO(resp_dl["body"]))
        try:
            ws = wb["Box_Log_Sheet"]
            headers = {
                str(ws.cell(row=4, column=c).value or "").strip().lower(): c
                for c in range(1, ws.max_column + 1)
            }
            slot_col = headers["slot"]
            name_col = headers["sample / reagent name"]
            type_col = headers["sample type"]
            vol_col = headers["volume"]
            seq_col = next(c for h, c in headers.items() if "inline sequence" in h)
            notes_col = headers["notes"]

            for r in range(5, ws.max_row + 1):
                slot_val = str(ws.cell(row=r, column=slot_col).value or "").strip().upper()
                if slot_val == "A1":
                    ws.cell(row=r, column=vol_col, value=777.0)
                    ws.cell(row=r, column=notes_col, value="Updated volume from edited Excel sheet")
                elif slot_val == "B3":
                    ws.cell(row=r, column=type_col, value="Plasmid")
                    ws.cell(row=r, column=name_col, value="Unknown Plasmid Construct")
                    ws.cell(row=r, column=vol_col, value=42.0)
                    # DNA encoding N-terminus of T7 RNAP ("MNTINIAKNDFSDIEL")
                    ws.cell(row=r, column=seq_col, value="ATGAACACGATTAACATCGCTAAGAACGACTTCTCTGACATCGAACTGGCAGCTATC")
            buf = io.BytesIO()
            wb.save(buf)
            edited_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        finally:
            wb.close()

        imp = self.client.post(
            "/api/inventory/import/excel",
            payload={"content_b64": edited_b64, "conflict_policy": "upsert"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(imp["status_code"], 200)
        stats = imp["json"]["import_stats"]
        self.assertGreaterEqual(stats["updated"], 1)
        self.assertGreaterEqual(stats["inserted"], 1)

        grid = self.client.get("/api/inventory/boxes/BOX-T7RNAP-01/grid")["json"]["box_grid"]
        slots_by_coord = {
            cell["slot"]: cell["tube"]
            for row in grid["grid"]
            for cell in row
            if cell["tube"] is not None
        }
        self.assertAlmostEqual(slots_by_coord["A1"]["volume_ul"], 777.0)
        self.assertIn("B3", slots_by_coord)

        # Search for "T7 RNA polymerase" across all ELN search endpoints
        res_tubes = self.client.get("/api/inventory/tubes?q=T7+RNA+polymerase")
        self.assertEqual(res_tubes["status_code"], 200)
        tube_names = {t["sample_name"] for t in res_tubes["json"]["tubes"]}
        self.assertIn("T7RNAP Fraction Pool Eluate", tube_names)
        self.assertIn("Unknown Plasmid Construct", tube_names)

        res_unified = self.client.get("/api/inventory/search?q=T7+RNA+polymerase")
        self.assertEqual(res_unified["status_code"], 200)
        unified_names = {r["name"] for r in res_unified["json"]["results"]}
        self.assertIn("Unknown Plasmid Construct", unified_names)

        res_global = self.client.get("/api/search?q=T7+RNA+polymerase")
        self.assertEqual(res_global["status_code"], 200)
        global_names = {t["sample_name"] for t in res_global["json"]["results"]["tubes"]}
        self.assertIn("Unknown Plasmid Construct", global_names)

    def test_eln_search_links_t7_rnap_sequences_and_proteins(self) -> None:
        r_place = self.client.post(
            "/api/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "C3",
                "sample_name": "Cryo Aliquot ORF-X",
                "sample_type": "Plasmid",
                "volume_ul": 35.0,
                "sequence": "ATGAACACGATTAACATCGCTAAGAACGACTTCTCTGACATCGAACTGGCAGCTATC",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_place["status_code"], 200)

        res_tubes = self.client.get("/api/inventory/tubes?q=T7+RNA+polymerase")
        self.assertEqual(res_tubes["status_code"], 200)
        names = {t["sample_name"] for t in res_tubes["json"]["tubes"]}
        self.assertIn("T7RNAP Fraction Pool Eluate", names)
        self.assertIn("Cryo Aliquot ORF-X", names)

        res_unified = self.client.get("/api/inventory/search?q=T7+RNA+polymerase")
        self.assertEqual(res_unified["status_code"], 200)
        self.assertIn("Cryo Aliquot ORF-X", {r["name"] for r in res_unified["json"]["results"]})

        res_global = self.client.get("/api/search?q=T7+RNA+polymerase")
        self.assertEqual(res_global["status_code"], 200)
        self.assertIn("Cryo Aliquot ORF-X", {t["sample_name"] for t in res_global["json"]["results"]["tubes"]})


if __name__ == "__main__":
    unittest.main()
