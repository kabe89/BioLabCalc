"""Sprint 1 (v1.6.0) end-to-end persistence tests across all 15 ELN services, NanoDropRegistry, and port=0 server restarts."""

from __future__ import annotations

import gc
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from typing import Any, Dict

_src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.api.routes.nanodrop import NanoDropRegistry
from biolabcalc.eln.server import launch_eln_server
from biolabcalc.eln.services.approval_service import ApprovalService
from biolabcalc.eln.services.audit_service import AuditService
from biolabcalc.eln.services.campaign_service import CampaignService
from biolabcalc.eln.services.custom_experiment_service import CustomExperimentService
from biolabcalc.eln.services.document_vault_service import DocumentVaultService
from biolabcalc.eln.services.ephys_service import EphysService
from biolabcalc.eln.services.fplc_service import FPLCService
from biolabcalc.eln.services.gel_service import GelService
from biolabcalc.eln.services.in_vivo_service import InVivoService
from biolabcalc.eln.services.inventory_service import InventoryService
from biolabcalc.eln.services.progress_report_service import ProgressReportService
from biolabcalc.eln.services.purchase_service import PurchaseService
from biolabcalc.eln.services.sequence_service import SequenceService
from biolabcalc.eln.services.sop_service import SOPService
from biolabcalc.eln.services.timepoint_service import TimepointService
from biolabcalc.eln.storage.sqlite_store import SQLiteStore, get_sqlite_store, reset_sqlite_store


class TestELNPersistenceE2EV160(unittest.TestCase):
    """Verify SQLite persistence across service restarts and live HTTP port=0 server restarts."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("BIOLABCALC_HOME")
        self._old_storage = os.environ.get("BIOLABCALC_STORAGE_DIR")
        os.environ["BIOLABCALC_HOME"] = self._tmpdir.name
        os.environ["BIOLABCALC_STORAGE_DIR"] = self._tmpdir.name
        reset_sqlite_store()

    def tearDown(self) -> None:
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
        if self._old_storage is not None:
            os.environ["BIOLABCALC_STORAGE_DIR"] = self._old_storage
        else:
            os.environ.pop("BIOLABCALC_STORAGE_DIR", None)
        self._tmpdir.cleanup()

    def test_all_ram_migrated_services_persist_to_sqlite_across_restart(self) -> None:
        db_path = os.path.join(self._tmpdir.name, "eln_lims.db")
        store1 = SQLiteStore(db_path)

        audit1 = AuditService(store=store1)
        audit1.record_event("campaign", "CMP-1", "CREATE", "pi_admin")
        audit1.record_event("campaign", "CMP-1", "UPDATE", "active_researcher")

        fplc1 = FPLCService(store=store1)
        pool = fplc1.pool_fractions(
            campaign_id="CMP-1",
            run_id="RUN-1",
            fractions=[{"fraction_id": "A1", "volume_ml": 2.0, "uv280_mau": 180.0}],
            construct_id="pET-28a-T7RNAP",
        )

        gel1 = GelService(store=store1)
        gel = gel1.register_gel("SDS-PAGE Run", "sds_page", 12.0, [(100.0, 0.2), (25.0, 0.6)])
        gel1.tag_lane(gel.gel_id, 1, "Elution", bands_data=[{"rf": 0.4, "label": "Target"}])

        inv1 = InventoryService(store=store1)
        tube = inv1.place_tube("BOX-T7RNAP-01", "B2", "Pool Eluate", 500.0)

        custom1 = CustomExperimentService(store=store1)
        tpl = custom1.register_template(
            {
                "id": "tpl_persist_test",
                "name": "Persist Assay",
                "category": "Biochemistry",
                "sections": [
                    {
                        "id": "s1",
                        "title": "Main",
                        "fields": [{"id": "val", "label": "Val", "type": "number", "required": True}],
                    }
                ],
            }
        )
        entry = custom1.create_entry(tpl.id, "CMP-1", "Run 1", {"val": 42})

        vault1 = DocumentVaultService(base_dir=os.path.join(self._tmpdir.name, "cas"), store=store1)
        doc = vault1.ingest_document(b"Protocol text v1", title="Lysis SOP", category="SOP")

        nd1 = NanoDropRegistry(store=store1)
        nd_rec = nd1.record_measurement("Sample-1", a260=1.2, a280=0.65, sample_type="dsdna")

        vault1.close()
        store1.close()

        # Reopen fresh store + fresh service instances
        store2 = SQLiteStore(db_path)
        try:
            audit2 = AuditService(store=store2)
            self.assertGreaterEqual(len(audit2.get_trail()), 2)
            ok, err = audit2.verify_integrity()
            self.assertTrue(ok, f"Audit integrity failed after restart: {err}")

            fplc2 = FPLCService(store=store2)
            self.assertIsNotNone(fplc2.get_pool(pool.pool_id))

            gel2 = GelService(store=store2)
            reloaded_gel = gel2.get_gel(gel.gel_id)
            self.assertIsNotNone(reloaded_gel)
            self.assertEqual(len(reloaded_gel.lanes), 1)
            self.assertEqual(reloaded_gel.lanes[0].bands[0].label, "Target")

            inv2 = InventoryService(store=store2)
            self.assertIsNotNone(inv2.get_tube(tube.tube_id))

            custom2 = CustomExperimentService(store=store2)
            self.assertIsNotNone(custom2.get_template("tpl_persist_test"))
            self.assertIsNotNone(custom2.get_entry(entry.id))

            vault2 = DocumentVaultService(base_dir=os.path.join(self._tmpdir.name, "cas"), store=store2)
            self.assertIsNotNone(vault2.get_document(doc.id))
            vault2.close()

            nd2 = NanoDropRegistry(store=store2)
            self.assertIsNotNone(nd2.get_record(nd_rec.record_id))
        finally:
            store2.close()

    def test_all_15_services_support_export_and_import_state_dict(self) -> None:
        db1 = os.path.join(self._tmpdir.name, "s1.db")
        db2 = os.path.join(self._tmpdir.name, "s2.db")
        s1 = SQLiteStore(db1)
        s2 = SQLiteStore(db2)
        try:
            services_a = [
                ApprovalService(store=s1),
                AuditService(store=s1),
                CampaignService(store=s1),
                CustomExperimentService(store=s1),
                DocumentVaultService(base_dir=os.path.join(self._tmpdir.name, "cas_a"), store=s1),
                EphysService(store=s1),
                FPLCService(store=s1),
                GelService(store=s1),
                InVivoService(store=s1),
                InventoryService(store=s1),
                ProgressReportService(store=s1),
                PurchaseService(store=s1),
                SequenceService(store=s1),
                SOPService(store=s1),
                TimepointService(store=s1),
                NanoDropRegistry(store=s1),
            ]
            services_b = [
                ApprovalService(store=s2),
                AuditService(store=s2),
                CampaignService(store=s2),
                CustomExperimentService(store=s2),
                DocumentVaultService(base_dir=os.path.join(self._tmpdir.name, "cas_b"), store=s2),
                EphysService(store=s2),
                FPLCService(store=s2),
                GelService(store=s2),
                InVivoService(store=s2),
                InventoryService(store=s2),
                ProgressReportService(store=s2),
                PurchaseService(store=s2),
                SequenceService(store=s2),
                SOPService(store=s2),
                TimepointService(store=s2),
                NanoDropRegistry(store=s2),
            ]
            for a, b in zip(services_a, services_b):
                state = a.export_state_dict()
                self.assertIsInstance(state, dict)
                b.import_state_dict(state)
        finally:
            s1.close()
            s2.close()

    def test_port_zero_server_restart_persistence_e2e(self) -> None:
        """Start ELN server on port=0, POST records, simulate full restart, GET from fresh server."""
        url1 = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
        self.assertTrue(url1.startswith("http://127.0.0.1:"))

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def _http_json(url: str, method: str = "GET", payload: Dict[str, Any] = None) -> Dict[str, Any]:
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Authorization": "Bearer token-active-researcher", "Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            with opener.open(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # Create campaign, NanoDrop record, and gel via live HTTP server
        cmp_res = _http_json(
            f"{url1}/api/v1/campaigns",
            method="POST",
            payload={
                "title": "E2E Restart Campaign",
                "description": "Server restart persistence E2E",
                "construct_id": "pET-28a-T7RNAP",
            },
        )
        cid = cmp_res["campaign"]["campaign_id"]

        nd_res = _http_json(
            f"{url1}/api/v1/nanodrop/record",
            method="POST",
            payload={"sample_name": "E2E_Sample", "a260": 2.0, "a280": 1.0, "sample_type": "dsdna"},
        )
        nd_id = nd_res["measurement"]["record_id"]

        gel_res = _http_json(
            f"{url1}/api/v1/gels",
            method="POST",
            payload={"title": "E2E Gel", "gel_type": "sds_page", "percentage": 12.0},
        )
        gel_id = gel_res["gel"]["gel_id"]

        # Simulate process restart: close & reset SQLiteStore, then start second server on port=0
        get_sqlite_store().close()
        reset_sqlite_store()

        url2 = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
        fetched_cmp = _http_json(f"{url2}/api/v1/campaigns/{cid}")
        self.assertEqual(fetched_cmp["campaign"]["title"], "E2E Restart Campaign")

        fetched_nd = _http_json(f"{url2}/api/v1/nanodrop/{nd_id}")
        self.assertEqual(fetched_nd["measurement"]["sample_name"], "E2E_Sample")

        fetched_gel = _http_json(f"{url2}/api/v1/gels/{gel_id}")
        self.assertEqual(fetched_gel["gel"]["title"], "E2E Gel")

    def test_gel_import_state_dict_with_bands_succeeds(self) -> None:
        db_path = os.path.join(self._tmpdir.name, "gel_state.db")
        store = SQLiteStore(db_path)
        try:
            g1 = GelService(store=store)
            rec = g1.register_gel("Check Bands", "sds_page", 12.0, [(100.0, 0.2), (25.0, 0.6)])
            g1.tag_lane(rec.gel_id, 1, "Lane1", bands_data=[{"rf": 0.45, "label": "BandA"}])
            exported = g1.export_state_dict()

            g2 = GelService(store=store)
            g2.clear_for_testing()
            g2.import_state_dict(exported)
            restored = g2.get_gel(rec.gel_id)
            self.assertIsNotNone(restored)
            self.assertEqual(restored.lanes[0].bands[0].label, "BandA")
        finally:
            store.close()

    def test_service_singletons_reload_on_biolabcalc_home_switch(self) -> None:
        from biolabcalc.eln.services.fplc_service import get_fplc_service

        svc = get_fplc_service()
        pool = svc.pool_fractions(
            campaign_id="CMP-SW",
            run_id="RUN-SW",
            fractions=[{"fraction_id": "C1", "volume_ml": 1.5, "uv280_mau": 220.0}],
            construct_id="pET-28a-T7RNAP",
        )
        self.assertIsNotNone(svc.get_pool(pool.pool_id))

        with tempfile.TemporaryDirectory() as other_dir:
            old = os.environ["BIOLABCALC_HOME"]
            try:
                get_sqlite_store().close()
                os.environ["BIOLABCALC_HOME"] = other_dir
                os.environ["BIOLABCALC_STORAGE_DIR"] = other_dir
                reset_sqlite_store()
                self.assertIsNone(svc.get_pool(pool.pool_id))
            finally:
                get_sqlite_store().close()
                os.environ["BIOLABCALC_HOME"] = old
                os.environ["BIOLABCALC_STORAGE_DIR"] = old
                reset_sqlite_store()

    def test_launch_eln_server_waits_for_uvicorn_socket_readiness(self) -> None:
        import http.server
        import socket
        import time
        import types

        holder: Dict[str, Any] = {}

        def _fake_uvicorn_run(app: Any, host: str = "127.0.0.1", port: int = 0, log_level: str = "warning") -> None:
            time.sleep(0.08)

            class _OkHandler(http.server.BaseHTTPRequestHandler):
                def do_GET(self) -> None:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"status":"healthy"}')

                def log_message(self, format: str, *args: Any) -> None:
                    pass

            srv = http.server.ThreadingHTTPServer((host, port), _OkHandler)
            holder["srv"] = srv
            srv.serve_forever()

        fake_uvicorn = types.ModuleType("uvicorn")
        fake_uvicorn.run = _fake_uvicorn_run  # type: ignore[attr-defined]
        old_uvicorn = sys.modules.get("uvicorn")
        sys.modules["uvicorn"] = fake_uvicorn
        try:
            url = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
            host_port = url.replace("http://", "").split(":")
            with socket.create_connection((host_port[0], int(host_port[1])), timeout=1.0):
                pass
        finally:
            if "srv" in holder:
                holder["srv"].shutdown()
                holder["srv"].server_close()
            if old_uvicorn is None:
                sys.modules.pop("uvicorn", None)
            else:
                sys.modules["uvicorn"] = old_uvicorn


if __name__ == "__main__":
    unittest.main()
