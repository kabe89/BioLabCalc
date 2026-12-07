"""Sprint 1 (v1.6.0) regression tests for ELN version parity, routing, RBAC, error mapping, and WebSockets."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from typing import Any, Dict, List

_src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

import biolabcalc
import biolabcalc.eln as eln_pkg
from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.api.websocket_manager import validate_websocket_origin
from biolabcalc.eln.services.approval_service import get_approval_service
from biolabcalc.eln.services.timepoint_service import get_timepoint_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store


class TestELNBugfixesV160(unittest.TestCase):
    """Verify BUG-01 and BUG-02 fixes across ELN API, routing, RBAC, and WebSocket."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("BIOLABCALC_HOME")
        os.environ["BIOLABCALC_HOME"] = self._tmpdir.name
        reset_sqlite_store()
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        try:
            get_approval_service().clear_for_testing()
            get_timepoint_service().clear_for_testing()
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

    def test_eln_version_matches_package_version(self) -> None:
        self.assertEqual(eln_pkg.__version__, biolabcalc.__version__)
        self.assertEqual(self.app.version, biolabcalc.__version__)
        health = self.client.get("/health")
        self.assertEqual(health["status_code"], 200)
        self.assertEqual(health["json"]["version"], biolabcalc.__version__)
        root = self.client.get("/")
        self.assertEqual(root["json"]["version"], biolabcalc.__version__)

    def test_missing_payload_keyerror_returns_400_not_404(self) -> None:
        res = self.client.post("/api/sequences", payload={"name": "Missing fields"})
        self.assertEqual(res["status_code"], 400)
        self.assertEqual(res["json"]["status"], "error")

    def test_entity_not_found_still_returns_404(self) -> None:
        res = self.client.post("/api/fplc/link", payload={"pool_id": "POOL-NONEXISTENT-999"})
        self.assertEqual(res["status_code"], 404)

    def test_api_v1_aliases_exposed(self) -> None:
        for ep in (
            "/api/v1/campaigns",
            "/api/v1/sequences",
            "/api/v1/sops",
            "/api/v1/nanodrop",
            "/api/v1/theme",
            "/api/v1/inventory/hierarchy",
            "/api/v1/timepoints/timers",
        ):
            res = self.client.get(ep)
            self.assertEqual(res["status_code"], 200, f"Expected 200 on alias {ep}, got {res}")

    def test_timepoints_timers_not_shadowed_by_entry_id(self) -> None:
        start_res = self.client.post(
            "/api/timepoints/timers/start",
            payload={"name": "Gel Run", "target_duration_seconds": 1800.0},
        )
        self.assertEqual(start_res["status_code"], 200)
        timer_id = start_res["json"]["timer"]["timer_id"]

        list_res = self.client.get("/api/timepoints/timers")
        self.assertEqual(list_res["status_code"], 200)
        self.assertIn("timers", list_res["json"])
        self.assertTrue(any(t["timer_id"] == timer_id for t in list_res["json"]["timers"]))

        v1_list = self.client.get("/api/v1/timepoints/timers")
        self.assertEqual(v1_list["status_code"], 200)
        self.assertIn("timers", v1_list["json"])

    def test_mutating_routes_reject_guest_and_alumni_with_403(self) -> None:
        guest_headers: Dict[str, str] = {}
        alumni_headers = {"Authorization": "Bearer token-alumni-readonly"}

        mutating_requests = [
            ("POST", "/api/nanodrop/record", {"sample_name": "S1", "a260": 1.0, "a280": 0.5}),
            ("POST", "/api/sequences", {"entity_id": "SEQ-X", "name": "X", "entity_type": "primer", "sequence": "ATGC"}),
            ("POST", "/api/timepoints/timers/start", {"name": "T", "target_duration_seconds": 60}),
            ("POST", "/api/v1/custom-experiments/templates", {"id": "tpl_x", "name": "X", "sections": []}),
            ("POST", "/api/v1/in-vivo/strains", {"name": "C57"}),
            ("POST", "/api/v1/purchases", {"item_name": "Tips", "vendor": "Rainin"}),
            ("POST", "/api/v1/logs", {"title": "Note"}),
            ("POST", "/api/theme", {"theme": "minimal-slate"}),
            ("POST", "/api/v1/approvals/submit", {"entry_id": "E-1"}),
        ]

        for method, path, payload in mutating_requests:
            for label, hdrs in (("guest", guest_headers), ("alumni", alumni_headers)):
                res = self.client.request(method, path, payload=payload, headers=hdrs)
                self.assertEqual(
                    res["status_code"],
                    403,
                    f"{label} should be rejected with 403 on {method} {path}, got {res}",
                )

    def test_sop_checkoff_requires_permission(self) -> None:
        res = self.client.request(
            "POST",
            "/api/sops/forks/FORK-NONE/checkoff",
            payload={"step_index": 1},
            headers={"Authorization": "Bearer token-alumni-readonly"},
        )
        self.assertEqual(res["status_code"], 403)

    def test_approvals_blocks_payload_role_spoofing_and_enforces_prod_actor(self) -> None:
        sub = self.client.post(
            "/api/v1/approvals/submit",
            payload={"entry_id": "ENT-PI-ONLY", "policy": "PI_APPROVAL"},
            headers={"Authorization": "Bearer token-active-researcher"},
        )
        self.assertEqual(sub["status_code"], 200)

        # Researcher tries to spoof pi_admin via payload reviewer_role and different reviewer_id
        spoof = self.client.post(
            "/api/v1/approvals/sign",
            payload={
                "entry_id": "ENT-PI-ONLY",
                "reviewer_id": "fake_pi",
                "reviewer_role": "pi_admin",
                "checklists_verified": True,
            },
            headers={"Authorization": "Bearer token-active-researcher"},
        )
        self.assertEqual(spoof["status_code"], 403)

        # Genuine PI signs successfully
        real_pi = self.client.post(
            "/api/v1/approvals/sign",
            payload={"entry_id": "ENT-PI-ONLY", "checklists_verified": True},
            headers={"Authorization": "Bearer token-pi-admin"},
        )
        self.assertEqual(real_pi["status_code"], 200)
        self.assertEqual(real_pi["json"]["approval"]["reviewer_role"], "pi_admin")

    def test_websocket_origin_validation_and_send_json_and_unique_ids(self) -> None:
        self.assertTrue(validate_websocket_origin(None))
        self.assertTrue(validate_websocket_origin("http://localhost:8080"))
        self.assertTrue(validate_websocket_origin("http://127.0.0.1:9000"))
        self.assertFalse(validate_websocket_origin("https://evil.example.com", host="127.0.0.1:8080"))

        async def _run_ws() -> None:
            # 1. Cross-origin rejected
            rejected_msgs: List[Dict[str, Any]] = []

            async def recv_empty() -> Dict[str, Any]:
                return {"type": "websocket.disconnect"}

            async def send_capture(msg: Dict[str, Any]) -> None:
                rejected_msgs.append(msg)

            await self.app(
                {
                    "type": "websocket",
                    "path": "/ws",
                    "headers": [(b"origin", b"https://evil.example.com"), (b"host", b"127.0.0.1:8080")],
                },
                recv_empty,
                send_capture,
            )
            self.assertEqual(rejected_msgs[0]["type"], "websocket.close")
            self.assertEqual(rejected_msgs[0]["code"], 4003)

            # 2. Two valid connections get unique uuid4 client IDs and receive send_json broadcasts
            seen_ids: List[str] = []
            for idx in range(2):
                out: List[Dict[str, Any]] = []
                events = iter([
                    {"type": "websocket.receive", "text": '{"action": "subscribe", "topic": "timers"}'},
                    {"type": "websocket.receive", "text": '{"action": "ping"}'},
                    {"type": "websocket.disconnect"},
                ])

                async def recv_seq() -> Dict[str, Any]:
                    return next(events)

                async def send_ok(msg: Dict[str, Any]) -> None:
                    out.append(msg)

                await self.app(
                    {
                        "type": "websocket",
                        "path": "/ws",
                        "headers": [(b"origin", b"http://127.0.0.1:8080"), (b"host", b"127.0.0.1:8080")],
                    },
                    recv_seq,
                    send_ok,
                )
                self.assertEqual(out[0]["type"], "websocket.accept")
                import json
                sub_payload = json.loads(out[1]["text"])
                self.assertEqual(sub_payload["event"], "SUBSCRIBED")
                seen_ids.append(sub_payload["client_id"])
                self.assertEqual(json.loads(out[2]["text"])["event"], "PONG")

            self.assertEqual(len(seen_ids), 2)
            self.assertNotEqual(seen_ids[0], seen_ids[1])

        asyncio.run(_run_ws())

    def test_invalid_bearer_token_returns_401(self) -> None:
        res = self.client.request(
            "POST",
            "/api/sequences",
            payload={"entity_id": "S", "name": "S", "entity_type": "primer", "sequence": "ATGC"},
            headers={"Authorization": "Bearer totally-bogus-token"},
        )
        self.assertEqual(res["status_code"], 401)

    def test_approvals_request_changes_blocks_role_spoofing(self) -> None:
        self.client.post(
            "/api/v1/approvals/submit",
            payload={"entry_id": "ENT-RC-1", "policy": "PEER_REVIEW"},
            headers={"Authorization": "Bearer token-active-researcher"},
        )
        # Rotation student lacks PERM_AUDIT_VERIFY -> 403 even if trying to pass reviewer_role
        res = self.client.post(
            "/api/v1/approvals/request-changes",
            payload={
                "entry_id": "ENT-RC-1",
                "reviewer_id": "pi_admin",
                "reviewer_role": "pi_admin",
                "revision_comments": "Spoofed review",
            },
            headers={"Authorization": "Bearer token-rotation-student"},
        )
        self.assertEqual(res["status_code"], 403)

    def test_approvals_production_mode_locks_reviewer_id_to_current_user(self) -> None:
        old_env = os.environ.get("BIOLABCALC_ENV")
        try:
            os.environ["BIOLABCALC_ENV"] = "production"
            self.client.post(
                "/api/v1/approvals/submit",
                payload={"entry_id": "ENT-PROD-1", "policy": "PEER_REVIEW"},
                headers={"Authorization": "Bearer token-active-researcher"},
            )
            # active_researcher cannot sign their own PEER_REVIEW entry by spoofing reviewer_id
            res = self.client.post(
                "/api/v1/approvals/sign",
                payload={"entry_id": "ENT-PROD-1", "reviewer_id": "pi_admin", "reviewer_role": "pi_admin"},
                headers={"Authorization": "Bearer token-active-researcher"},
            )
            self.assertEqual(res["status_code"], 403)
        finally:
            if old_env is not None:
                os.environ["BIOLABCALC_ENV"] = old_env
            else:
                os.environ.pop("BIOLABCALC_ENV", None)

    def test_authenticated_researcher_can_mutate_all_newly_protected_routes(self) -> None:
        hdrs = {"Authorization": "Bearer token-active-researcher"}
        self.assertEqual(
            self.client.post(
                "/api/sequences",
                payload={"entity_id": "SEQ-OK-1", "name": "Primer", "entity_type": "primer", "sequence": "ATGCGTAC"},
                headers=hdrs,
            )["status_code"],
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/nanodrop/record",
                payload={"sample_name": "DNA-1", "a260": 1.8, "a280": 0.95, "sample_type": "dsdna"},
                headers=hdrs,
            )["status_code"],
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/in-vivo/strains",
                payload={"name": "C57BL/6J"},
                headers=hdrs,
            )["status_code"],
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/theme",
                payload={"theme": "minimal-slate"},
                headers=hdrs,
            )["status_code"],
            200,
        )


if __name__ == "__main__":
    unittest.main()
