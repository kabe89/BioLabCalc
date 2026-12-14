from __future__ import annotations

import datetime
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
from biolabcalc.inventory_analytics import (
    compute_burndown_forecast,
    compute_expiry_horizon,
    export_analytics_png,
    render_analytics_svg_bundle,
)
from biolabcalc.inventory_visualizer import (
    OKABE_ITO_SAMPLE_PALETTE,
    SAMPLE_TYPE_PALETTE,
    VESSEL_ASSET_MAP,
    BoxVisualSummary,
    TubeVolumeGauge,
    build_visual_snapshot,
    compute_tube_volume_gauge,
    export_box_map_png,
    render_inventory_workbench_html,
    render_tube_svg,
)
from biolabcalc.lab_profiles import (
    VALID_LAYOUT_GEOMETRIES,
    VALID_QUANTITY_MODES,
    validate_geometry_spec,
)
from biolabcalc.tube_inventory import (
    VALID_TUBE_TYPES,
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
)

try:
    import matplotlib  # noqa: F401
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static"


class TestSprintA2VisualWiring(unittest.TestCase):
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

    def test_live_visual_analytics_profiles_and_layout_endpoints(self) -> None:
        vs = self.client.get("/api/v1/inventory/visual-summary?q=T7")
        self.assertEqual(vs["status_code"], 200)
        summary = vs["json"]["summary"]
        self.assertIsInstance(summary["matching_tube_ids"], list)
        self.assertGreaterEqual(len(summary["units"]), 1)
        unit0 = summary["units"][0]
        self.assertIsInstance(unit0["matching_tube_ids"], list)
        self.assertIn("racks", unit0)
        if unit0["racks"]:
            rk0 = unit0["racks"][0]
            self.assertIn("shelf_level", rk0)
            self.assertIn("boxes", rk0)
            if rk0["boxes"]:
                self.assertIn("container_asset", rk0["boxes"][0])

        layout = self.client.get(f"/api/v1/inventory/units/{unit0['unit_id']}/layout")
        self.assertEqual(layout["status_code"], 200)
        self.assertIn("racks", layout["json"]["layout"])

        for ep in ("/api/v1/inventory/analytics", "/api/v1/inventory/visual/analytics"):
            ana = self.client.get(ep)
            self.assertEqual(ana["status_code"], 200)
            self.assertIn("charts", ana["json"]["analytics"])
            self.assertIn("burndown_svg", ana["json"]["analytics"]["charts"])

        prof = self.client.get("/api/v1/inventory/profiles")
        self.assertEqual(prof["status_code"], 200)
        self.assertIn("profiles", prof["json"])

    def test_distinct_unit_ids_alumni_count_racks_protein_ft_and_vessel_parity(self) -> None:
        b80 = FreezerBoxSpec(
            box_id="B-80",
            box_label="Shared Freezer ULT",
            freezer_name="Lab Main Freezer",
            box_type="9x9",
            storage_temp="-80C",
            rack_or_shelf="Rack 2",
        )
        b20 = FreezerBoxSpec(
            box_id="B-20",
            box_label="Shared Freezer -20",
            freezer_name="Lab Main Freezer",
            box_type="Cryo-EM UniPuck",
            storage_temp="-20C",
            rack_or_shelf="Shelf 1",
        )
        t_prot = TubeRecord(
            tube_id="T-PROT",
            sample_name="Recombinant_Protein_Stock",
            sample_type="Protein",
            box_id="B-80",
            slot="A1",
            volume_ul=100.0,
            freeze_thaw_cycles=3,
            custom_fields={"owner_has_left_lab": True},
        )
        inv = TubeInventory(boxes=(b80, b20), tubes=(t_prot,))
        snap = build_visual_snapshot(inv, query="Recombinant")

        self.assertEqual(snap.total_units, 2)
        unit_ids = [u.unit_id for u in snap.units]
        self.assertEqual(len(set(unit_ids)), 2)

        u80 = next(u for u in snap.units if u.unit_type == "-80C")
        self.assertEqual(u80.alumni_count, 1)
        self.assertEqual(u80.matching_tube_ids, ("T-PROT",))
        self.assertEqual(len(u80.racks), 1)
        self.assertEqual(u80.racks[0].shelf_level, 2)
        self.assertEqual(u80.racks[0].boxes[0].container_asset, "box_cryo_9x9_blue.svg")

        u20 = next(u for u in snap.units if u.unit_type == "-20C")
        self.assertEqual(u20.racks[0].boxes[0].container_asset, "container_cryo_puck_16.svg")

        gauge = compute_tube_volume_gauge(t_prot, quantity_mode="mass_mg")
        self.assertEqual(gauge.freeze_thaw_risk, "critical")
        self.assertEqual(gauge.max_freeze_thaw, 3)
        self.assertEqual(gauge.quantity_mode, "mass_mg")

        for k in VESSEL_ASSET_MAP:
            self.assertIn(k, VALID_TUBE_TYPES, msg=f"Missing from VALID_TUBE_TYPES: {k}")

        self.assertIn("Cryo Grid", SAMPLE_TYPE_PALETTE)
        self.assertIn("Cryo Grid", OKABE_ITO_SAMPLE_PALETTE)
        self.assertIn("general_reagents", VALID_LAYOUT_GEOMETRIES)
        self.assertEqual(validate_geometry_spec("general_reagents")[0], "general_reagents")
        for mode in VALID_QUANTITY_MODES:
            g_mode = compute_tube_volume_gauge(t_prot, quantity_mode=mode)
            self.assertTrue(bool(g_mode.quantity_display))

        svg = render_tube_svg(gauge, colorblind_safe=False)
        self.assertIn("blc-sample-liquid", svg)
        self.assertIn("--blc-cb:", svg)
        html_out = render_inventory_workbench_html(snap)
        self.assertIn("--blc-liquid-fill: var(--blc-cb)", html_out)
        self.assertIn("applySampleThemePalette", html_out)

    def test_analytics_ols_monotonic_burndown_unknown_expiry_and_no_150_clipping(self) -> None:
        tube_fast = TubeRecord(
            tube_id="T-FAST",
            sample_name="Rapidly_Used_Enzyme",
            sample_type="Enzyme",
            box_id="B1",
            slot="A1",
            volume_ul=30.0,
            initial_volume_ul=500.0,
            freeze_thaw_cycles=14,
            date_made="2026-01-01",
            expiration_date="",
        )
        # Noisy multi-point curve (not pure first/last endpoints)
        forecast = compute_burndown_forecast(
            tube_fast,
            [(0.0, 100.0), (1.0, 90.0), (2.0, 80.0), (3.0, 70.0), (4.0, 60.0)],
        )
        self.assertAlmostEqual(forecast.daily_burn_rate_ul, 10.0, places=3)
        self.assertIsNotNone(forecast.days_until_dead)
        self.assertLess(forecast.days_until_dead, 3.5)
        xs = [pt[0] for pt in forecast.points]
        self.assertEqual(xs, sorted(xs))

        # Expiry buckets separate unknown from beyond_90_days
        ref = datetime.date(2026, 6, 1)
        t_unknown = TubeRecord(tube_id="T-UNK", sample_name="NoExpiry", volume_ul=50.0, expiration_date=None)
        t_bad = TubeRecord(tube_id="T-BAD", sample_name="BadExpiry", volume_ul=50.0, expiration_date="not-a-date")
        t_far = TubeRecord(tube_id="T-FAR", sample_name="FarExpiry", volume_ul=50.0, expiration_date="2027-06-01")
        horizon = compute_expiry_horizon(TubeInventory(tubes=(t_unknown, t_bad, t_far)), reference_date=ref)
        self.assertEqual(horizon.beyond_90_days, 1)
        self.assertEqual(set(horizon.unknown_expiry), {"T-UNK", "T-BAD"})

        # Over 150 tubes & >10 freeze-thaw cycles should all plot cleanly
        many_tubes = tuple(
            TubeRecord(
                tube_id=f"T-{i:03d}",
                sample_name=f"Sample {i}",
                box_id="B-BIG",
                slot=f"A{(i % 9) + 1}",
                volume_ul=200.0 if i else 25.0,
                initial_volume_ul=500.0,
                freeze_thaw_cycles=16 if i == 155 else (i % 6),
                expiration_date="",
            )
            for i in range(160)
        )
        big_inv = TubeInventory(
            boxes=(FreezerBoxSpec(box_id="B-BIG", box_label="Big Box", freezer_name="F1"),),
            tubes=many_tubes,
        )
        charts = render_analytics_svg_bundle(big_inv, theme="minimal-slate")
        self.assertEqual(charts["freeze_thaw_svg"].count("<circle "), 160)
        self.assertIn("16 F/T", charts["freeze_thaw_svg"])
        self.assertIn("Unknown", charts["expiry_svg"])

    @unittest.skipIf(not HAS_MATPLOTLIB, "matplotlib not installed")
    def test_png_exports_large_row_aa_zero_padded_slot_and_4panel_dark_theme(self) -> None:
        g_a01 = TubeVolumeGauge(
            tube_id="T1",
            sample_name="Very_Long_T7_RNA_Polymerase_Batch_2026",
            sample_type="Enzyme",
            slot="A01",
            volume_ul=500.0,
            fill_fraction=0.5,
        )
        g_aa1 = TubeVolumeGauge(
            tube_id="T2",
            sample_name="Bottom_Row_Control",
            sample_type="Buffer",
            slot="AB2",
            volume_ul=800.0,
            fill_fraction=0.8,
        )
        box = BoxVisualSummary(
            box_id="B-LARGE",
            box_label="28-Row Custom Matrix",
            box_type="28x3",
            rows=28,
            cols=3,
            occupied_slots=2,
            total_slots=84,
            gauges=(g_a01, g_aa1),
        )
        inv = TubeInventory(
            boxes=(FreezerBoxSpec(box_id="B-1", box_label="Box 1", freezer_name="-80"),),
            tubes=(
                TubeRecord(
                    tube_id="T1",
                    sample_name="Pol",
                    sample_type="Enzyme",
                    box_id="B-1",
                    slot="A1",
                    volume_ul=120.0,
                    initial_volume_ul=500.0,
                    date_made="2026-01-01",
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as td:
            box_png = export_box_map_png(box, os.path.join(td, "large_box.png"))
            self.assertTrue(os.path.exists(box_png))
            self.assertGreater(os.path.getsize(box_png), 1000)

            for theme in ("minimal-light", "minimal-slate"):
                ana_png = export_analytics_png(inv, os.path.join(td, f"ana_{theme}.png"), theme=theme)
                self.assertTrue(os.path.exists(ana_png))
                self.assertGreater(os.path.getsize(ana_png), 1000)

    def test_frontend_sprint_a2_visualizer_in_node_runtime(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available on PATH")

        api_client_url = (STATIC_ROOT / "api_client.js").resolve().as_uri()
        viz_url = (STATIC_ROOT / "freezer_visualizer.js").resolve().as_uri()
        app_js_text = (STATIC_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("if (tabName === 'freezer' && !this.freezerGrid)", app_js_text)
        self.assertGreaterEqual(app_js_text.count("new FreezerVisualizer("), 2)

        js_script = f"""
import assert from 'node:assert/strict';

function makeElement(tag = 'div', id = null) {{
  return {{
    tagName: String(tag).toUpperCase(),
    id: id || '',
    className: '',
    value: '',
    textContent: '',
    _innerHTML: '',
    attrs: {{}},
    children: [],
    listeners: {{}},
    set innerHTML(v) {{ this._innerHTML = String(v); }},
    get innerHTML() {{ return this._innerHTML; }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return this.attrs[k] ?? null; }},
    appendChild(c) {{ this.children.push(c); return c; }},
    addEventListener(ev, fn) {{ (this.listeners[ev] ||= []).push(fn); }},
    querySelector(sel) {{
      if (this._map && sel in this._map) return this._map[sel];
      return null;
    }},
    querySelectorAll(sel) {{
      if (this._allMap && sel in this._allMap) return this._allMap[sel];
      return [];
    }},
  }};
}}

const searchEl = makeElement('input', 'viz-global-search-input');
const crumbsEl = makeElement('nav');
crumbsEl.className = 'viz-breadcrumbs';
const matchEl = makeElement('span', 'viz-match-pill-slot');
const stageEl = makeElement('div', 'visualizer-content');

const rootBtnCrumb = makeElement('button');
const rootBtnBack = makeElement('button');
const unitCrumbBtn = makeElement('button');
stageEl._allMap = {{
  '[data-open-unit-id]': [],
  '[data-select-box-id]': [],
}};

const container = makeElement('div', 'viz-root');
let shellCreatedCount = 0;
let initializedStage = false;
Object.defineProperty(container, 'innerHTML', {{
  set(v) {{
    shellCreatedCount += 1;
    initializedStage = true;
    this._innerHTML = String(v);
  }},
  get() {{ return this._innerHTML; }},
}});
container._map = {{
  get '#visualizer-content'() {{ return initializedStage ? stageEl : null; }},
  get '#viz-global-search-input'() {{ return initializedStage ? searchEl : null; }},
  '.viz-breadcrumbs': crumbsEl,
  '#viz-match-pill-slot': matchEl,
}};
container._allMap = {{
  '[data-crumb="root"]': [rootBtnCrumb, rootBtnBack],
  '[data-crumb="unit"]': [unitCrumbBtn],
}};

globalThis.document = {{
  getElementById: (id) => (id === 'viz-root' ? container : null),
  createElement: (tag) => makeElement(tag),
}};

const {{ ELNApiClient }} = await import({json.dumps(api_client_url)});
const {{ FreezerVisualizer }} = await import({json.dumps(viz_url)});

const client = new ELNApiClient({{
  baseUrl: '',
  apiPrefix: '/api/v1',
  fetchImpl: async (url) => ({{ ok: true, status: 200, headers: {{ get: () => 'application/json' }}, json: async () => ({{ url }}) }})
}});
assert.equal((await client.getInventoryAnalytics({{ theme: 'minimal-slate' }})).url, '/api/v1/inventory/analytics?theme=minimal-slate');
assert.equal((await client.getLabProfiles()).url, '/api/v1/inventory/profiles');

const viz = new FreezerVisualizer('viz-root', {{ apiClient: client, loadDemo: true }});
assert.equal(shellCreatedCount, 1);

// Subsequent re-renders must NOT recreate the container innerHTML / destroy #viz-global-search-input
await viz.openUnit('UNIT-ULT-80');
assert.equal(shellCreatedCount, 1);
assert.equal(viz.activeUnitId, 'UNIT-ULT-80');

// Clicking unit crumb clears activeRackName & activeBoxLabel
viz.activeRackName = 'Rack 1';
viz.activeBoxLabel = 'Box A';
assert.ok(unitCrumbBtn.listeners.click && unitCrumbBtn.listeners.click.length >= 1);
unitCrumbBtn.listeners.click[0]();
assert.equal(viz.activeUnitId, 'UNIT-ULT-80');
assert.equal(viz.activeRackName, null);
assert.equal(viz.activeBoxLabel, null);

// Clicking the second [data-crumb="root"] (Back to Facility Floor button) returns to facility root
assert.ok(rootBtnBack.listeners.click && rootBtnBack.listeners.click.length >= 1);
rootBtnBack.listeners.click[0]();
assert.equal(viz.activeUnitId, null);

// Verify all v3.0.0 vessels map in _bottleAssetForTube
assert.equal(viz._bottleAssetForTube('10 mm quartz cuvette'), 'vessel_glass_cuvette_half_50.svg');
assert.equal(viz._bottleAssetForTube('5 mm NMR tube'), 'vessel_nmr_tube_half_50.svg');
assert.equal(viz._bottleAssetForTube('T75 vented culture flask'), 'vessel_culture_flask_t75_half_50.svg');
assert.equal(viz._bottleAssetForTube('250 mL baffled Erlenmeyer'), 'vessel_erlenmeyer_shaker_half_50.svg');
"""
        with tempfile.TemporaryDirectory() as td:
            mjs = Path(td) / "check_a2.mjs"
            mjs.write_text(js_script, encoding="utf-8")
            proc = subprocess.run([node_bin, str(mjs)], capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
