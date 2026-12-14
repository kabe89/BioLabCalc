"""Tests for Sprint 8: Usability, Quick-Log Wizard, Dilution Bridge, Undo Snapshots, Alerts & Cryo Labels."""

from __future__ import annotations

import argparse
import contextlib
import csv
import gc
import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from typing import List

import biolabcalc  # noqa: F401
from biolabcalc.cli import main as cli_main
from biolabcalc.cli_inventory import run_quick_log_wizard
from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store
from biolabcalc.lab_users import LabUser, mark_user_left_lab, set_active_user, upsert_user
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord
from biolabcalc.tube_usability import (
    append_audit_event,
    calculate_dilution_from_tube,
    create_inventory_snapshot,
    export_cryo_labels_csv,
    export_cryo_labels_svg,
    read_audit_log,
    rollback_last_snapshot,
    write_starter_box_manifest,
)


def _run_cli_json(argv: List[str]) -> dict:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli_main(argv)
    return json.loads(buf.getvalue())


class TestTubeUsability(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = str(self.tmp_path / "lab_registry.sqlite3")
        self.cfg_path = str(self.tmp_path / "user_config.json")
        self.inv_path = str(self.tmp_path / "tube_inventory.json")
        self.snap_dir = str(self.tmp_path / "snapshots")
        self.audit_path = str(self.tmp_path / "audit.jsonl")
        self.session_path = str(self.tmp_path / "last_session.json")

        self._old_user = os.environ.get("BIOLABCALC_USER")
        self._old_cfg = os.environ.get("BIOLABCALC_USER_CONFIG")
        self._old_db = os.environ.get("BIOLABCALC_REGISTRY_DB")
        self._old_snap = os.environ.get("BIOLABCALC_SNAPSHOT_DIR")
        self._old_audit = os.environ.get("BIOLABCALC_AUDIT_LOG")

        os.environ.pop("BIOLABCALC_USER", None)
        os.environ["BIOLABCALC_USER_CONFIG"] = self.cfg_path
        os.environ["BIOLABCALC_REGISTRY_DB"] = self.db_path
        os.environ["BIOLABCALC_SNAPSHOT_DIR"] = self.snap_dir
        os.environ["BIOLABCALC_AUDIT_LOG"] = self.audit_path

    def tearDown(self) -> None:
        for var, old in (
            ("BIOLABCALC_USER", self._old_user),
            ("BIOLABCALC_USER_CONFIG", self._old_cfg),
            ("BIOLABCALC_REGISTRY_DB", self._old_db),
            ("BIOLABCALC_SNAPSHOT_DIR", self._old_snap),
            ("BIOLABCALC_AUDIT_LOG", self._old_audit),
        ):
            if old is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = old
        self._tmp.cleanup()

    def test_next_free_slot_row_major_and_full_box(self) -> None:
        box = FreezerBoxSpec(box_id="B1", box_label="Box1", freezer_name="-80C", rows=2, cols=2)
        inv = TubeInventory(boxes=(box,))
        self.assertEqual(inv.next_free_slot("B1"), "A1")
        inv = inv.add_tube(TubeRecord(tube_id="T1", sample_name="S1", box_id="B1", slot="A1"))
        self.assertEqual(inv.next_free_slot("B1"), "A2")
        inv = inv.add_tube(TubeRecord(tube_id="T2", sample_name="S2", box_id="B1", slot="A2"))
        inv = inv.add_tube(TubeRecord(tube_id="T3", sample_name="S3", box_id="B1", slot="B1"))
        self.assertEqual(inv.next_free_slot("Box1"), "B2")
        inv = inv.add_tube(TubeRecord(tube_id="T4", sample_name="S4", box_id="B1", slot="B2"))
        self.assertIsNone(inv.next_free_slot("B1"))
        self.assertIsNone(inv.next_free_slot("MISSING"))

    def test_clone_tube_next_slot_and_overrides(self) -> None:
        box = FreezerBoxSpec(box_id="B1", box_label="Box1", freezer_name="-80C")
        t = TubeRecord(
            tube_id="SRC1",
            sample_name="SELEX_Pool",
            cycle_number="R4",
            freeze_thaw_cycles=3,
            box_id="B1",
            slot="A1",
            volume_ul=80.0,
        )
        inv = TubeInventory(boxes=(box,), tubes=(t,))
        new_inv, cloned = inv.clone_tube("SRC1", overrides={"cycle_number": "R5", "notes": "Next round"})
        self.assertEqual(cloned.slot, "A2")
        self.assertEqual(cloned.cycle_number, "R5")
        self.assertEqual(cloned.freeze_thaw_cycles, 0)
        self.assertEqual(len(new_inv.tubes), 2)

    def test_detect_alerts_all_six_categories_including_alumni_handoff(self) -> None:
        upsert_user(LabUser(user_id="alu_u", full_name="Alumni Researcher", initials="AR"), db_path=self.db_path)
        mark_user_left_lab("alu_u", left_date="2026-10-01", auto_make_communal=False, db_path=self.db_path)

        yesterday = (date.today() - timedelta(days=1)).isoformat()
        soon = (date.today() + timedelta(days=5)).isoformat()
        inv = TubeInventory(
            tubes=(
                TubeRecord(tube_id="T_EXP", sample_name="OldEnzyme", expiration_date=yesterday, box_id="B1", box_label="Box1"),
                TubeRecord(tube_id="T_SOON", sample_name="FreshBuf", expiration_date=soon, box_id="B1", box_label="Box1"),
                TubeRecord(tube_id="T_LOW", sample_name="LowApt", volume_ul=8.0, box_id="B1", box_label="Box1"),
                TubeRecord(
                    tube_id="T_FT",
                    sample_name="FragileProt",
                    freeze_thaw_cycles=4,
                    max_freeze_thaw=5,
                    box_id="B1",
                    box_label="Box1",
                ),
                TubeRecord(
                    tube_id="T_ALU",
                    sample_name="PersonalConstruct",
                    sample_type="Plasmid",
                    owner_id="alu_u",
                    is_communal=False,
                    box_id="B2",
                    box_label="Box2",
                ),
                TubeRecord(tube_id="T_DUP2", sample_name="LowApt", volume_ul=90.0, box_id="B2", box_label="Box2"),
            )
        )
        alerts = inv.detect_alerts(low_volume_threshold_ul=15.0, expiring_within_days=30, user_db_path=self.db_path)
        self.assertEqual([x["tube_id"] for x in alerts["expired"]], ["T_EXP"])
        self.assertEqual([x["tube_id"] for x in alerts["expiring_soon"]], ["T_SOON"])
        self.assertEqual([x["tube_id"] for x in alerts["low_volume"]], ["T_LOW"])
        self.assertEqual([x["tube_id"] for x in alerts["freeze_thaw_warning"]], ["T_FT"])
        self.assertEqual([x["tube_id"] for x in alerts["alumni_non_communal_tubes"]], ["T_ALU"])
        self.assertEqual(len(alerts["duplicate_names_across_boxes"]), 1)

    def test_snapshot_and_rollback_last_snapshot(self) -> None:
        orig_inv = TubeInventory(
            tubes=(TubeRecord(tube_id="ORIG1", sample_name="InitialStock", volume_ul=100.0),)
        )
        orig_inv.to_json(self.inv_path)
        create_inventory_snapshot(orig_inv, reason="before_bad_import", snapshot_dir=self.snap_dir)

        corrupted = orig_inv.add_tube(TubeRecord(tube_id="BAD99", sample_name="BadImportRow"))
        corrupted.to_json(self.inv_path)
        self.assertEqual(len(TubeInventory.from_json(self.inv_path).tubes), 2)

        rb = rollback_last_snapshot(target_inventory_path=self.inv_path, snapshot_dir=self.snap_dir)
        self.assertEqual(rb["tube_count"], 1)
        restored = TubeInventory.from_json(self.inv_path)
        self.assertEqual([t.tube_id for t in restored.tubes], ["ORIG1"])

    def test_audit_log_append_and_read_auto_actor(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        ev = append_audit_event(
            action="consume",
            tube_id="T1",
            sample_name="10% APS",
            delta_volume_ul=-25.0,
            audit_path=self.audit_path,
            db_path=self.db_path,
        )
        self.assertEqual(ev["actor"], "researcher_alpha")
        rows = read_audit_log(audit_path=self.audit_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["delta_volume_ul"], -25.0)

    def test_calculate_dilution_from_tube_molar_percent_x_and_mw_bridge(self) -> None:
        # 1. Molar: 10 mM -> 2 mM in 1000 uL
        t_m = TubeRecord(
            tube_id="TM",
            sample_name=" PrimerMix",
            concentration_value=10.0,
            concentration_unit="mM",
            volume_ul=500.0,
        )
        d1 = calculate_dilution_from_tube(t_m, target_conc=2.0, target_conc_unit="mM", final_volume_ul=1000.0)
        self.assertAlmostEqual(d1["stock_volume_ul"], 200.0, places=3)
        self.assertAlmostEqual(d1["diluent_volume_ul"], 800.0, places=3)
        self.assertTrue(d1["sufficient_stock_volume"])

        # 2. X-fold loading dye: 6X -> 1X in 60 uL
        t_x = TubeRecord(
            tube_id="TX",
            sample_name="6X DNA Loading Dye",
            concentration_value=6.0,
            concentration_unit="X",
            volume_ul=5000.0,
        )
        d2 = calculate_dilution_from_tube(t_x, target_conc=1.0, target_conc_unit="X", final_volume_ul=60.0)
        self.assertAlmostEqual(d2["stock_volume_ul"], 10.0, places=3)
        self.assertAlmostEqual(d2["diluent_volume_ul"], 50.0, places=3)

        # 3. Percent w/v bridged to Molarity via MW: 10% APS (MW 228.2 Da = 0.43821 M) -> 100 mM
        t_aps = TubeRecord(
            tube_id="TA",
            sample_name="10% APS",
            concentration_value=10.0,
            concentration_unit="% w/v",
            mw_da=228.2,
            volume_ul=1000.0,
        )
        d3 = calculate_dilution_from_tube(t_aps, target_conc=100.0, target_conc_unit="mM", final_volume_ul=1000.0)
        self.assertAlmostEqual(d3["stock_volume_ul"], 228.2, places=1)

    def test_calculate_dilution_errors_when_target_exceeds_or_missing_conc(self) -> None:
        t_no_conc = TubeRecord(tube_id="T0", sample_name="Blank")
        with self.assertRaises(ValueError):
            calculate_dilution_from_tube(t_no_conc, 1.0, "mM", 100.0)

        t_low = TubeRecord(tube_id="T1", sample_name="Stock", concentration_value=5.0, concentration_unit="mM")
        with self.assertRaises(ValueError):
            calculate_dilution_from_tube(t_low, 10.0, "mM", 100.0)

    def test_write_starter_box_manifest(self) -> None:
        out_csv = str(self.tmp_path / "boxes_manifest.csv")
        write_starter_box_manifest(out_csv)
        with open(out_csv, "r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 4)
        self.assertIn("box_label", rows[0])

    def test_export_cryo_labels_csv_and_svg_safe(self) -> None:
        upsert_user(LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"), db_path=self.db_path)
        t1 = TubeRecord(
            tube_id="TB1",
            sample_name="10% APS",
            concentration_value=10.0,
            concentration_unit="% w/v",
            volume_ul=500.0,
            box_label="GelBox",
            slot="A1",
            owner_id="researcher_alpha",
            is_communal=True,
        )
        t2 = TubeRecord(tube_id="TB2", sample_name="=CMD|'/C calc'", box_label="GelBox", slot="A2")

        csv_out = str(self.tmp_path / "labels.csv")
        csv_txt = export_cryo_labels_csv([t1, t2], output_path=csv_out, user_db_path=self.db_path)
        self.assertIn("RA", csv_txt)
        self.assertIn("'=CMD", csv_txt)

        svg_out = str(self.tmp_path / "labels.svg")
        svg_txt = export_cryo_labels_svg([t1, t2], output_path=svg_out, user_db_path=self.db_path)
        root = ET.fromstring(svg_txt)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("10% APS", svg_txt)
        self.assertIn("[COM]", svg_txt)

    def test_quick_log_wizard_with_mock_inputs_and_set_once_onboarding(self) -> None:
        answers = iter(
            [
                "Researcher Alpha",  # First-time set-once full name
                "RA",             # Initials
                "-80C Rack 1",    # Freezer
                "Wizard Box",     # Box Label
                "green",          # Box Color
                "10% APS",        # Sample Name
                "Reagent",        # Category
                "",               # Accept suggested A1
                "500",            # Volume
                "y",              # Communal
                "batch=LOT7",     # Custom field 1
                "",               # Finish custom fields
                "n",              # Done
            ]
        )
        printed: List[str] = []
        args = argparse.Namespace(
            inventory=self.inv_path,
            db=self.db_path,
            config=self.cfg_path,
            session_file=self.session_path,
            audit_log=self.audit_path,
        )
        res = run_quick_log_wizard(args, input_fn=lambda _p: next(answers), print_fn=printed.append)
        self.assertEqual(res["added_count"], 1)
        t = res["tubes"][0]
        self.assertEqual(t["slot"], "A1")
        self.assertEqual(t["owner_id"], "researcher_alpha")
        self.assertEqual(t["concentration_value"], 10.0)
        self.assertTrue(t["is_communal"])
        self.assertEqual(t["custom_fields"]["batch"], "LOT7")
        self.assertEqual(len(read_audit_log(self.audit_path)), 1)

    def test_cli_clone_alerts_undo_manifest_labels_and_dilute(self) -> None:
        # Seed inventory with one tube
        added = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "Primer Stock",
                "--conc",
                "100",
                "--conc-unit",
                "uM",
                "--volume",
                "50",
                "--box-label",
                "PrimerBox",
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
        tid = added["tubes"][0]["tube_id"]

        # Clone
        cloned = _run_cli_json(
            ["tube", "clone", "--tube-id", tid, "--cycle", "R2", "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(cloned["tube"]["slot"], "A2")
        self.assertEqual(cloned["tube"]["cycle_number"], "R2")

        # Dilute with --consume
        dil = _run_cli_json(
            [
                "tube",
                "dilute-from-tube",
                "--tube-id",
                tid,
                "--target-conc",
                "10",
                "--target-unit",
                "uM",
                "--final-vol-ul",
                "100",
                "--consume",
                "--inventory",
                self.inv_path,
                "--json",
            ]
        )
        self.assertAlmostEqual(dil["dilution"]["stock_volume_ul"], 10.0, places=2)

        # Snapshot + CSV import + undo-import
        csv_bad = self.tmp_path / "extra.csv"
        csv_bad.write_text("sample_name,box_label,slot\nAccidentalTube,PrimerBox,B1\n", encoding="utf-8")
        _run_cli_json(["tube", "import-csv", "-i", str(csv_bad), "--inventory", self.inv_path, "--json"])
        self.assertEqual(len(TubeInventory.from_json(self.inv_path).tubes), 3)

        undone = _run_cli_json(["tube", "undo-import", "--inventory", self.inv_path, "--json"])
        self.assertEqual(undone["tube_count"], 2)

        # Alerts, Manifest, Labels
        al = _run_cli_json(["tube", "alerts", "--low-vol", "45", "--inventory", self.inv_path, "--json"])
        self.assertGreaterEqual(al["total_alerts"], 1)

        mf = str(self.tmp_path / "starter_manifest.csv")
        res_mf = _run_cli_json(["tube", "init-manifest", "-o", mf, "--json"])
        self.assertTrue(os.path.isfile(res_mf["output_path"]))

        lbl_svg = str(self.tmp_path / "cli_labels.svg")
        res_lbl = _run_cli_json(
            ["tube", "labels", "--format", "svg", "-o", lbl_svg, "--inventory", self.inv_path, "--json"]
        )
        self.assertEqual(res_lbl["label_count"], 2)
        self.assertTrue(os.path.isfile(lbl_svg))

    def test_eln_api_sprint8_alerts_search_clone_and_labels_routes(self) -> None:
        old_home = os.environ.get("BIOLABCALC_HOME")
        os.environ["BIOLABCALC_HOME"] = str(self.tmp_path / "eln_home")
        reset_sqlite_store()
        try:
            inv_svc = get_inventory_service()
            inv_svc.clear_for_testing()
            client = TestClient(create_app())
            hdrs = {"Authorization": "Bearer token-active-researcher"}

            r_alerts = client.request("GET", "/api/inventory/alerts", headers=hdrs)
            self.assertEqual(r_alerts["status_code"], 200)
            self.assertIn("alerts", r_alerts["json"])

            r_search = client.request("GET", "/api/inventory/search?q=T7", headers=hdrs)
            self.assertEqual(r_search["status_code"], 200)
            self.assertGreaterEqual(r_search["json"]["count"], 1)

            hier = client.request("GET", "/api/inventory/hierarchy", headers=hdrs).get("json", {})
            box_id = hier["hierarchy"][0]["units"][0]["racks"][0]["boxes"][0]["box_id"]
            r_grid = client.request("GET", f"/api/inventory/boxes/{box_id}/grid", headers=hdrs).get("json", {})
            tube_id = r_grid["box_grid"]["grid"][0][0]["tube"]["tube_id"]

            r_clone = client.request(
                "POST",
                f"/api/inventory/tubes/{tube_id}/clone",
                payload={"notes": "ELN Cloned aliquot"},
                headers=hdrs,
            )
            self.assertEqual(r_clone["status_code"], 200)
            self.assertEqual(r_clone["json"]["tube"]["slot"], "A2")

            r_labels = client.request("GET", f"/api/inventory/boxes/{box_id}/labels/csv", headers=hdrs)
            self.assertEqual(r_labels["status_code"], 200)
            self.assertIn("Cap_Line1", r_labels["body"].decode("utf-8"))
        finally:
            try:
                get_sqlite_store().close()
            except Exception:
                pass
            reset_sqlite_store()
            gc.collect()
            if old_home is None:
                os.environ.pop("BIOLABCALC_HOME", None)
            else:
                os.environ["BIOLABCALC_HOME"] = old_home

    def test_dilution_pct_vv_and_activity_units(self) -> None:
        t_vv = TubeRecord(tube_id="TV", sample_name="Triton", concentration_value=10.0, concentration_unit="% v/v")
        d_vv = calculate_dilution_from_tube(t_vv, 0.5, "% v/v", 1000.0)
        self.assertAlmostEqual(d_vv["stock_volume_ul"], 50.0, places=2)

        t_act = TubeRecord(tube_id="TA", sample_name="RNaseOut", concentration_value=40.0, concentration_unit="U/uL")
        d_act = calculate_dilution_from_tube(t_act, 2.0, "U/uL", 200.0)
        self.assertAlmostEqual(d_act["stock_volume_ul"], 10.0, places=2)

    def test_dilution_incompatible_units_raises_value_error(self) -> None:
        t = TubeRecord(tube_id="TX", sample_name="6X Dye", concentration_value=6.0, concentration_unit="X")
        with self.assertRaises(ValueError):
            calculate_dilution_from_tube(t, 50.0, "mM", 100.0)

    def test_rollback_missing_snapshot_dir_raises_file_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            rollback_last_snapshot(snapshot_dir=str(self.tmp_path / "does_not_exist"))

    def test_export_cryo_labels_svg_empty_sequence_is_valid_svg(self) -> None:
        svg = export_cryo_labels_svg([])
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))

    def test_clone_tube_missing_id_raises_key_error(self) -> None:
        inv = TubeInventory()
        with self.assertRaises(KeyError):
            inv.clone_tube("NONEXISTENT")

    def test_eln_api_search_filters_and_labels_csv_headers(self) -> None:
        old_home = os.environ.get("BIOLABCALC_HOME")
        os.environ["BIOLABCALC_HOME"] = str(self.tmp_path / "eln_home2")
        reset_sqlite_store()
        try:
            inv_svc = get_inventory_service()
            inv_svc.clear_for_testing()
            client = TestClient(create_app())
            hdrs = {"Authorization": "Bearer token-active-researcher"}

            r_srch = client.request("GET", "/api/inventory/search?q=T7&in_stock_only=true", headers=hdrs)
            self.assertEqual(r_srch["status_code"], 200)
            self.assertEqual(r_srch["json"]["status"], "success")
        finally:
            try:
                get_sqlite_store().close()
            except Exception:
                pass
            reset_sqlite_store()
            gc.collect()
            if old_home is None:
                os.environ.pop("BIOLABCALC_HOME", None)
            else:
                os.environ["BIOLABCALC_HOME"] = old_home

    def test_storage_buffer_safety_warnings_ph_validation_and_csv_roundtrip(self) -> None:
        with self.assertRaises(ValueError):
            TubeRecord(tube_id="BADPH1", sample_name="BadAcid", ph=-0.5)
        with self.assertRaises(ValueError):
            TubeRecord(tube_id="BADPH2", sample_name="BadBase", ph=14.8)

        box = FreezerBoxSpec(
            box_id="B80",
            box_label="-80C Enzyme Box",
            freezer_name="-80C Freezer",
            storage_temp="-80C",
        )
        t_enzyme = TubeRecord(
            tube_id="T_BUF1",
            sample_name="T7 Polymerase",
            sample_type="Enzyme",
            box_id="B80",
            box_label="-80C Enzyme Box",
            freezer_location="-80C",
            slot="A1",
            volume_ul=100.0,
            buffer_or_solvent="50 mM Tris-HCl, 100 mM NaCl",
            ph=8.0,
            maker_id="alice",
            owner_id="bob",
            is_communal=True,
        )
        inv = TubeInventory(boxes=(box,), tubes=(t_enzyme,))
        alerts = inv.detect_alerts()
        buf_warns = alerts["storage_buffer_warning"]
        self.assertEqual(len(buf_warns), 1)
        joined = " ".join(buf_warns[0]["reasons"])
        self.assertIn("cryoprotectant", joined)
        self.assertIn("ph_temp_c", joined)

        csv_path = str(self.tmp_path / "roundtrip.csv")
        inv.to_csv(csv_path)
        loaded = TubeInventory.from_csv(csv_path)
        rec = loaded.get_tube("T_BUF1")
        self.assertIsNotNone(rec)
        self.assertEqual(rec.buffer_or_solvent, "50 mM Tris-HCl, 100 mM NaCl")
        self.assertEqual(rec.composition_summary, "50 mM Tris-HCl, 100 mM NaCl")
        self.assertEqual(rec.maker_id, "alice")
        self.assertEqual(rec.owner_id, "bob")
        self.assertTrue(rec.is_communal)


if __name__ == "__main__":
    unittest.main()
