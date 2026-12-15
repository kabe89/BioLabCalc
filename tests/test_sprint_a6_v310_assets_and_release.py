"""Sprint A6 verification tests: v3.1.0 200-SVG pack registration, printables & release gate."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from biolabcalc import (
    BADGE_ASSET_MAP,
    CONTAINER_ASSET_MAP,
    UNIT_ASSET_MAP,
    VESSEL_ASSET_MAP,
    compute_tube_volume_gauge,
    resolve_badge_asset,
    resolve_container_asset,
    resolve_unit_asset,
    resolve_vessel_spec,
)
from biolabcalc.excel_extension import generate_lab_notebook_template
from biolabcalc.inventory_visualizer import build_visual_snapshot, render_inventory_workbench_html, render_tube_svg
from biolabcalc.lab_report import LabReport
from biolabcalc.tube_inventory import VALID_TUBE_TYPES, FreezerBoxSpec, TubeInventory, TubeRecord

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSET_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static" / "assets" / "inventory"


class TestSprintA6V310AssetsAndRelease(unittest.TestCase):
    def test_all_200_svgs_exist_parse_and_have_zero_id_collisions(self) -> None:
        svgs = sorted(ASSET_ROOT.rglob("*.svg"))
        self.assertEqual(len(svgs), 200)
        seen_ids: dict[str, str] = {}
        for svg_path in svgs:
            text = svg_path.read_text(encoding="utf-8")
            root = ET.fromstring(text)
            self.assertTrue(root.tag.endswith("svg"))
            for elem in root.iter():
                eid = elem.attrib.get("id")
                if eid:
                    rel = svg_path.relative_to(ASSET_ROOT).as_posix()
                    self.assertNotIn(
                        eid,
                        seen_ids,
                        msg=f"Cross-SVG id collision {eid!r} in {rel} and {seen_ids.get(eid)}",
                    )
                    seen_ids[eid] = rel

    def test_v310_assets_registered_and_rendered_in_python(self) -> None:
        # 3 new vessels + 4 VALID_TUBE_TYPES entries
        for name, expected_svg in (
            ("Amicon spin concentrator", "amicon_spin_concentrator.svg"),
            ("15 mL Amicon spin concentrator", "amicon_spin_concentrator.svg"),
            ("FPLC SEC column", "fplc_sec_column.svg"),
            ("SPR sensor chip", "spr_sensor_chip.svg"),
        ):
            self.assertIn(name, VALID_TUBE_TYPES)
            self.assertIn(name, VESSEL_ASSET_MAP)
            self.assertEqual(resolve_vessel_spec(name)[0], expected_svg)
            self.assertTrue((ASSET_ROOT / "vessels" / expected_svg).is_file())

        # 4 new containers
        for key, fname in (
            ("cryo_unipuck_16slot", "cryo_unipuck_16slot.svg"),
            ("cryo_autogrid_box_4slot", "cryo_autogrid_box_4slot.svg"),
            ("qpcr_optical_plate_96", "qpcr_optical_plate_96.svg"),
            ("crystal_sitting_drop_tray", "crystal_sitting_drop_tray.svg"),
        ):
            self.assertEqual(CONTAINER_ASSET_MAP[key], fname)
            self.assertEqual(resolve_container_asset(key), fname)
            self.assertTrue((ASSET_ROOT / "containers" / fname).is_file())

        # 1 new unit (Desiccator)
        self.assertIn("desiccator", UNIT_ASSET_MAP)
        unit_svg, _ = resolve_unit_asset("Desiccator Dry Cabinet")
        self.assertEqual(unit_svg, "desiccator_cabinet.svg")
        self.assertTrue((ASSET_ROOT / "units" / unit_svg).is_file())

        # 16 new badges
        self.assertEqual(len(BADGE_ASSET_MAP), 16)
        for key, fname in BADGE_ASSET_MAP.items():
            self.assertEqual(resolve_badge_asset(key), fname)
            self.assertTrue((ASSET_ROOT / "badges" / fname).is_file())

        # Dynamic SVG rendering works safely for v3.1.0 vessels (no KeyError + XSS safe)
        t = TubeRecord(
            tube_id="T-AMICON",
            sample_name="<script>alert(1)</script>Purified Protein",
            sample_type="Protein",
            tube_type="Amicon spin concentrator",
            volume_ul=4500.0,
            initial_volume_ul=15000.0,
        )
        gauge = compute_tube_volume_gauge(t)
        self.assertEqual(gauge.vessel_asset, "amicon_spin_concentrator.svg")
        svg_out = render_tube_svg(gauge)
        self.assertIn("<svg", svg_out)
        self.assertNotIn("<script>", svg_out)

    def test_v310_assets_wired_in_frontend_js(self) -> None:
        node_exe = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
        if not node_exe or not os.path.isfile(node_exe):
            self.skipTest("Node.js runtime not available")

        js_script = r"""
const fs = require('fs');
const vm = require('vm');
const path = require('path');

function mkEl() {
  return { innerHTML: '', textContent: '', dataset: {}, style: {}, classList: { add: () => {}, remove: () => {} }, setAttribute: () => {}, appendChild: () => {}, removeChild: () => {}, contains: () => false, querySelector: () => null, querySelectorAll: () => [], addEventListener: () => {} };
}
function makeSandbox() {
  return {
    console, setTimeout, clearTimeout, URLSearchParams,
    localStorage: { getItem: () => null, setItem: () => {} },
    document: { head: mkEl(), body: mkEl(), createElement: () => mkEl(), getElementById: () => null },
    window: { location: { origin: 'http://localhost' }, addEventListener: () => {} },
  };
}
const root = process.argv[1];
const fvCode = fs.readFileSync(path.join(root, 'freezer_visualizer.js'), 'utf8')
  .replace(/^export\s+default\s+[A-Za-z0-9_]+\s*;?/gm, '')
  .replace(/^export\s+/gm, '');
const dummyEl = { innerHTML: '', querySelector: () => null, querySelectorAll: () => [], addEventListener: () => {}, appendChild: () => {}, removeChild: () => {}, contains: () => false, style: {}, classList: { add: () => {}, remove: () => {} }, setAttribute: () => {}, dataset: {} };
const sb1 = makeSandbox();
vm.runInNewContext(fvCode + '\nthis.__FV = FreezerVisualizer;', sb1);
const fv = new sb1.__FV(dummyEl, { apiClient: { getVisualSummary: () => Promise.resolve({ units: [] }) } });
if (fv._bottleAssetForTube('15 mL Amicon spin concentrator') !== 'amicon_spin_concentrator.svg') throw new Error('Amicon failed in fv');
if (fv._bottleAssetForTube('FPLC SEC column') !== 'fplc_sec_column.svg') throw new Error('FPLC failed in fv');
if (fv._bottleAssetForTube('SPR sensor chip') !== 'spr_sensor_chip.svg') throw new Error('SPR failed in fv');

const fgCode = fs.readFileSync(path.join(root, 'freezer_grid.js'), 'utf8')
  .replace(/^export\s+default\s+[A-Za-z0-9_]+\s*;?/gm, '')
  .replace(/^export\s+/gm, '');
const sb2 = makeSandbox();
vm.runInNewContext(fgCode + '\nthis.__FG = FreezerGrid;', sb2);
const fg = new sb2.__FG(dummyEl, { useMockData: false });
if (fg._vesselAssetForTube('Amicon spin concentrator') !== 'amicon_spin_concentrator.svg') throw new Error('Amicon failed in fg');
if (fg._vesselAssetForTube('FPLC SEC column') !== 'fplc_sec_column.svg') throw new Error('FPLC failed in fg');
if (fg._vesselAssetForTube('SPR sensor chip') !== 'spr_sensor_chip.svg') throw new Error('SPR failed in fg');
if (!fvCode.includes('badge_alumni_handoff.svg')) throw new Error('Missing badge_alumni_handoff.svg in fv');
console.log('JS_V310_OK');
"""
        static_dir = str(REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static")
        res = subprocess.run(
            [node_exe, "-e", js_script, static_dir],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        self.assertIn("JS_V310_OK", res.stdout)

    def test_printables_excel_12_tabs_and_html_media_print(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            box = FreezerBoxSpec(box_id="B1", box_label="Desiccator Box", freezer_name="Dry Cabinet", storage_temp="desiccator")
            t = TubeRecord(tube_id="T1", sample_name="Sample", tube_type="SPR sensor chip", box_id="B1", slot="A1", volume_ul=100.0)
            snap = build_visual_snapshot(TubeInventory(boxes=(box,), tubes=(t,)))
            self.assertEqual(snap.units[0].unit_asset, "desiccator_cabinet.svg")
            html_out = render_inventory_workbench_html(snap)
            self.assertIn("@media print", html_out)
            self.assertIn("window.print()", html_out)
            self.assertIn("Desiccator Dry Storage Cabinet", html_out)

            try:
                import openpyxl
            except ImportError:
                self.skipTest("openpyxl not installed; pure-Python HTML media print verified")

            nb_path = os.path.join(tmp, "notebook_12tabs.xlsx")
            generate_lab_notebook_template(nb_path)
            wb = openpyxl.load_workbook(nb_path)
            try:
                self.assertEqual(len(wb.sheetnames), 12)
                for ws in wb.worksheets:
                    self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
            finally:
                wb.close()

            rep = LabReport(
                title="Print QA",
                experimenter="Test",
                project="QA",
                db_path=os.path.join(tmp, "rep_users.sqlite3"),
                config_path=os.path.join(tmp, "rep_u.json"),
            )
            rep.add_record("S1", "Yield", 42.5, "ug")
            rep_xlsx = os.path.join(tmp, "rep_print.xlsx")
            rep.to_excel(rep_xlsx)
            wb2 = openpyxl.load_workbook(rep_xlsx)
            try:
                self.assertTrue(wb2.active.sheet_properties.pageSetUpPr.fitToPage)
            finally:
                wb2.close()


if __name__ == "__main__":
    unittest.main()
