from __future__ import annotations

import os
import tempfile
import time
import unittest

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store
from biolabcalc.eln.svg_sanitizer import (
    escape_formula_cell,
    resolve_custom_svg_path,
    sanitize_svg,
    validate_custom_slug,
)

RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}


class TestVisualSecurityAndBulk(unittest.TestCase):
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

    def test_svg_sanitizer_strips_malicious_payloads_and_blocks_traversal(self) -> None:
        malicious = (
            '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)" viewBox="0 0 80 112">'
            '<script>fetch("http://evil.invalid")</script>'
            '<foreignObject><body xmlns="http://www.w3.org/1999/xhtml"><img src="x" onerror="alert(2)"/></body></foreignObject>'
            '<a href="javascript:alert(3)"><rect x="10" y="10" width="20" height="20" onclick="evil()"/></a>'
            '<use href="https://evil.invalid/steal.svg#x"/>'
            '<rect id="safe_rect" x="5" y="5" width="10" height="10" fill="#1D4ED8"/>'
            "</svg>"
        )
        cleaned = sanitize_svg(malicious)
        self.assertNotIn("<script", cleaned)
        self.assertNotIn("foreignObject", cleaned.lower())
        self.assertNotIn("onload", cleaned)
        self.assertNotIn("onclick", cleaned)
        self.assertNotIn("javascript:", cleaned)
        self.assertNotIn("https://evil.invalid", cleaned)
        self.assertIn("safe_rect", cleaned)

        with self.assertRaises(ValueError):
            sanitize_svg('<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg/>')

        self.assertEqual(validate_custom_slug("cryo_vial-96"), "cryo_vial-96")
        for bad_slug in ("../escape", "bad/slug", "BadCaps", "a" * 65, ""):
            with self.assertRaises(ValueError):
                validate_custom_slug(bad_slug)

        with tempfile.TemporaryDirectory() as td:
            safe_p = resolve_custom_svg_path(td, "custom_tube_1")
            self.assertEqual(safe_p.name, "custom_tube_1.svg")
            with self.assertRaises(ValueError):
                resolve_custom_svg_path(td, "../../etc/passwd")

    def test_csv_formula_injection_neutralized_and_exported(self) -> None:
        self.assertEqual(escape_formula_cell("=CMD()"), "'=CMD()")
        self.assertEqual(escape_formula_cell("+1+1"), "'+1+1")
        self.assertEqual(escape_formula_cell("-10"), "'-10")
        self.assertEqual(escape_formula_cell("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(escape_formula_cell("T7 RNAP"), "T7 RNAP")

        svc = get_inventory_service()
        box = next(iter(svc._boxes.values()))
        svc.place_tube(box.box_id, "D4", "=HYPERLINK(\"http://evil\",\"click\")", volume_ul=50.0)
        csv_res = self.client.get(f"/api/inventory/export/csv?box_id={box.box_id}", headers=RESEARCHER_HDR)
        self.assertEqual(csv_res["status_code"], 200)
        csv_body = csv_res["body"].decode("utf-8")
        self.assertIn("'=HYPERLINK", csv_body)

    def test_optimistic_locking_409_conflict_soft_delete_restore_and_audit_log(self) -> None:
        svc = get_inventory_service()
        box = next(iter(svc._boxes.values()))
        tube = svc.place_tube(box.box_id, "E1", "Cas9 Protein", volume_ul=100.0)
        self.assertEqual(tube.version, 1)

        # Valid update bumps version 1 -> 2
        res_ok = self.client.put(
            f"/api/inventory/tubes/{tube.tube_id}",
            payload={"notes": "Updated note", "expected_version": 1},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_ok["status_code"], 200)
        self.assertEqual(res_ok["json"]["tube"]["version"], 2)

        # Stale concurrent update with expected_version=1 returns 409 Conflict
        res_conflict = self.client.put(
            f"/api/inventory/tubes/{tube.tube_id}",
            payload={"notes": "Stale overwrite", "expected_version": 1},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_conflict["status_code"], 409)
        self.assertEqual(res_conflict["json"]["code"], "version_conflict")
        self.assertEqual(res_conflict["json"]["current_version"], 2)

        # Soft-delete + restore roundtrip
        del_res = self.client.request("DELETE", f"/api/inventory/tubes/{tube.tube_id}", headers=RESEARCHER_HDR)
        self.assertEqual(del_res["status_code"], 200)
        self.assertIsNone(svc.get_tube(tube.tube_id))
        self.assertTrue(any(t["tube_id"] == tube.tube_id for t in svc.list_trash_tubes()))

        rest_res = self.client.post(f"/api/inventory/tubes/{tube.tube_id}/restore", payload={}, headers=RESEARCHER_HDR)
        self.assertEqual(rest_res["status_code"], 200)
        self.assertIsNotNone(svc.get_tube(tube.tube_id))

        # Audit log persisted in SQLite
        audit_res = self.client.get(f"/api/inventory/audit-log?tube_id={tube.tube_id}", headers=RESEARCHER_HDR)
        self.assertEqual(audit_res["status_code"], 200)
        actions = [e["action"] for e in audit_res["json"]["events"]]
        self.assertIn("UPDATE_TUBE", actions)
        self.assertIn("DELETE_TUBE", actions)
        self.assertIn("RESTORE_TUBE", actions)

    def test_96_well_batch_tabular_import_under_500ms_and_defrost_relocate(self) -> None:
        svc = get_inventory_service()
        racks = list(svc._racks.values())
        units = list(svc._units.values())
        src_rack = racks[0]
        plate_box = svc.create_box(src_rack.rack_id, "96-Well Oligo Plate", box_type="8x12", row_count=8, col_count=12)

        rows = ["Well Position\tSequence Name\tVolume (uL)\tConcentration (uM)\tSequence"]
        for r in range(8):
            row_ch = chr(65 + r)
            for c in range(1, 13):
                rows.append(f"{row_ch}{c}\tPrimer_{row_ch}{c}\t50\t100\tATCGATCGATCG")
        tsv_text = "\n".join(rows)

        t0 = time.perf_counter()
        imp_res = self.client.post(
            "/api/inventory/import/tabular",
            payload={"box_id": plate_box.box_id, "text": tsv_text, "format": "tsv"},
            headers=RESEARCHER_HDR,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(imp_res["status_code"], 200)
        self.assertEqual(imp_res["json"]["inserted"], 96)
        self.assertLess(elapsed_ms, 500.0, msg=f"96-well batch import took {elapsed_ms:.1f} ms")

        # Relocate box and test defrost transfer/restore
        if len(units) >= 2:
            src_unit_id = src_rack.unit_id
            backup_unit_id = next(u.unit_id for u in units if u.unit_id != src_unit_id)
            tx = self.client.post(
                f"/api/inventory/units/{src_unit_id}/defrost-transfer",
                payload={"backup_unit_id": backup_unit_id, "mode": "transfer"},
                headers=RESEARCHER_HDR,
            )
            self.assertEqual(tx["status_code"], 200)
            self.assertGreaterEqual(tx["json"]["transferred_boxes"], 1)

            rx = self.client.post(
                f"/api/inventory/units/{src_unit_id}/defrost-transfer",
                payload={"backup_unit_id": backup_unit_id, "mode": "restore"},
                headers=RESEARCHER_HDR,
            )
            self.assertEqual(rx["status_code"], 200)
            self.assertGreaterEqual(rx["json"]["restored_boxes"], 1)

        if len(racks) >= 2:
            target_rk = next(rk.rack_id for rk in racks if rk.rack_id != src_rack.rack_id)
            rel = self.client.post(
                f"/api/inventory/boxes/{plate_box.box_id}/relocate",
                payload={"target_rack_id": target_rk, "reason": "Shelf reorganization"},
                headers=RESEARCHER_HDR,
            )
            self.assertEqual(rel["status_code"], 200)
            self.assertEqual(rel["json"]["target_rack_id"], target_rk)


if __name__ == "__main__":
    unittest.main()
