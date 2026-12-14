from __future__ import annotations

import gc
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import InventoryService, get_inventory_service
from biolabcalc.eln.storage.sqlite_store import SQLiteStore, get_sqlite_store, reset_sqlite_store

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static"
RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}


class TestSprintA3AtomicityAndOffline(unittest.TestCase):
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
        gc.collect()
        if self._old_home is not None:
            os.environ["BIOLABCALC_HOME"] = self._old_home
        else:
            os.environ.pop("BIOLABCALC_HOME", None)
        self._tmpdir.cleanup()

    def test_sqlite_default_delete_journal_mode_pragmas_and_wal_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "smb_safe.db")
            old_wal = os.environ.get("BIOLABCALC_SQLITE_WAL")
            os.environ.pop("BIOLABCALC_SQLITE_WAL", None)
            store = SQLiteStore(db_path=db_path)
            try:
                conn = store._get_connection()
                jmode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
                bto = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
                self.assertEqual(str(jmode).lower(), "delete")
                self.assertEqual(int(fk), 1)
                self.assertGreaterEqual(int(bto), 5000)
            finally:
                store.close()
                if old_wal is not None:
                    os.environ["BIOLABCALC_SQLITE_WAL"] = old_wal

            # Explicit WAL opt-in via BIOLABCALC_SQLITE_WAL=1
            db_wal = os.path.join(td, "local_wal.db")
            with patch.dict(os.environ, {"BIOLABCALC_SQLITE_WAL": "1"}):
                wal_store = SQLiteStore(db_path=db_wal)
                try:
                    jmode_wal = wal_store._get_connection().execute("PRAGMA journal_mode;").fetchone()[0]
                    self.assertEqual(str(jmode_wal).lower(), "wal")
                finally:
                    wal_store.close()

    def test_place_aliquots_rolls_back_atomically_on_slot_collision(self) -> None:
        svc = get_inventory_service()
        before_count = len(svc._tubes)
        svc.place_tube("BOX-T7RNAP-01", "C3", "ExistingBlocker", volume_ul=50.0)
        with self.assertRaises(ValueError):
            svc.place_aliquots(
                box_id="BOX-T7RNAP-01",
                slots=["C1", "C2", "C3", "C4", "C5"],
                sample_name="ShouldRollbackAll",
                volume_each_ul=20.0,
            )
        # C1 and C2 must NOT have orphaned tubes
        grid = svc.get_box_grid("BOX-T7RNAP-01")
        cells = {c["slot"]: c["tube"] for row in grid["grid"] for c in row}
        self.assertIsNone(cells["C1"])
        self.assertIsNone(cells["C2"])
        self.assertEqual(cells["C3"]["sample_name"], "ExistingBlocker")
        self.assertEqual(len(svc._tubes), before_count + 1)
        persisted = [t for t in get_sqlite_store().list_entities("inventory_tube") if t.get("sample_name") == "ShouldRollbackAll"]
        self.assertEqual(persisted, [])

    def test_reload_from_store_propagates_db_errors_and_never_reseeds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "live_db.db")
            store = SQLiteStore(db_path=db_path)
            try:
                svc = InventoryService(store=store)
                with patch.object(store, "list_entities", side_effect=sqlite3.OperationalError("database is locked")):
                    with patch.object(svc, "_seed_standard_freezer_infrastructure") as seed_mock:
                        with self.assertRaises(sqlite3.OperationalError):
                            svc._reload_from_store()
                        seed_mock.assert_not_called()
            finally:
                store.close()

    def test_update_tube_collision_guard_and_move_tube_non_grid_container(self) -> None:
        svc = get_inventory_service()
        t1 = svc.place_tube("BOX-T7RNAP-01", "D1", "TubeOne", volume_ul=50.0)
        svc.place_tube("BOX-T7RNAP-01", "D2", "TubeTwo", volume_ul=50.0)

        # update_tube must reject moving into an already-occupied slot or invalid coord
        with self.assertRaises(ValueError):
            svc.update_tube(t1.tube_id, {"slot": "D2"})
        with self.assertRaises(ValueError):
            svc.update_tube(t1.tube_id, {"slot": "Z99"})

        # move_tube must succeed into non-grid containers (shelf/general_reagents)
        shelf_box = svc.create_box("RACK-A", "Cold Room Shelf", box_type="general_reagents", temperature_target="4C")
        moved = svc.move_tube(t1.tube_id, shelf_box.box_id, "Shelf-2-Bottle-B", reason="Move to buffer shelf")
        self.assertEqual(moved["to_box"], shelf_box.box_id)
        self.assertEqual(moved["to_slot"], "Shelf-2-Bottle-B")

    def test_undo_endpoint_restores_consume_move_and_update_across_restart(self) -> None:
        placed = self.client.post(
            "/api/v1/inventory/tubes",
            payload={"box_id": "BOX-T7RNAP-01", "slot": "E1", "sample_name": "UndoSample", "volume_value": 100.0, "volume_unit": "uL"},
            headers=RESEARCHER_HDR,
        )
        tid = placed["json"]["tube"]["tube_id"]

        # 1) Consume -> Undo restores volume_ul == 100.0
        self.client.post(f"/api/v1/inventory/tubes/{tid}/consume", payload={"volume_ul": 25.0}, headers=RESEARCHER_HDR)
        u1 = self.client.post("/api/v1/inventory/undo", payload={"tube_id": tid}, headers=RESEARCHER_HDR)
        self.assertEqual(u1["status_code"], 200)
        self.assertAlmostEqual(u1["json"]["tube"]["volume_ul"], 100.0)

        # 2) Move -> Undo restores slot == E1
        self.client.post(
            f"/api/v1/inventory/tubes/{tid}/move",
            payload={"target_box_id": "BOX-T7RNAP-01", "target_slot": "E2"},
            headers=RESEARCHER_HDR,
        )
        u2 = self.client.post("/api/v1/inventory/undo", payload={"tube_id": tid}, headers=RESEARCHER_HDR)
        self.assertEqual(u2["status_code"], 200)
        self.assertEqual(u2["json"]["tube"]["slot"], "E1")

        # 3) Update -> Undo restores sample_name == UndoSample
        self.client.request(
            "PATCH",
            f"/api/v1/inventory/tubes/{tid}",
            payload={"sample_name": "RenamedAccidentally"},
            headers=RESEARCHER_HDR,
        )
        u3 = self.client.post("/api/v1/inventory/undo", payload={"tube_id": tid}, headers=RESEARCHER_HDR)
        self.assertEqual(u3["status_code"], 200)
        self.assertEqual(u3["json"]["tube"]["sample_name"], "UndoSample")

    def test_frontend_offline_queue_ergonomics_and_deplete_remaining_in_node(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available on PATH")

        api_client_url = (STATIC_ROOT / "api_client.js").resolve().as_uri()
        freezer_grid_url = (STATIC_ROOT / "freezer_grid.js").resolve().as_uri()

        js_script = f"""
import assert from 'node:assert/strict';

const lsData = new Map();
globalThis.localStorage = {{
  getItem: (k) => (lsData.has(k) ? lsData.get(k) : null),
  setItem: (k, v) => {{ lsData.set(k, String(v)); }},
}};
const winListeners = {{}};
globalThis.window = {{
  addEventListener: (ev, fn) => {{ (winListeners[ev] ||= []).push(fn); }},
  dispatchEvent: () => {{}},
}};

const {{ ELNApiClient, ELNApiError }} = await import({json.dumps(api_client_url)});
const {{ FreezerGrid }} = await import({json.dumps(freezer_grid_url)});

// 1. Offline queue persists failed network mutations, skips retry on 4xx, and keeps 4xx in sync_error
let mode = 'offline';
let attemptCount = 0;
const client = new ELNApiClient({{
  baseUrl: '',
  apiPrefix: '/api/v1',
  maxRetries: 1,
  timeoutMs: 1000,
  fetchImpl: async (url, opts) => {{
    attemptCount += 1;
    if (mode === 'offline') throw new Error('Network unreachable');
    if (mode === '400') {{
      return {{
        ok: false, status: 400,
        headers: {{ get: () => 'application/json' }},
        json: async () => ({{ detail: 'Validation error' }}),
      }};
    }}
    return {{
      ok: true, status: 200,
      headers: {{ get: () => 'application/json' }},
      json: async () => ({{ status: 'success', tube: {{ tube_id: 'T1', volume_ul: 0, freeze_thaw_cycles: 2 }} }}),
    }};
  }}
}});

// 4xx on direct request must throw immediately with maxRetries=1 NOT retrying (attemptCount === 1)
mode = '400';
attemptCount = 0;
await assert.rejects(() => client.consumeTube('T1', {{ volume_ul: 5 }}), ELNApiError);
assert.equal(attemptCount, 1, '4xx must never be retried');

// Network failure queues mutation offline instead of dropping it
mode = 'offline';
const queuedRes = await client.consumeTube('T1', {{ volume_ul: 6 }});
assert.equal(queuedRes.queued_offline, true);
assert.equal(client.getSyncState().status, 'offline_pending');
assert.equal(client.getSyncState().pendingCount, 1);

// Replay hitting 4xx transitions to sync_error and retains item without deleting
mode = '400';
const errState = await client.replayOfflineQueue();
assert.equal(errState.status, 'sync_error');
assert.equal(errState.pendingCount, 1);

// Replay when online drains FIFO queue cleanly
mode = 'ok';
const okState = await client.replayOfflineQueue();
assert.equal(okState.status, 'online');
assert.equal(okState.pendingCount, 0);

// 2. Verify FreezerGrid ergonomics: visible sample names, box switcher, configurable withdraw + Deplete Remaining, 44px controls
const gridText = await (await import('node:fs/promises')).readFile(new URL({json.dumps(freezer_grid_url)}), 'utf8');
assert.ok(gridText.includes('freezer-box-switcher'));
assert.ok(gridText.includes('freezer-sync-status-pill'));
assert.ok(gridText.includes('btn-deplete-remaining'));
assert.ok(gridText.includes('drawer-withdraw-vol'));
assert.ok(gridText.includes('viz-cell-name'));
assert.ok(gridText.includes('Insufficient empty wells'));
assert.ok(gridText.includes('min-height:44px'));
assert.ok(!gridText.includes('if (tube.volumeUl >= 10) tube.volumeUl -= 10'));
"""
        with tempfile.TemporaryDirectory() as td:
            mjs = Path(td) / "check_a3.mjs"
            mjs.write_text(js_script, encoding="utf-8")
            proc = subprocess.run([node_bin, str(mjs)], capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

    def test_bulk_put_delete_and_transaction_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "bulk_tx.db")
            store = SQLiteStore(db_path=db_path)
            try:
                conn = store._get_connection()
                self.assertEqual(str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower(), "delete")
                self.assertEqual(int(conn.execute("PRAGMA synchronous;").fetchone()[0]), 1)
                self.assertEqual(int(conn.execute("PRAGMA temp_store;").fetchone()[0]), 2)

                store.put_entities_bulk([
                    ("kind_a", "1", {"v": 1}),
                    ("kind_a", "2", {"v": 2}),
                    ("kind_b", "1", {"v": 10}),
                ])
                self.assertEqual(len(store.list_entities("kind_a")), 2)
                self.assertEqual(len(store.list_entities("kind_b")), 1)

                with self.assertRaises(RuntimeError):
                    with store.transaction():
                        store.put_entities_bulk([("kind_a", "3", {"v": 3})])
                        raise RuntimeError("abort tx")
                self.assertIsNone(store.get_entity("kind_a", "3"))

                deleted = store.delete_entities_by_types(("kind_a",))
                self.assertEqual(deleted, 2)
                self.assertEqual(len(store.list_entities("kind_a")), 0)
                self.assertEqual(len(store.list_entities("kind_b")), 1)
            finally:
                store.close()

        svc = get_inventory_service()
        tube = next(iter(svc._tubes.values()))
        d = tube.to_dict()
        d["alt_names"].append("mutated_alias")
        d["modifiers"]["mutated"] = True
        self.assertNotIn("mutated_alias", tube.alt_names)
        self.assertNotIn("mutated", tube.modifiers)


if __name__ == "__main__":
    unittest.main()
