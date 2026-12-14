from __future__ import annotations

import builtins
import datetime
import os
import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

try:
    import matplotlib  # noqa: F401
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

from biolabcalc.eln.api.app import TestClient, create_app
from biolabcalc.eln.services.inventory_service import get_inventory_service
from biolabcalc.eln.storage.sqlite_store import get_sqlite_store, reset_sqlite_store
from biolabcalc.inventory_analytics import (
    compute_burndown_forecast,
    compute_expiry_horizon,
    compute_freezer_fossil_heatmap,
    compute_freeze_thaw_risk_matrix,
    export_analytics_png,
    render_analytics_svg_bundle,
    render_burndown_chart_svg,
)
from biolabcalc.inventory_visualizer import VALID_VISUAL_THEMES
from biolabcalc.lab_profiles import (
    BUILTIN_LAB_PROFILES,
    VALID_LAYOUT_GEOMETRIES,
    VALID_QUANTITY_MODES,
    get_builtin_lab_profile,
    save_lab_profile_json,
    validate_geometry_spec,
)
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord

RESEARCHER_HDR = {"Authorization": "Bearer token-active-researcher"}


class TestInventoryAnalyticsAndProfiles(unittest.TestCase):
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

    def _sample_inventory(self) -> TubeInventory:
        ref = datetime.date.today()
        box = FreezerBoxSpec(box_id="B1", box_label="Analytics Box", freezer_name="ULT -80")
        tubes = (
            TubeRecord(
                tube_id="T1",
                sample_name="EcoRI-HF",
                sample_type="Enzyme",
                box_id="B1",
                slot="A1",
                tube_type="0.5 mL microfuge",
                volume_ul=55.0,
                initial_volume_ul=100.0,
                freeze_thaw_cycles=3,
                max_freeze_thaw=3,
                date_made=(ref - datetime.timedelta(days=20)).isoformat(),
                expiration_date=(ref + datetime.timedelta(days=15)).isoformat(),
            ),
            TubeRecord(
                tube_id="T2",
                sample_name="Old Fossil Sample",
                sample_type="Plasmid",
                box_id="B1",
                slot="A2",
                volume_ul=200.0,
                date_made=(ref - datetime.timedelta(days=900)).isoformat(),
                expiration_date=(ref + datetime.timedelta(days=120)).isoformat(),
            ),
            TubeRecord(
                tube_id="T3",
                sample_name="Expired Buffer",
                sample_type="Buffer",
                box_id="B1",
                slot="A3",
                volume_ul=400.0,
                date_made=(ref - datetime.timedelta(days=300)).isoformat(),
                expiration_date=(ref - datetime.timedelta(days=5)).isoformat(),
            ),
        )
        return TubeInventory(boxes=(box,), tubes=tubes)

    def test_analytics_calculations_frozen_and_zero_dep_svg_across_all_4_themes(self) -> None:
        inv = self._sample_inventory()
        forecast = compute_burndown_forecast(inv.tubes[0], [(0.0, 100.0), (10.0, 50.0)])
        self.assertGreater(forecast.daily_burn_rate_ul, 0.0)
        self.assertIsNotNone(forecast.days_until_dead)
        self.assertIn("dead volume", forecast.summary)
        with self.assertRaises(FrozenInstanceError):
            forecast.daily_burn_rate_ul = 0.0  # type: ignore[misc]

        fossil = compute_freezer_fossil_heatmap(inv)
        self.assertEqual(fossil.recent_under_6m, 1)
        self.assertEqual(fossil.aging_6_to_24m, 1)
        self.assertEqual(fossil.fossil_over_2y, 1)

        ft = compute_freeze_thaw_risk_matrix(inv)
        self.assertGreaterEqual(ft.danger_quadrant_count, 1)

        horizon = compute_expiry_horizon(inv)
        self.assertEqual(horizon.expired, ("T3",))
        self.assertEqual(horizon.within_30_days, ("T1",))
        self.assertEqual(horizon.beyond_90_days, 1)

        for theme in VALID_VISUAL_THEMES:
            bundle = render_analytics_svg_bundle(inv, theme=theme)
            self.assertIn("<svg", bundle["burndown_svg"])
            self.assertIn("<svg", bundle["fossil_svg"])
            self.assertIn("<svg", bundle["freeze_thaw_svg"])
            self.assertIn("<svg", bundle["expiry_svg"])
            chart_single = render_burndown_chart_svg(forecast, theme=theme)
            self.assertIn("polyline", chart_single)

    def test_matplotlib_analytics_export_and_without_matplotlib_import(self) -> None:
        inv = self._sample_inventory()
        real_import = builtins.__import__

        def block_mpl(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "matplotlib" or name.startswith("matplotlib."):
                raise ImportError("Blocked matplotlib")
            return real_import(name, globals, locals, fromlist, level)

        with tempfile.TemporaryDirectory() as td:
            with patch.dict(sys.modules, {"matplotlib": None, "matplotlib.pyplot": None}):
                with patch("builtins.__import__", side_effect=block_mpl):
                    with self.assertRaises(ImportError) as ctx:
                        export_analytics_png(inv, os.path.join(td, "a.png"))
                    self.assertIn("biolabcalc[viz]", str(ctx.exception))

            if HAS_MATPLOTLIB:
                out = export_analytics_png(inv, os.path.join(td, "analytics.png"))
                self.assertTrue(os.path.exists(out))
                self.assertGreater(os.path.getsize(out), 1000)

    def test_six_discipline_presets_geometries_and_atomic_json_save(self) -> None:
        self.assertEqual(len(BUILTIN_LAB_PROFILES), 6)
        for pid in (
            "molecular_biology",
            "enzymology",
            "structural_cryoem",
            "cell_immunology",
            "electrophysiology",
            "analytical_chemistry",
        ):
            prof = get_builtin_lab_profile(pid)
            self.assertIn(prof.default_quantity_mode, VALID_QUANTITY_MODES)
            with self.assertRaises(FrozenInstanceError):
                prof.display_name = "mutated"  # type: ignore[misc]

        for geom in VALID_LAYOUT_GEOMETRIES:
            name, r, c = validate_geometry_spec(geom)
            self.assertGreater(r, 0)
            self.assertGreater(c, 0)
            self.assertTrue(name)
        self.assertEqual(validate_geometry_spec("6x10"), ("6x10", 6, 10))

        with tempfile.TemporaryDirectory() as td:
            p = save_lab_profile_json(get_builtin_lab_profile("enzymology"), os.path.join(td, "lab_profile.json"))
            self.assertTrue(os.path.exists(p))

    def test_api_analytics_profiles_switch_and_deduct_from_calc_bridge(self) -> None:
        res_prof = self.client.get("/api/inventory/profiles", headers=RESEARCHER_HDR)
        self.assertEqual(res_prof["status_code"], 200)
        self.assertEqual(len(res_prof["json"]["profiles"]), 6)

        res_sw = self.client.put(
            "/api/inventory/profiles/active",
            payload={"profile_id": "structural_cryoem"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_sw["status_code"], 200)
        self.assertEqual(res_sw["json"]["active_profile"]["profile_id"], "structural_cryoem")

        res_an = self.client.get("/api/inventory/visual/analytics?theme=colorblind-safe", headers=RESEARCHER_HDR)
        self.assertEqual(res_an["status_code"], 200)
        self.assertIn("burndown_svg", res_an["json"]["analytics"]["charts"])

        svc = get_inventory_service()
        box = next(iter(svc._boxes.values()))
        tube = svc.place_tube(box.box_id, "F1", "Phusion HF", volume_ul=50.0)

        res_ded = self.client.post(
            f"/api/inventory/tubes/{tube.tube_id}/deduct-from-calc",
            payload={"required_ul": 12.5, "reagent_query": "Phusion"},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_ded["status_code"], 200)
        self.assertTrue(res_ded["json"]["sufficient"])
        self.assertTrue(res_ded["json"]["deducted"])
        self.assertEqual(res_ded["json"]["tube"]["volume_ul"], 37.5)

        res_short = self.client.post(
            f"/api/inventory/tubes/{tube.tube_id}/deduct-from-calc",
            payload={"required_ul": 100.0},
            headers=RESEARCHER_HDR,
        )
        self.assertEqual(res_short["status_code"], 200)
        self.assertFalse(res_short["json"]["sufficient"])
        self.assertFalse(res_short["json"]["deducted"])


if __name__ == "__main__":
    unittest.main()
