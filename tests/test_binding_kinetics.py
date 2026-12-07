"""Tests for biolabcalc.binding_kinetics (equilibrium binding, Morrison, SPR, thermodynamics)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import biolabcalc
from biolabcalc.binding_kinetics import (
    BindingThermodynamicsResult,
    EquilibriumBindingResult,
    MorrisonBindingResult,
    SPRKineticsResult,
    calculate_binding_thermodynamics,
    fit_morrison_tight_binding,
    fit_one_site_binding,
    fit_spr_langmuir,
)


def _morrison_true(lig: float, et: float, kd: float) -> float:
    total = et + lig + kd
    disc = max(0.0, total * total - 4.0 * et * lig)
    return 0.5 * (total - math.sqrt(disc)) / et


class TestBindingKinetics(unittest.TestCase):
    def test_public_exports(self) -> None:
        for sym in (
            "BindingThermodynamicsResult",
            "EquilibriumBindingResult",
            "MorrisonBindingResult",
            "SPRKineticsResult",
            "calculate_binding_thermodynamics",
            "fit_one_site_binding",
            "fit_morrison_tight_binding",
            "fit_spr_langmuir",
        ):
            self.assertTrue(hasattr(biolabcalc, sym), f"Missing public export: {sym}")

    def test_one_site_specific_noiseless_recovery(self) -> None:
        true_bmax = 125.0
        true_kd = 4.2e-8
        concs = [0.0, 2e-9, 5e-9, 1e-8, 2.5e-8, 5e-8, 1e-7, 2.5e-7, 1e-6, 5e-6]
        resps = [(true_bmax * c) / (true_kd + c) for c in concs]

        res = fit_one_site_binding(concs, resps)
        self.assertIsInstance(res, EquilibriumBindingResult)
        self.assertEqual(res.model, "one_site_specific")
        self.assertTrue(res.converged)
        self.assertAlmostEqual(res.bmax, true_bmax, delta=0.1)
        self.assertAlmostEqual(res.kd, true_kd, delta=true_kd * 0.002)
        self.assertEqual(res.ns, 0.0)
        self.assertGreater(res.r_squared, 0.99999)
        self.assertAlmostEqual(res.predict(true_kd), true_bmax * 0.5, delta=0.1)

    def test_one_site_with_nonspecific_recovery(self) -> None:
        true_bmax = 80.0
        true_kd = 12.0
        true_ns = 0.45
        concs = [0.0, 2.0, 5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 320.0]
        resps = [(true_bmax * c) / (true_kd + c) + true_ns * c for c in concs]

        res = fit_one_site_binding(concs, resps, include_nonspecific=True)
        self.assertEqual(res.model, "one_site_specific_plus_ns")
        self.assertAlmostEqual(res.bmax, true_bmax, delta=0.2)
        self.assertAlmostEqual(res.kd, true_kd, delta=0.1)
        self.assertAlmostEqual(res.ns, true_ns, delta=0.002)
        self.assertGreater(res.r_squared, 0.99999)

    def test_scatchard_coordinates_exclude_zero_ligand(self) -> None:
        concs = [0.0, 1.0, 4.0, 16.0, 64.0]
        resps = [(100.0 * c) / (8.0 + c) for c in concs]
        res = fit_one_site_binding(concs, resps)
        self.assertEqual(len(res.scatchard_coords), 4)
        bound0, bf0 = res.scatchard_coords[0]
        self.assertAlmostEqual(bound0, resps[1], places=6)
        self.assertAlmostEqual(bf0, resps[1] / 1.0, places=6)

    def test_tight_binding_warning_flag(self) -> None:
        concs = [1e-9, 5e-9, 2e-8, 1e-7, 5e-7, 2e-6]
        resps = [(100.0 * c) / (2e-8 + c) for c in concs]

        warn_res = fit_one_site_binding(concs, resps, receptor_conc=5e-9)
        self.assertTrue(warn_res.tight_binding_warning)
        self.assertTrue(any("tight-binding" in w.lower() for w in warn_res.warnings))

        safe_res = fit_one_site_binding(concs, resps, receptor_conc=5e-10)
        self.assertFalse(safe_res.tight_binding_warning)

    def test_morrison_tight_binding_saturation_recovery(self) -> None:
        et = 50.0
        true_kd = 2.5  # [E]/Kd = 20 (strong ligand depletion)
        true_bmax = 1000.0
        concs = [0.0, 5.0, 15.0, 30.0, 45.0, 55.0, 75.0, 120.0, 250.0, 500.0]
        resps = [true_bmax * _morrison_true(c, et, true_kd) for c in concs]

        res = fit_morrison_tight_binding(concs, resps, receptor_conc=et)
        self.assertIsInstance(res, MorrisonBindingResult)
        self.assertEqual(res.mode, "saturation")
        self.assertAlmostEqual(res.kd_app, true_kd, delta=0.05)
        self.assertAlmostEqual(res.amplitude, true_bmax, delta=1.0)
        self.assertAlmostEqual(res.baseline, 0.0, delta=1.0)
        self.assertGreater(res.r_squared, 0.9999)
        self.assertAlmostEqual(res.predict(0.0), res.baseline, places=6)

    def test_morrison_tight_binding_inhibition_recovery(self) -> None:
        et = 10.0
        true_kd = 0.8
        concs = [0.0, 1.0, 3.0, 6.0, 9.0, 11.0, 15.0, 25.0, 50.0, 100.0]
        resps = [1.0 - _morrison_true(c, et, true_kd) for c in concs]

        res = fit_morrison_tight_binding(concs, resps, receptor_conc=et)
        self.assertEqual(res.mode, "inhibition")
        self.assertAlmostEqual(res.kd_app, true_kd, delta=0.03)
        self.assertAlmostEqual(res.baseline, 1.0, delta=0.01)
        self.assertAlmostEqual(res.amplitude, -1.0, delta=0.01)
        self.assertGreater(res.r_squared, 0.9999)

    def test_morrison_zero_discriminant_edge_safety(self) -> None:
        # Construct tightest possible point L == E_t and tiny Kd_app -> discriminant near 0
        et = 10.0
        concs = [0.0, 2.0, 5.0, 10.0, 15.0, 30.0]
        resps = [100.0 * _morrison_true(c, et, 1e-12) for c in concs]
        res = fit_morrison_tight_binding(concs, resps, receptor_conc=et)
        self.assertTrue(math.isfinite(res.predict(et)))
        self.assertEqual(len(res.fractional_occupancy), len(concs))
        self.assertTrue(all(0.0 <= f <= 1.0 for f in res.fractional_occupancy))

    def test_spr_langmuir_noiseless_recovery(self) -> None:
        true_kon = 2.5e5
        true_koff = 1.5e-2
        true_rmax = 120.0
        conc_m = 4.0e-8  # 40 nM

        kobs = true_kon * conc_m + true_koff
        req = true_rmax * (true_kon * conc_m) / kobs

        t_assoc = [i * 10.0 for i in range(13)]  # 0..120 s
        r_assoc = [req * (1.0 - math.exp(-kobs * t)) for t in t_assoc]
        r_end = r_assoc[-1]

        t_dissoc = [120.0 + i * 15.0 for i in range(13)]  # continuing clock
        r_dissoc = [r_end * math.exp(-true_koff * (t - 120.0)) for t in t_dissoc]

        res = fit_spr_langmuir(t_assoc, r_assoc, t_dissoc, r_dissoc, conc_m, temperature_celsius=25.0)
        self.assertIsInstance(res, SPRKineticsResult)
        self.assertAlmostEqual(res.kon, true_kon, delta=true_kon * 0.005)
        self.assertAlmostEqual(res.koff, true_koff, delta=true_koff * 0.005)
        self.assertAlmostEqual(res.kd_m, true_koff / true_kon, delta=(true_koff / true_kon) * 0.01)
        self.assertAlmostEqual(res.residence_time_s, 1.0 / true_koff, delta=1.0)
        self.assertFalse(res.mass_transport_warning)
        self.assertGreater(res.r_squared, 0.99999)

    def test_spr_mass_transport_warning_trigger(self) -> None:
        true_kon = 2.5e7  # > 1e7 -> mass-transport risk
        true_koff = 2.0e-2
        true_rmax = 100.0
        conc_m = 5.0e-9

        kobs = true_kon * conc_m + true_koff
        req = true_rmax * (true_kon * conc_m) / kobs
        t_a = [0.0, 5.0, 10.0, 20.0, 40.0, 60.0]
        r_a = [req * (1.0 - math.exp(-kobs * t)) for t in t_a]
        r_end = r_a[-1]
        t_d = [0.0, 15.0, 30.0, 60.0, 90.0]
        r_d = [r_end * math.exp(-true_koff * t) for t in t_d]

        res = fit_spr_langmuir(t_a, r_a, t_d, r_d, conc_m)
        self.assertTrue(res.mass_transport_warning)
        self.assertTrue(any("mass-transport" in w.lower() for w in res.warnings))

    def test_spr_dissociation_with_bulk_jump_4param(self) -> None:
        true_kon = 1.0e5
        true_koff = 5.0e-3
        true_rmax = 150.0
        conc_m = 5.0e-8
        kobs = true_kon * conc_m + true_koff
        req = true_rmax * (true_kon * conc_m) / kobs

        t_a = [i * 20.0 for i in range(10)]
        r_a = [req * (1.0 - math.exp(-kobs * t)) for t in t_a]
        rd0 = r_a[-1] * 0.75  # 25% refractive index drop
        t_d = [i * 30.0 for i in range(10)]
        r_d = [rd0 * math.exp(-true_koff * t) for t in t_d]

        res = fit_spr_langmuir(t_a, r_a, t_d, r_d, conc_m)
        self.assertAlmostEqual(res.koff, true_koff, delta=true_koff * 0.02)
        self.assertAlmostEqual(res.r_dissoc_0, rd0, delta=0.5)
        self.assertGreater(res.r_squared, 0.9999)

    def test_calculate_binding_thermodynamics(self) -> None:
        res25 = calculate_binding_thermodynamics(1.0e-9, temperature_celsius=25.0)
        self.assertIsInstance(res25, BindingThermodynamicsResult)
        self.assertAlmostEqual(res25.ka_per_m, 1.0e9, places=1)
        expected_dg = 1.98720425864083e-3 * 298.15 * math.log(1.0e-9)
        self.assertAlmostEqual(res25.delta_g_kcal_mol, expected_dg, places=6)
        self.assertAlmostEqual(res25.delta_g_kj_mol, expected_dg * 4.184, places=5)
        self.assertLess(res25.delta_g_kcal_mol, -12.0)

        res37 = calculate_binding_thermodynamics(1.0e-9, temperature_celsius=37.0)
        self.assertAlmostEqual(res37.temperature_kelvin, 310.15, places=6)
        self.assertLess(res37.delta_g_kcal_mol, res25.delta_g_kcal_mol)

    def test_immutability_and_tuple_coercion(self) -> None:
        concs = [1.0, 3.0, 10.0, 30.0, 100.0]
        resps = [(100.0 * c) / (10.0 + c) for c in concs]
        eq = fit_one_site_binding(concs, resps)
        with self.assertRaises(FrozenInstanceError):
            eq.kd = 999.0  # type: ignore[misc]
        self.assertIsInstance(eq.residuals, tuple)
        self.assertIsInstance(eq.scatchard_coords, tuple)

        th = calculate_binding_thermodynamics(1e-6)
        with self.assertRaises(FrozenInstanceError):
            th.kd_m = 1.0  # type: ignore[misc]

    def test_html_repr_smoke(self) -> None:
        res = calculate_binding_thermodynamics(1e-8)
        html_out = res._repr_html_()
        self.assertIn("Binding Thermodynamics", html_out)
        self.assertIn("kcal/mol", html_out)

    def test_domain_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            fit_one_site_binding([1.0, float("nan"), 10.0], [10.0, 20.0, 30.0])
        with self.assertRaises(ValueError):
            fit_one_site_binding([1.0, 2.0], [10.0, 20.0])  # < 3 points
        with self.assertRaises(ValueError):
            fit_one_site_binding([1.0, 2.0, 3.0], [10.0, 20.0])  # length mismatch
        with self.assertRaises(ValueError):
            fit_one_site_binding([-1.0, 2.0, 5.0], [0.0, 10.0, 20.0])
        with self.assertRaises(ValueError):
            fit_one_site_binding([0.0, 0.0, 0.0], [0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            fit_morrison_tight_binding([1.0, 2.0, 4.0, 8.0], [1.0, 2.0, 3.0, 4.0], receptor_conc=0.0)
        with self.assertRaises(ValueError):
            calculate_binding_thermodynamics(0.0)
        with self.assertRaises(ValueError):
            calculate_binding_thermodynamics(1e-9, temperature_celsius=-273.15)
        with self.assertRaises(ValueError):
            calculate_binding_thermodynamics(True)  # type: ignore[arg-type]

    def test_spr_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            fit_spr_langmuir([0.0, 2.0, 1.0], [0.0, 5.0, 10.0], [0.0, 5.0, 10.0], [10.0, 8.0, 6.0], 1e-7)
        with self.assertRaises(ValueError):
            fit_spr_langmuir([0.0, 1.0, 2.0], [0.0, 5.0, 10.0], [0.0, 5.0, 10.0], [10.0, 8.0, 6.0], 0.0)

    def test_morrison_weak_binding_regime_warning(self) -> None:
        et = 1.0
        true_kd = 50.0  # > 10 * [E] -> weak-binding warning
        concs = [0.0, 5.0, 15.0, 40.0, 80.0, 160.0, 400.0]
        resps = [100.0 * _morrison_true(c, et, true_kd) for c in concs]
        res = fit_morrison_tight_binding(concs, resps, receptor_conc=et)
        self.assertAlmostEqual(res.kd_app, true_kd, delta=2.0)
        self.assertTrue(any("weak-binding" in w.lower() for w in res.warnings))

    def test_one_site_zero_ligand_concentration_predict(self) -> None:
        concs = [0.0, 1.0, 5.0, 20.0, 100.0]
        resps = [(100.0 * c) / (10.0 + c) + 0.2 * c for c in concs]
        res = fit_one_site_binding(concs, resps, include_nonspecific=True)
        self.assertEqual(res.predict(0.0), 0.0)
        with self.assertRaises(ValueError):
            res.predict(-1.0)

    def test_spr_thermodynamics_matches_helper(self) -> None:
        true_kon = 5.0e4
        true_koff = 2.0e-3
        conc_m = 1.0e-7
        kobs = true_kon * conc_m + true_koff
        req = 100.0 * (true_kon * conc_m) / kobs
        t_a = [i * 15.0 for i in range(10)]
        r_a = [req * (1.0 - math.exp(-kobs * t)) for t in t_a]
        t_d = [i * 30.0 for i in range(10)]
        r_d = [r_a[-1] * math.exp(-true_koff * t) for t in t_d]
        spr = fit_spr_langmuir(t_a, r_a, t_d, r_d, conc_m, temperature_celsius=37.0)
        thermo = calculate_binding_thermodynamics(spr.kd_m, temperature_celsius=37.0)
        self.assertAlmostEqual(spr.delta_g_kcal_mol, thermo.delta_g_kcal_mol, places=6)

    def test_morrison_validation_and_html(self) -> None:
        et = 10.0
        concs = [0.0, 5.0, 15.0, 40.0, 100.0]
        resps = [50.0 * _morrison_true(c, et, 2.0) for c in concs]
        res = fit_morrison_tight_binding(concs, resps, receptor_conc=et)
        self.assertIn("Morrison Tight-Binding", res._repr_html_())
        with self.assertRaises(FrozenInstanceError):
            res.kd_app = 1.0  # type: ignore[misc]
        with self.assertRaises(ValueError):
            fit_morrison_tight_binding([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], receptor_conc=et)


if __name__ == "__main__":
    unittest.main()
