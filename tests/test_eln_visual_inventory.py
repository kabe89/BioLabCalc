from __future__ import annotations

import gc
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.server import launch_eln_server
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store

RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}
ALUMNI_HDR = {"Authorization": "Bearer token-alumni-readonly"}


class TestELNVisualInventory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("BIOLABCALC_HOME")
        self._old_sdir = os.environ.get("BIOLABCALC_STORAGE_DIR")
        os.environ["BIOLABCALC_HOME"] = self._tmpdir.name
        os.environ["BIOLABCALC_STORAGE_DIR"] = self._tmpdir.name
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
        gc.collect()
        if self._old_home is not None:
            os.environ["BIOLABCALC_HOME"] = self._old_home
        else:
            os.environ.pop("BIOLABCALC_HOME", None)
        if self._old_sdir is not None:
            os.environ["BIOLABCALC_STORAGE_DIR"] = self._old_sdir
        else:
            os.environ.pop("BIOLABCALC_STORAGE_DIR", None)
        self._tmpdir.cleanup()

    def test_port_zero_quick_pipette_and_undo_persist_across_restart(self) -> None:
        url1 = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
        self.assertTrue(url1.startswith("http://127.0.0.1:"))

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def _req_json(url: str, method: str = "GET", payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Authorization": "Bearer token-active-researcher", "Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            with opener.open(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        hier = _req_json(f"{url1}/api/inventory/hierarchy")
        unit = hier["hierarchy"][0]["units"][0]
        unit_id = unit["unit_id"]
        rack_id = unit["racks"][0]["rack_id"]

        created_box = _req_json(
            f"{url1}/api/inventory/boxes",
            method="POST",
            payload={
                "rack_id": rack_id,
                "name": "Visual Test Box",
                "box_label": "Visual Test Box",
                "box_type": "9x9",
                "temperature_target": "-80C",
            },
        )
        box_id = created_box["box"]["box_id"]

        placed = _req_json(
            f"{url1}/api/inventory/tubes",
            method="POST",
            payload={
                "box_id": box_id,
                "slot": "A1",
                "sample_name": "T7 RNA Polymerase",
                "sample_type": "Enzyme",
                "tube_type": "1.5 mL microfuge",
                "volume_ul": 100.0,
            },
        )
        tube_id = placed["tube"]["tube_id"]

        qp = _req_json(
            f"{url1}/api/inventory/tubes/{tube_id}/quick-pipette",
            method="POST",
            payload={"volume_ul": 10.0, "increment_freeze_thaw": True, "note": "IVT rxn 1"},
        )
        self.assertEqual(qp["tube"]["volume_ul"], 90.0)
        self.assertEqual(qp["tube"]["freeze_thaw_cycles"], 1)
        self.assertFalse(qp["overdraw_warning"])
        undo_tok = qp["undo_token"]
        self.assertTrue(undo_tok.startswith("undo_"))

        # Simulate server restart against the same SQLite directory
        get_sqlite_store().close()
        reset_sqlite_store()
        url2 = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)

        summary = _req_json(f"{url2}/api/inventory/visual-summary?q=T7")
        self.assertIn(tube_id, summary["summary"]["matching_tube_ids"])
        layout = _req_json(f"{url2}/api/inventory/units/{unit_id}/layout")
        gauges = [
            g
            for r in layout["layout"]["racks"]
            for b in r["boxes"]
            for g in b["gauges"]
            if g["tube_id"] == tube_id
        ]
        self.assertEqual(len(gauges), 1)
        self.assertEqual(gauges[0]["volume_ul"], 90.0)

        # Undo pipette across restart and verify persistence across another restart
        undone = _req_json(
            f"{url2}/api/inventory/tubes/{tube_id}/undo-pipette",
            method="POST",
            payload={"undo_token": undo_tok},
        )
        self.assertTrue(undone["restored"])
        self.assertEqual(undone["tube"]["volume_ul"], 100.0)
        self.assertEqual(undone["tube"]["freeze_thaw_cycles"], 0)

        get_sqlite_store().close()
        reset_sqlite_store()
        url3 = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
        layout2 = _req_json(f"{url3}/api/inventory/units/{unit_id}/layout")
        gauges2 = [
            g
            for r in layout2["layout"]["racks"]
            for b in r["boxes"]
            for g in b["gauges"]
            if g["tube_id"] == tube_id
        ]
        self.assertEqual(gauges2[0]["volume_ul"], 100.0)

        with opener.open(f"{url3}/api/inventory/standalone-html?theme=bench-paper", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            html_body = resp.read().decode("utf-8")
            self.assertIn("T7 RNA Polymerase", html_body)
            self.assertIn('data-theme="bench-paper"', html_body)

    def test_unit_layout_missing_raises_404_and_alumni_blocked_from_quick_pipette(self) -> None:
        res_missing = self.client.get("/api/inventory/units/nonexistent-unit/layout", headers=RESEARCHER_HDR)
        self.assertEqual(res_missing["status_code"], 404)

        res_forbidden = self.client.post(
            "/api/inventory/tubes/T-ANY/quick-pipette",
            payload={"volume_ul": 5.0},
            headers=ALUMNI_HDR,
        )
        self.assertEqual(res_forbidden["status_code"], 403)

    def test_quick_pipette_overdraw_warning_and_invalid_volume(self) -> None:
        svc = get_inventory_service()
        box = next(iter(svc._boxes.values()))
        t = svc.place_tube(box.box_id, "C3", "Primer Fwd", volume_ul=5.0)
        res_bad = self.client.post(
            f"/api/inventory/tubes/{t.tube_id}/quick-pipette",
            payload={"volume_ul": -2.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_bad["status_code"], 400)

        res_over = self.client.post(
            f"/api/inventory/tubes/{t.tube_id}/quick-pipette",
            payload={"volume_ul": 12.0, "increment_freeze_thaw": False},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_over["status_code"], 200)
        self.assertTrue(res_over["json"]["overdraw_warning"])
        self.assertEqual(res_over["json"]["tube"]["volume_ul"], 0.0)

        # Standalone HTML via TestClient
        html_res = self.client.get("/api/v1/inventory/standalone-html", headers=RESEARCHER_HDR)
        self.assertEqual(html_res["status_code"], 200)


if __name__ == "__main__":
    unittest.main()
