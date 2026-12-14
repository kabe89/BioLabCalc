from __future__ import annotations

import builtins
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from biolabcalc.inventory_visualizer import (
    OKABE_ITO_SAMPLE_PALETTE,
    SAMPLE_TYPE_PALETTE,
    UNIT_ASSET_MAP,
    VESSEL_ASSET_MAP,
    BoxVisualSummary,
    InventoryVisualSnapshot,
    TubeVolumeGauge,
    UnitVisualSummary,
    build_visual_snapshot,
    compute_remaining_reactions,
    compute_tube_volume_gauge,
    estimate_volume_state,
    normalize_unit_type,
    render_inventory_workbench_html,
    render_tube_svg,
    resolve_unit_asset,
    resolve_vessel_spec,
    save_interactive_inventory_html,
)
from biolabcalc.tube_inventory import (
    VALID_TUBE_TYPES,
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
)


class TestInventoryVisualizer(unittest.TestCase):
    def test_frozen_dataclasses_raise_on_mutation_and_coerce_tuples(self) -> None:
        g = TubeVolumeGauge(tube_id="T1", sample_name="Sample A", status_flags=["LOW_VOL"])
        b = BoxVisualSummary(box_id="B1", box_label="Box 1", gauges=[g])
        u = UnitVisualSummary(
            unit_id="U1",
            room_id="R1",
            room_name="Main",
            name="Freezer -80",
            unit_type="-80C",
            unit_asset="unit_minus80_ult_upright.svg",
            boxes=[b],
        )
        s = InventoryVisualSnapshot(generated_at="2026-12-14T00:00:00Z", units=[u])

        self.assertIsInstance(g.status_flags, tuple)
        self.assertIsInstance(b.gauges, tuple)
        self.assertIsInstance(u.boxes, tuple)
        self.assertIsInstance(s.units, tuple)

        for obj, field, val in (
            (g, "volume_ul", 10.0),
            (b, "occupied_slots", 5),
            (u, "box_count", 2),
            (s, "theme", "minimal-slate"),
        ):
            with self.assertRaises(FrozenInstanceError):
                setattr(obj, field, val)

    def test_vessel_asset_map_covers_all_valid_tube_types(self) -> None:
        for ttype in VALID_TUBE_TYPES:
            asset, cap, dead, floor = resolve_vessel_spec(ttype)
            self.assertTrue(asset.endswith(".svg"), msg=ttype)
            self.assertGreater(cap, 0.0, msg=ttype)
            self.assertGreater(dead, 0.0, msg=ttype)
            self.assertGreaterEqual(floor, dead, msg=ttype)
        self.assertGreaterEqual(len(VESSEL_ASSET_MAP), len(VALID_TUBE_TYPES))

    def test_unit_asset_map_and_normalization(self) -> None:
        for key in ("-80C", "-20C", "4C", "LN2", "ambient"):
            self.assertIn(key, UNIT_ASSET_MAP)
        self.assertEqual(normalize_unit_type("-80 °C ULT"), "-80C")
        self.assertEqual(normalize_unit_type("-20°C"), "-20C")
        self.assertEqual(normalize_unit_type("4 °C Cold Room"), "4C")
        self.assertEqual(normalize_unit_type("Liquid N2 Dewar"), "LN2")
        self.assertEqual(normalize_unit_type("Room Temp / RT"), "ambient")
        fname, hex_col = resolve_unit_asset("LN2")
        self.assertEqual(fname, "unit_ln2_dewar_tank.svg")
        self.assertEqual(hex_col, "#7C3AED")

    def test_palettes_have_distinct_entries_and_okabe_ito(self) -> None:
        self.assertIn("Aptamer (RNA)", SAMPLE_TYPE_PALETTE)
        self.assertIn("Enzyme", OKABE_ITO_SAMPLE_PALETTE)
        self.assertEqual(OKABE_ITO_SAMPLE_PALETTE["Enzyme"], "#009E73")

    def test_resolve_vessel_spec_shorthand_fallbacks(self) -> None:
        self.assertEqual(resolve_vessel_spec("Amber bottle")[0], "vessel_amber_bottle_half_50.svg")
        self.assertEqual(resolve_vessel_spec("0.2 ml pcr")[1], 200.0)
        self.assertEqual(resolve_vessel_spec(None)[1], 1500.0)

    def test_estimate_volume_state_thresholds(self) -> None:
        self.assertEqual(estimate_volume_state(0.0), "empty_0")
        self.assertEqual(estimate_volume_state(0.10), "critical_10")
        self.assertEqual(estimate_volume_state(0.25), "low_25")
        self.assertEqual(estimate_volume_state(0.50), "half_50")
        self.assertEqual(estimate_volume_state(0.75), "high_75")
        self.assertEqual(estimate_volume_state(0.95), "full_95")

    def test_compute_remaining_reactions_normal_and_boundaries(self) -> None:
        self.assertEqual(compute_remaining_reactions(100.0, 15.0, 2.0), 42)
        self.assertEqual(compute_remaining_reactions(20.0, 15.0, 1.0), 5)
        self.assertEqual(compute_remaining_reactions(15.0, 15.0, 1.0), 0)
        self.assertEqual(compute_remaining_reactions(10.0, 15.0, 1.0), 0)
        self.assertEqual(compute_remaining_reactions(0.0, 5.0, 1.0), 0)
        self.assertEqual(compute_remaining_reactions(None, 5.0, 1.0), 0)

    def test_compute_remaining_reactions_rejects_invalid_inputs(self) -> None:
        for bad_rxn in (0.0, -1.0, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                compute_remaining_reactions(100.0, 10.0, bad_rxn)
        for bad_vol in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                compute_remaining_reactions(bad_vol, 10.0, 1.0)
        with self.assertRaises(ValueError):
            compute_remaining_reactions(100.0, -1.0, 1.0)

    def test_fill_fraction_clamped_zero_to_one(self) -> None:
        t_over = TubeRecord(
            tube_id="T_OVER",
            sample_name="Overfill",
            tube_type="1.5 mL microfuge",
            volume_ul=1500.0,
            initial_volume_ul=1000.0,
        )
        g_over = compute_tube_volume_gauge(t_over)
        self.assertEqual(g_over.fill_fraction, 1.0)

        t_zero = TubeRecord(
            tube_id="T_ZERO",
            sample_name="Zero",
            tube_type="1.5 mL microfuge",
            volume_ul=0.0,
            initial_volume_ul=1500.0,
        )
        g_zero = compute_tube_volume_gauge(t_zero)
        self.assertEqual(g_zero.fill_fraction, 0.0)
        self.assertIn("DEPLETED", g_zero.status_flags)

    def test_initial_volume_overrides_nominal_capacity(self) -> None:
        t = TubeRecord(
            tube_id="T_CUSTOM_CAP",
            sample_name="Aliquot",
            tube_type="1.5 mL microfuge",
            volume_ul=100.0,
            initial_volume_ul=200.0,
        )
        g = compute_tube_volume_gauge(t)
        self.assertEqual(g.reference_capacity_ul, 200.0)
        self.assertAlmostEqual(g.fill_fraction, 0.5, places=4)
        self.assertAlmostEqual(g.usable_volume_ul, 85.0, places=4)

    def test_status_flags_expired_low_ft_communal_and_seq_linked(self) -> None:
        t = TubeRecord(
            tube_id="T_FLAGS",
            sample_name="Aptamer X",
            sample_type="Aptamer (RNA)",
            tube_type="0.5 mL microfuge",
            volume_ul=10.0,
            initial_volume_ul=100.0,
            expiration_date="2020-01-01",
            freeze_thaw_cycles=4,
            max_freeze_thaw=3,
            is_communal=True,
            sequence="GGGAAACCCUUU",
        )
        g = compute_tube_volume_gauge(t)
        for flag in ("LOW_VOL", "EXPIRED", "FT_CRITICAL", "COMMUNAL", "SEQ_LINKED"):
            self.assertIn(flag, g.status_flags)

    def test_render_tube_svg_empty_half_full_meniscus_positions(self) -> None:
        t0 = TubeRecord(tube_id="T0", sample_name="Empty", tube_type="1.5 mL microfuge", volume_ul=0.0, initial_volume_ul=1500.0)
        t50 = TubeRecord(tube_id="T50", sample_name="Half", tube_type="1.5 mL microfuge", volume_ul=750.0, initial_volume_ul=1500.0)
        t100 = TubeRecord(tube_id="T100", sample_name="Full", tube_type="1.5 mL microfuge", volume_ul=1500.0, initial_volume_ul=1500.0)

        svg0 = render_tube_svg(compute_tube_volume_gauge(t0))
        svg50 = render_tube_svg(compute_tube_volume_gauge(t50))
        svg100 = render_tube_svg(compute_tube_volume_gauge(t100))

        for markup in (svg0, svg50, svg100):
            ET.fromstring(markup)

        root50 = ET.fromstring(svg50)
        root100 = ET.fromstring(svg100)
        ye = float(root50.attrib["data-fill-y-empty"])
        yf = float(root50.attrib["data-fill-y-full"])
        exp50 = f"{ye - 0.5 * (ye - yf):.2f}"
        exp100 = f"{yf:.2f}"

        self.assertIn('data-fill-pct="0"', svg0)
        self.assertIn("display:none", svg0)
        self.assertIn('data-fill-pct="50"', svg50)
        self.assertIn(f'cy="{exp50}"', svg50)
        self.assertIn('data-fill-pct="100"', svg100)
        self.assertIn(f'cy="{exp100}"', svg100)
        self.assertEqual(root100.attrib.get("data-fill-pct"), "100")

    def test_render_tube_svg_escapes_xss_in_sample_name(self) -> None:
        evil = TubeRecord(
            tube_id="T_XSS",
            sample_name='<script>alert("xss")</script>',
            sample_type="Plasmid",
            volume_ul=500.0,
        )
        svg = render_tube_svg(compute_tube_volume_gauge(evil))
        self.assertNotIn("<script>", svg)
        self.assertIn("&lt;script&gt;", svg)
        ET.fromstring(svg)

    def test_render_tube_svg_colorblind_safe_uses_okabe_ito_hex(self) -> None:
        t = TubeRecord(
            tube_id="T_CB",
            sample_name="Taq Pol",
            sample_type="Enzyme",
            volume_ul=200.0,
        )
        svg = render_tube_svg(compute_tube_volume_gauge(t), colorblind_safe=True)
        self.assertIn("#009E73", svg)

    def test_build_visual_snapshot_aggregates_units_boxes_and_search(self) -> None:
        b1 = FreezerBoxSpec(
            box_id="B1",
            box_label="Enzymes Box 1",
            freezer_name="ULT Freezer A",
            box_type="9x9",
            storage_temp="-80C",
            rack_or_shelf="Rack 1",
        )
        b2 = FreezerBoxSpec(
            box_id="B2",
            box_label="Buffer Shelf",
            freezer_name="Cold Fridge 4C",
            box_type="general_reagents",
            rows=4,
            cols=4,
            storage_temp="4C",
        )
        inv = TubeInventory(
            boxes=(b1, b2),
            tubes=(
                TubeRecord(tube_id="T1", sample_name="T7 RNA Polymerase", sample_type="Enzyme", box_id="B1", slot="A1", volume_ul=500.0),
                TubeRecord(tube_id="T2", sample_name="Low Oligo", sample_type="Primer / Oligo", box_id="B1", slot="A2", volume_ul=5.0),
                TubeRecord(tube_id="T3", sample_name="1X PBS", sample_type="Buffer", box_id="B2", slot="R1", tube_type="1 L bottle", volume_ul=800000.0),
            ),
        )
        snap = build_visual_snapshot(inv, theme="bench-paper", query="T7")
        self.assertEqual(snap.theme, "bench-paper")
        self.assertEqual(snap.total_units, 2)
        self.assertEqual(snap.total_boxes, 2)
        self.assertEqual(snap.total_tubes, 3)
        self.assertEqual(snap.total_alerts, 1)
        matching = [g for u in snap.units for b in u.boxes for g in b.gauges if g.is_search_match]
        self.assertEqual([m.tube_id for m in matching], ["T1"])

    def test_build_visual_snapshot_groups_orphan_tubes_cleanly(self) -> None:
        inv = TubeInventory(
            boxes=(),
            tubes=(TubeRecord(tube_id="T_ORPHAN", sample_name="Loose Tube", volume_ul=100.0),),
        )
        snap = build_visual_snapshot(inv)
        self.assertEqual(snap.total_units, 1)
        self.assertEqual(snap.total_tubes, 1)

    def test_render_workbench_html_contains_themes_print_and_zero_cdn_links(self) -> None:
        b = FreezerBoxSpec(box_id="B1", box_label="Box 1", freezer_name="Freezer -80", storage_temp="-80C")
        inv = TubeInventory(
            boxes=(b,),
            tubes=(TubeRecord(tube_id="T1", sample_name="pUC19", sample_type="Plasmid", box_id="B1", slot="A1", volume_ul=200.0),),
        )
        snap = build_visual_snapshot(inv)
        html_out = render_inventory_workbench_html(snap, theme="minimal-slate")
        self.assertIn('data-theme="minimal-slate"', html_out)
        self.assertIn("@media print", html_out)
        self.assertIn("window.print()", html_out)
        self.assertNotRegex(html_out, r'<script[^>]+src\s*=\s*["\']https?://')
        self.assertNotRegex(html_out, r'<link[^>]+href\s*=\s*["\']https?://')

    def test_save_interactive_inventory_html_atomic_write_in_tempdir(self) -> None:
        b = FreezerBoxSpec(box_id="B1", box_label="Cryo Box 1", freezer_name="ULT -80")
        inv = TubeInventory(
            boxes=(b,),
            tubes=(TubeRecord(tube_id="T1", sample_name="ATP 100mM", sample_type="NTP / dNTP", box_id="B1", slot="B2", volume_ul=400.0),),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = os.path.join(tmpdir, "sub", "inventory_map.html")
            written = save_interactive_inventory_html(inv, out_path, theme="minimal-light")
            self.assertTrue(os.path.exists(written))
            with open(written, encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("BioLabCalc Visual Cold-Chain Map", content)
            self.assertIn("ATP 100mM", content)

    def test_invalid_theme_falls_back_to_minimal_light(self) -> None:
        inv = TubeInventory()
        snap = build_visual_snapshot(inv, theme="neon-invalid")
        self.assertEqual(snap.theme, "minimal-light")

    def test_zero_dependency_import_without_matplotlib_or_pillow(self) -> None:
        real_import = builtins.__import__

        def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
            top = name.split(".")[0]
            if top in ("matplotlib", "PIL"):
                raise ImportError(f"Blocked optional package {name}")
            return real_import(name, globals, locals, fromlist, level)

        mod_name = "biolabcalc.inventory_visualizer"
        saved_mod = sys.modules.pop(mod_name, None)
        try:
            with patch.dict(sys.modules, {"matplotlib": None, "PIL": None}):
                with patch("builtins.__import__", side_effect=blocked_import):
                    reloaded = __import__(mod_name, fromlist=["render_tube_svg"])
                    self.assertTrue(hasattr(reloaded, "render_tube_svg"))
        finally:
            if saved_mod is not None:
                sys.modules[mod_name] = saved_mod


if __name__ == "__main__":
    unittest.main()
