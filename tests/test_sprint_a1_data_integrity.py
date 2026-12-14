from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static"
RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}


class TestSprintA1DataIntegrity(unittest.TestCase):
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

    def test_v1_inventory_prefix_volume_units_and_422_ambiguous_guard(self) -> None:
        # Canonical volume_value + volume_unit conversions across L, mL, nL, uL
        r_ml = self.client.post(
            "/api/v1/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "A5",
                "sample_name": "50mL_Stock_Buffer",
                "volume_value": 50.0,
                "volume_unit": "mL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_ml["status_code"], 200)
        self.assertAlmostEqual(r_ml["json"]["tube"]["volume_ul"], 50_000.0)
        self.assertEqual(r_ml["json"]["tube"]["volume_unit"], "mL")

        r_l = self.client.post(
            "/api/v1/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "A6",
                "sample_name": "HalfLiter_PBS",
                "volume_value": 0.5,
                "volume_unit": "L",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_l["status_code"], 200)
        self.assertAlmostEqual(r_l["json"]["tube"]["volume_ul"], 500_000.0)
        self.assertEqual(r_l["json"]["tube"]["volume_unit"], "L")

        r_nl = self.client.post(
            "/api/v1/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "A7",
                "sample_name": "Nanoliter_Dispense",
                "volume_value": 500.0,
                "volume_unit": "nL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_nl["status_code"], 200)
        self.assertAlmostEqual(r_nl["json"]["tube"]["volume_ul"], 0.5)

        # Aliquot endpoint supports canonical volume_value + volume_unit conversion too
        r_aliq = self.client.post(
            "/api/v1/inventory/tubes/aliquots",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slots": ["B5", "B6"],
                "sample_name": "Batch_mL_Aliquot",
                "volume_value": 1.25,
                "volume_unit": "mL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_aliq["status_code"], 200)
        for t in r_aliq["json"]["tubes"]:
            self.assertAlmostEqual(t["volume_ul"], 1250.0)
            self.assertEqual(t["volume_unit"], "mL")

        # Ambiguous mixed legacy volume_ul + non-uL volume_unit must fail with HTTP 422
        r_ambig = self.client.post(
            "/api/v1/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "A8",
                "sample_name": "AmbiguousTube",
                "volume_ul": 50.0,
                "volume_unit": "mL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_ambig["status_code"], 422)
        self.assertEqual(r_ambig["json"]["code"], "ambiguous_volume_payload")

        r_ambig_aliq = self.client.post(
            "/api/v1/inventory/tubes/aliquots",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slots": ["B7"],
                "sample_name": "AmbiguousAliq",
                "volume_each_ul": 10.0,
                "volume_unit": "L",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(r_ambig_aliq["status_code"], 422)

    def test_concentration_roundtrip_and_box_grid_exposure(self) -> None:
        placed = self.client.post(
            "/api/v1/inventory/tubes",
            payload={
                "box_id": "BOX-T7RNAP-01",
                "slot": "C3",
                "sample_name": "Purified_Polymerase",
                "concentration_value": 2.5,
                "concentration_unit": "mg/mL",
                "volume_value": 200.0,
                "volume_unit": "uL",
            },
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(placed["status_code"], 200)
        tube = placed["json"]["tube"]
        self.assertAlmostEqual(tube["concentration_value"], 2.5)
        self.assertEqual(tube["concentration_unit"], "mg/mL")

        grid = self.client.get("/api/v1/inventory/boxes/BOX-T7RNAP-01/grid")
        self.assertEqual(grid["status_code"], 200)
        box_grid = grid["json"].get("box_grid") or grid["json"]
        flat_cells = [cell for row in box_grid["grid"] for cell in row]
        c3 = next(c for c in flat_cells if c["slot"] == "C3")
        self.assertAlmostEqual(c3["tube"]["concentration_value"], 2.5)
        self.assertEqual(c3["tube"]["concentration_unit"], "mg/mL")

        # Update freeze-thaw cycles via PATCH /api/v1/inventory/tubes/{id} and verify reload persistence
        patched = self.client.request(
            "PATCH",
            f"/api/v1/inventory/tubes/{tube['tube_id']}",
            payload={"freeze_thaw_cycles": 3},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(patched["status_code"], 200)
        self.assertEqual(patched["json"]["tube"]["freeze_thaw_cycles"], 3)

    def test_no_double_v1_prefix_in_api_client_js(self) -> None:
        api_js = (STATIC_ROOT / "api_client.js").read_text(encoding="utf-8")
        self.assertNotIn("/api/v1/v1", api_js)
        self.assertNotIn("'/v1/", api_js)
        self.assertNotIn("`/v1/", api_js)
        self.assertIn("'/approvals/submit'", api_js)
        self.assertIn("'/custom-experiments/templates'", api_js)
        self.assertIn("'/in-vivo/studies'", api_js)

    def test_frontend_sprint_a1_behavior_in_node_runtime(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available on PATH")

        api_client_url = (STATIC_ROOT / "api_client.js").resolve().as_uri()
        freezer_grid_url = (STATIC_ROOT / "freezer_grid.js").resolve().as_uri()

        js_script = f"""
import assert from 'node:assert/strict';

function makeElement(tag = 'div', id = null) {{
  const el = {{
    tagName: String(tag).toUpperCase(),
    id: id || '',
    className: '',
    value: '',
    textContent: '',
    innerHTML: '',
    style: {{ cssText: '' }},
    dataset: {{}},
    attrs: {{}},
    children: [],
    listeners: {{}},
    classList: {{
      _set: new Set(),
      add(...cs) {{ cs.forEach((c) => this._set.add(c)); }},
      remove(...cs) {{ cs.forEach((c) => this._set.delete(c)); }},
      toggle(c, force) {{
        if (force === true) this._set.add(c);
        else if (force === false) this._set.delete(c);
        else if (this._set.has(c)) this._set.delete(c);
        else this._set.add(c);
      }},
      contains(c) {{ return this._set.has(c); }},
    }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return this.attrs[k] ?? null; }},
    appendChild(child) {{ this.children.push(child); return child; }},
    remove() {{}},
    focus() {{}},
    addEventListener(ev, fn) {{ (this.listeners[ev] ||= []).push(fn); }},
    querySelector(sel) {{
      if (this._queryMap && sel in this._queryMap) return this._queryMap[sel];
      for (const c of this.children) {{
        if (c.id && `#${{c.id}}` === sel) return c;
        if (c.className && c.className.split(/\\s+/).map((x) => `.${{x}}`).includes(sel)) return c;
        const nested = c.querySelector ? c.querySelector(sel) : null;
        if (nested) return nested;
      }}
      return null;
    }},
    querySelectorAll(sel) {{
      const out = [];
      if (this._queryAllMap && sel in this._queryAllMap) return this._queryAllMap[sel];
      const walk = (node) => {{
        for (const c of (node.children || [])) {{
          if (sel.startsWith('[data-qp-vol]') && c.attrs && 'data-qp-vol' in c.attrs) out.push(c);
          walk(c);
        }}
      }};
      walk(this);
      return out;
    }},
  }};
  return el;
}}

const container = makeElement('div', 'grid-root');
const drawerBody = makeElement('div');
drawerBody.className = 'drawer-body';
const drawerTitle = makeElement('div');
drawerTitle.className = 'drawer-title';
const drawer = makeElement('aside', 'drawer');
drawer.appendChild(drawerTitle);
drawer.appendChild(drawerBody);

const head = makeElement('head');
const body = makeElement('body');
const styleEl = makeElement('style');
globalThis.document = {{
  head,
  body,
  activeElement: null,
  getElementById(id) {{
    if (id === 'grid-root') return container;
    if (id === 'drawer') return drawer;
    if (id === 'freezer-grid-accessible-styles') return null;
    return null;
  }},
  createElement(tag) {{ return makeElement(tag); }},
  addEventListener() {{}},
  removeEventListener() {{}},
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.window = {{}};

const {{ ELNApiClient }} = await import({json.dumps(api_client_url)});
const {{ FreezerGrid }} = await import({json.dumps(freezer_grid_url)});

// 1. Verify ELNApiClient builds /api/v1/* without /v1/v1
const client = new ELNApiClient({{
  baseUrl: '',
  apiPrefix: '/api/v1',
  fetchImpl: async (url) => ({{ ok: true, status: 200, headers: {{ get: () => 'application/json' }}, json: async () => ({{ url }}) }})
}});
for (const path of ['/inventory/tubes', '/approvals/submit', '/custom-experiments/templates', '/in-vivo/studies', '/purchases', '/logs', '/reports/progress']) {{
  const built = client._buildUrl(path);
  assert.ok(!built.includes('/api/v1/v1'), `Double prefix in ${{built}}`);
}}
const approvalCall = await client.requestApproval({{ entry_id: 'E1' }});
assert.equal(approvalCall.url, '/api/v1/approvals/submit');

// 2. Verify FreezerGrid unit formatting, nested hierarchy parsing, concentration mapping, lineage unwrapping & moveTube
const calls = [];
const mockApi = {{
  async getBoxGrid(id) {{
    return {{
      box_id: id,
      box_label: 'Live Box 1',
      dimensions: '9x9',
      grid: [[{{
        slot: 'A1',
        tube: {{
          tube_id: 'T-50ML',
          sample_name: '50mL Tris Stock',
          sample_type: 'Buffer',
          concentration_value: 2.5,
          concentration_unit: 'mg/mL',
          volume_ul: 50000,
          volume_unit: 'mL',
          freeze_thaw_cycles: 1,
          max_freeze_thaw: 5,
        }}
      }}]]
    }};
  }},
  async getHierarchy() {{
    return {{
      status: 'success',
      hierarchy: [{{
        room_id: 'RM-1',
        units: [{{
          unit_id: 'U-1',
          racks: [{{
            rack_id: 'RK-1',
            boxes: [{{ box_id: 'BOX-1', box_label: 'Live Box 1' }}, {{ box_id: 'BOX-2', box_label: 'Enzyme Box' }}]
          }}]
        }}]
      }}]
    }};
  }},
  async updateTube(tubeId, payload) {{
    calls.push(['updateTube', tubeId, payload]);
    return {{ status: 'success', tube: {{ tube_id: tubeId, freeze_thaw_cycles: payload.freeze_thaw_cycles }} }};
  }},
  async moveTube(tubeId, payload) {{
    calls.push(['moveTube', tubeId, payload]);
    return {{ status: 'success' }};
  }},
  async placeTube(payload) {{
    calls.push(['placeTube', payload]);
    return {{ status: 'success', tube: payload }};
  }},
  async getTubeLineage(tubeId) {{
    return {{
      status: 'success',
      lineage: {{
        campaign: {{ campaign_id: 'CMP-1', name: 'SELEX 2026' }},
        daily_entry: {{ entry_id: 'DAY-4', title: 'Prep Day 4' }},
        construct: {{ construct_id: 'C-T7', name: 'T7_WT' }},
        fraction_pool: {{ pool_id: 'POOL-9' }},
        nanodrop_id: 'ND-77',
        tube: {{ composition_summary: '50 mM Tris pH 8.0' }},
      }}
    }};
  }}
}};

const fg = new FreezerGrid('grid-root', {{ drawerElement: 'drawer', apiClient: mockApi, activeBoxId: 'BOX-1' }});
await fg.hydrateFromBackend('BOX-1');

assert.equal(fg._boxCatalog.length, 2, 'Expected nested hierarchy boxes');
const loadedTube = fg.activeBox.tubes.get('A1');
assert.equal(loadedTube.concentration, 2.5);
assert.equal(loadedTube.concentrationUnits, 'mg/mL');
assert.equal(fg.formatTubeVolume(50000, 'mL'), '50 mL');
assert.equal(fg.formatTubeVolume(500000, 'L'), '0.5 L');

// Check lineage unwrapping + snake_case rendering
fg._handleSlotClick('A1');
await new Promise((r) => setTimeout(r, 10));
assert.ok(drawerBody.innerHTML.includes('50 mL'), 'Drawer must format 50000 uL in mL as 50 mL');
assert.ok(drawerBody.innerHTML.includes('2.5 mg/mL'), 'Drawer must show 2.5 mg/mL concentration');
assert.ok(drawerBody.innerHTML.includes('SELEX 2026'), 'Lineage chain must unwrap resp.lineage.campaign.name');
assert.ok(drawerBody.innerHTML.includes('ND-77'), 'Lineage chain must render nanodrop_id');

// Check persistent moveTube in-place state update
await fg.moveTube('T-50ML', 'BOX-1', 'D4');
assert.equal(fg.activeBox.tubes.get('A1'), undefined);
assert.equal(fg.activeBox.tubes.get('D4').boxPosition, 'D4');

// Check storeTube transmits concentration_value/concentration_unit & volume_value
fg.storeTube('C2', {{
  tubeId: 'T-NEW',
  sampleName: 'GST_Enzyme',
  sampleType: 'Enzyme',
  concentration: 3.2,
  concentrationUnits: 'mg/mL',
  volumeUl: 50000,
  volumeUnit: 'mL'
}});
const placeCall = calls.find((c) => c[0] === 'placeTube');
assert.ok(placeCall);
assert.equal(placeCall[1].concentration_value, 3.2);
assert.equal(placeCall[1].concentration_unit, 'mg/mL');
assert.equal(placeCall[1].volume_value, 50);
assert.equal(placeCall[1].volume_unit, 'mL');
"""

        with tempfile.TemporaryDirectory() as tmpdir:
            script_path = Path(tmpdir) / "check_a1.mjs"
            script_path.write_text(js_script, encoding="utf-8")
            proc = subprocess.run(
                [node_bin, str(script_path)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
