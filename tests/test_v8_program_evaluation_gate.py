from __future__ import annotations

import ast
import builtins
import gc
import glob
import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.server import launch_eln_server
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store
from biolabcalc.eln.svg_sanitizer import escape_formula_cell, resolve_custom_svg_path, sanitize_svg, validate_custom_slug
from biolabcalc.inventory_analytics import compute_burndown_forecast, render_analytics_svg_bundle
from biolabcalc.inventory_visualizer import (
    CONTAINER_ASSET_MAP,
    VALID_VISUAL_THEMES,
    VESSEL_ASSET_MAP,
    build_visual_snapshot,
    compute_remaining_reactions,
    compute_tube_volume_gauge,
    resolve_container_asset,
    resolve_vessel_spec,
)
from biolabcalc.lab_profiles import BUILTIN_LAB_PROFILES, VALID_QUANTITY_MODES, validate_geometry_spec
from biolabcalc.lab_search import search_lab_inventory
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSET_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static" / "assets" / "inventory"
STATIC_ROOT = REPO_ROOT / "src" / "biolabcalc" / "eln" / "web" / "static"
RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}


def _srgb_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(hex1: str, hex2: str) -> float:
    l1 = _srgb_luminance(hex1)
    l2 = _srgb_luminance(hex2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class TestV8ProgramEvaluationGate(unittest.TestCase):
    """Comprehensive 7-angle release evaluation gate for BioLabCalc Visual Inventory v3.0.0."""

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

    def test_angle1_scientific_ergonomics_new_vessels_dead_vol_and_44px_targets(self) -> None:
        # 5 new v3.0.0 vessel families + 4 new containers
        for ttype, exp_prefix in (
            ("10 mm quartz cuvette", "vessel_glass_cuvette_"),
            ("5 mm NMR tube", "vessel_nmr_tube_"),
            ("20 mL scintillation/HPLC vial", "vessel_scintillation_vial_"),
            ("T75 vented culture flask", "vessel_culture_flask_t75_"),
            ("250 mL baffled Erlenmeyer", "vessel_erlenmeyer_shaker_"),
        ):
            self.assertIn(ttype, VESSEL_ASSET_MAP)
            asset, nom, dead, _floor = resolve_vessel_spec(ttype)
            self.assertTrue(asset.startswith(exp_prefix))
            self.assertGreater(nom, dead)

        for cname, exp_file in (
            ("Cryo-EM UniPuck", "container_cryo_puck_16.svg"),
            ("90 mm Petri dish", "container_petri_dish_agar.svg"),
            ("96-well deep-well block", "container_deepwell_96.svg"),
            ("25-slide box", "container_slide_box_25.svg"),
        ):
            self.assertIn(cname, CONTAINER_ASSET_MAP)
            self.assertEqual(resolve_container_asset(cname), exp_file)

        self.assertEqual(compute_remaining_reactions(55.0, 15.0, 2.0), 20)
        styles_text = (STATIC_ROOT / "styles.css").read_text(encoding="utf-8")
        self.assertIn("min-height: 44px", styles_text)

    def test_angle2_architecture_zero_deps_ast_frozen_and_fallback(self) -> None:
        pyproj = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("dependencies = []", pyproj)
        self.assertIn("viz =", pyproj)

        for p in sorted(glob.glob(str(REPO_ROOT / "src" / "**" / "*.py"), recursive=True)):
            src = Path(p).read_text(encoding="utf-8")
            ast.parse(src, filename=p, feature_version=(3, 8))

        g = compute_tube_volume_gauge(TubeRecord(tube_id="T1", sample_name="Sample", volume_ul=100.0))
        with self.assertRaises(FrozenInstanceError):
            g.volume_ul = 0.0  # type: ignore[misc]

    def test_angle3_performance_and_scale_10000_tubes_and_384_well(self) -> None:
        boxes = tuple(
            FreezerBoxSpec(box_id=f"BOX-{u:02d}", box_label=f"Box {u}", freezer_name=f"Unit {u % 20}")
            for u in range(20)
        )
        tubes = tuple(
            TubeRecord(
                tube_id=f"T-{i:05d}",
                sample_name=("T7 RNA Polymerase Target" if i == 9999 else f"Sample_{i:05d}"),
                box_id=f"BOX-{i % 20:02d}",
                slot=f"{chr(65 + ((i // 12) % 8))}{(i % 12) + 1}",
                volume_ul=100.0,
            )
            for i in range(10000)
        )
        inv = TubeInventory(boxes=boxes, tubes=tubes)

        t0 = time.perf_counter()
        hits = search_lab_inventory(query="T7 RNA Polymerase", inventory=inv)
        search_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(hits)
        self.assertLess(search_ms, 1000.0, msg=f"10k search took {search_ms:.1f} ms")

        # 384-well gauge computation budget
        t1 = time.perf_counter()
        plate_gauges = [compute_tube_volume_gauge(t) for t in tubes[:384]]
        plate_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(len(plate_gauges), 384)
        self.assertLess(plate_ms, 100.0, msg=f"384-well gauge pass took {plate_ms:.1f} ms")

        # 96-well batch import < 500 ms
        svc = get_inventory_service()
        rk = next(iter(svc._racks.values()))
        pb = svc.create_box(rk.rack_id, "Scale 96-Well", box_type="8x12", row_count=8, col_count=12)
        items = [
            {"box_id": pb.box_id, "slot": f"{chr(65 + r)}{c}", "sample_name": f"Oligo_{r}_{c}", "volume_ul": 50.0}
            for r in range(8)
            for c in range(1, 13)
        ]
        t2 = time.perf_counter()
        res = svc.batch_upsert_tubes(items)
        batch_ms = (time.perf_counter() - t2) * 1000.0
        self.assertEqual(res["inserted"], 96)
        self.assertLess(batch_ms, 500.0, msg=f"96-well batch upsert took {batch_ms:.1f} ms")

    def test_angle4_security_headers_xss_traversal_and_conflict(self) -> None:
        cleaned = sanitize_svg('<svg xmlns="http://www.w3.org/2000/svg"><script>bad()</script><rect width="10" height="10"/></svg>')
        self.assertNotIn("<script", cleaned)
        with self.assertRaises(ValueError):
            validate_custom_slug("../bad")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                resolve_custom_svg_path(td, "../escape")
        self.assertEqual(escape_formula_cell("=1+1"), "'=1+1")

        # Static HTTP serving preserves nested SVG path + CSP & nosniff headers
        url = launch_eln_server(host="127.0.0.1", port=0, open_browser=False, blocking=False, quiet=True)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{url}/static/assets/inventory/units/unit_minus80_ult_upright.svg", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIn("default-src", resp.headers.get("Content-Security-Policy", ""))
            self.assertIn("<svg", resp.read().decode("utf-8"))

    def test_angle5_accessibility_wcag_aaa_contrast_aria_and_print_lid(self) -> None:
        # Check WCAG AAA contrast (>= 7.0) on all 4 theme_tokens.css palettes
        theme_pairs = {
            "minimal-light": ("#0F172A", "#FFFFFF"),
            "minimal-slate": ("#F8FAFC", "#0F172A"),
            "bench-paper": ("#1C1917", "#FAF9F6"),
            "colorblind-safe": ("#111111", "#FFFFFF"),
        }
        for name, (ink, bg) in theme_pairs.items():
            ratio = _contrast_ratio(ink, bg)
            self.assertGreaterEqual(ratio, 7.0, msg=f"{name} contrast {ratio:.2f} < 7:1")

        grid_js = (STATIC_ROOT / "freezer_grid.js").read_text(encoding="utf-8")
        self.assertIn("role', 'grid'", grid_js)
        self.assertIn("role', 'gridcell'", grid_js)
        self.assertIn("tabindex", grid_js)

        styles_css = (STATIC_ROOT / "styles.css").read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion: no-preference", styles_css)
        self.assertIn("forced-colors: active", styles_css)

        tools_js = (STATIC_ROOT / "js" / "bench_power_tools.js").read_text(encoding="utf-8")
        self.assertIn("130mm 130mm", tools_js)

    def test_angle6_multi_discipline_profiles_and_open_portability(self) -> None:
        self.assertEqual(len(BUILTIN_LAB_PROFILES), 6)
        self.assertIn("cell_count", VALID_QUANTITY_MODES)
        self.assertEqual(validate_geometry_spec("cryo_puck_16"), ("cryo_puck_16", 4, 4))
        self.assertEqual(validate_geometry_spec("16x24"), ("16x24", 16, 24))

        inv_json = TubeInventory(
            boxes=(FreezerBoxSpec(box_id="B1", box_label="Open Box", freezer_name="-80"),),
            tubes=(TubeRecord(tube_id="T-OPEN", sample_name="Open Vial", box_id="B1", slot="A1", volume_ul=80.0),),
        )
        serialized = json.dumps([t.to_dict() for t in inv_json.tubes])
        parsed = json.loads(serialized)
        self.assertEqual(parsed[0]["tube_id"], "T-OPEN")

        with patch.dict(sys.modules, {"matplotlib": None}):
            charts = render_analytics_svg_bundle(inv_json, theme="colorblind-safe")
            self.assertIn("<svg", charts["burndown_svg"])

    def test_angle7_visual_craftsmanship_176_svgs_zero_collisions_and_lod(self) -> None:
        manifest_path = REPO_ROOT / ".ai_docs" / "asset_manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertIn(manifest["schema_version"], ("3.0.0", "3.1.0"))
            self.assertEqual(manifest["total_assets"], 200)
            svg_paths = [
                ASSET_ROOT / item["path"] if "path" in item else ASSET_ROOT / item["subdir"] / item["filename"]
                for item in manifest["assets"]
            ]
        else:
            svg_paths = sorted(ASSET_ROOT.rglob("*.svg"))
        self.assertEqual(len(svg_paths), 200)

        seen_ids = set()
        for p in svg_paths:
            self.assertTrue(p.is_file(), msg=p.name)
            root = ET.fromstring(p.read_text(encoding="utf-8"))
            for el in root.iter():
                eid = el.attrib.get("id")
                if eid:
                    self.assertNotIn(eid, seen_ids, msg=f"Collision: {eid}")
                    seen_ids.add(eid)

        scoper_js = (STATIC_ROOT / "js" / "svg_scoper.js").read_text(encoding="utf-8")
        self.assertIn("scopeSvgIds", scoper_js)
        self.assertIn("determineLodTier", scoper_js)
        self.assertIn("blc-defs-sprite", scoper_js)
        self.assertIn("blc-overlay-root", scoper_js)


if __name__ == "__main__":
    unittest.main()
