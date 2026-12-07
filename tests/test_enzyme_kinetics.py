from __future__ import annotations

import dataclasses
import math
import unittest

import biolabcalc
from biolabcalc.enzyme_kinetics import (
    ChengPrusoffResult,
    EnzymeInhibitionResult,
    InitialVelocityResult,
    MichaelisMentenResult,
    SubstrateInhibitionResult,
    cheng_prusoff_ki,
    compute_initial_velocity,
    fit_enzyme_inhibition,
    fit_michaelis_menten,
    fit_substrate_inhibition,
)


class TestEnzymeKineticsModule(unittest.TestCase):
    """Sprint 4 tests for Michaelis-Menten, substrate/reversible inhibition, Cheng-Prusoff, v0."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.fit_michaelis_menten, fit_michaelis_menten)
        self.assertIs(biolabcalc.fit_enzyme_inhibition, fit_enzyme_inhibition)
        self.assertIs(biolabcalc.cheng_prusoff_ki, cheng_prusoff_ki)
        self.assertIs(biolabcalc.compute_initial_velocity, compute_initial_velocity)

    def test_michaelis_menten_noiseless_recovery_and_kcat(self) -> None:
        s = [1.0, 2.5, 5.0, 10.0, 25.0, 50.0, 100.0]
        true_vm, true_km = 120.0, 12.5
        v = [(true_vm * x) / (true_km + x) for x in s]
        res = fit_michaelis_menten(s, v, enzyme_conc=2.0)
        self.assertIsInstance(res, MichaelisMentenResult)
        self.assertTrue(res.converged)
        self.assertLess(abs(res.vmax - true_vm) / true_vm, 0.005)
        self.assertLess(abs(res.km - true_km) / true_km, 0.005)
        self.assertAlmostEqual(res.kcat, res.vmax / 2.0, places=4)
        self.assertAlmostEqual(res.catalytic_efficiency, res.kcat / res.km, places=4)
        self.assertGreater(res.r_squared, 0.9999)

    def test_michaelis_menten_without_enzyme_conc(self) -> None:
        s = [0.0, 5.0, 15.0, 45.0, 135.0]
        v = [(50.0 * x) / (15.0 + x) for x in s]
        res = fit_michaelis_menten(s, v)
        self.assertIsNone(res.kcat)
        self.assertIsNone(res.catalytic_efficiency)
        self.assertAlmostEqual(res.predict(15.0), 25.0, places=2)

    def test_substrate_inhibition_haldane_recovery(self) -> None:
        s = [1.0, 2.5, 5.0, 10.0, 20.0, 40.0, 80.0, 160.0]
        vm, km, ksi = 200.0, 10.0, 40.0
        v = [(vm * x) / (km + x * (1.0 + x / ksi)) for x in s]
        res = fit_substrate_inhibition(s, v)
        self.assertIsInstance(res, SubstrateInhibitionResult)
        self.assertTrue(res.converged)
        self.assertLess(abs(res.vmax - vm) / vm, 0.01)
        self.assertLess(abs(res.km - km) / km, 0.02)
        self.assertLess(abs(res.ksi - ksi) / ksi, 0.02)
        self.assertAlmostEqual(res.s_peak, math.sqrt(res.km * res.ksi), places=4)

    def test_global_inhibition_identifies_competitive(self) -> None:
        s_grid = [2.0, 5.0, 10.0, 25.0, 60.0]
        i_grid = [0.0, 5.0, 15.0, 40.0]
        s_vals, i_vals, v_vals = [], [], []
        vm, km, ki = 100.0, 10.0, 8.0
        for inh in i_grid:
            for s in s_grid:
                s_vals.append(s)
                i_vals.append(inh)
                v_vals.append((vm * s) / (km * (1.0 + inh / ki) + s))
        res = fit_enzyme_inhibition(s_vals, i_vals, v_vals)
        self.assertIsInstance(res, EnzymeInhibitionResult)
        self.assertEqual(res.best_mechanism, "competitive")
        self.assertEqual(len(res.model_scores), 4)
        self.assertLess(abs(res.ki - ki) / ki, 0.01)

    def test_global_inhibition_identifies_uncompetitive(self) -> None:
        s_grid = [2.0, 5.0, 10.0, 25.0, 60.0]
        i_grid = [0.0, 5.0, 15.0, 40.0]
        s_vals, i_vals, v_vals = [], [], []
        vm, km, ki = 80.0, 10.0, 12.0
        for inh in i_grid:
            for s in s_grid:
                s_vals.append(s)
                i_vals.append(inh)
                v_vals.append((vm * s) / (km + s * (1.0 + inh / ki)))
        res = fit_enzyme_inhibition(s_vals, i_vals, v_vals)
        self.assertEqual(res.best_mechanism, "uncompetitive")
        self.assertLess(abs(res.ki - ki) / ki, 0.01)

    def test_global_inhibition_identifies_non_competitive(self) -> None:
        s_grid = [2.0, 5.0, 10.0, 25.0, 60.0]
        i_grid = [0.0, 5.0, 15.0, 40.0]
        s_vals, i_vals, v_vals = [], [], []
        vm, km, ki = 90.0, 12.0, 10.0
        for inh in i_grid:
            for s in s_grid:
                s_vals.append(s)
                i_vals.append(inh)
                v_vals.append((vm * s) / ((km + s) * (1.0 + inh / ki)))
        res = fit_enzyme_inhibition(s_vals, i_vals, v_vals)
        self.assertEqual(res.best_mechanism, "non_competitive")
        self.assertLess(abs(res.ki - ki) / ki, 0.01)

    def test_global_inhibition_identifies_mixed(self) -> None:
        s_grid = [1.0, 3.0, 8.0, 20.0, 60.0, 150.0]
        i_grid = [0.0, 4.0, 12.0, 36.0]
        s_vals, i_vals, v_vals = [], [], []
        vm, km, ki, alpha = 110.0, 10.0, 5.0, 4.5
        for inh in i_grid:
            for s in s_grid:
                s_vals.append(s)
                i_vals.append(inh)
                v_vals.append((vm * s) / (km * (1.0 + inh / ki) + s * (1.0 + inh / (alpha * ki))))
        res = fit_enzyme_inhibition(s_vals, i_vals, v_vals)
        self.assertEqual(res.best_mechanism, "mixed")
        self.assertIsNotNone(res.alpha)
        self.assertLess(abs(res.ki - ki) / ki, 0.02)

    def test_cheng_prusoff_standard_regime(self) -> None:
        res = cheng_prusoff_ki(ic50=30.0, substrate_conc=20.0, km=10.0, enzyme_conc=0.2)
        self.assertIsInstance(res, ChengPrusoffResult)
        self.assertAlmostEqual(res.ki, 10.0, places=6)
        self.assertFalse(res.tight_binding_warning)
        self.assertFalse(res.morrison_recommended)

    def test_cheng_prusoff_tight_binding_morrison_flag(self) -> None:
        res = cheng_prusoff_ki(ic50=30.0, substrate_conc=20.0, km=10.0, enzyme_conc=2.0)
        self.assertAlmostEqual(res.ki, 10.0, places=6)
        self.assertAlmostEqual(res.e_to_ki_ratio, 0.2, places=6)
        self.assertTrue(res.tight_binding_warning)
        self.assertTrue(res.morrison_recommended)

    def test_compute_initial_velocity_raw_and_beer_lambert(self) -> None:
        times = [0.0, 10.0, 20.0, 30.0, 40.0, 100.0, 200.0]
        # Linear rate 0.05 AU/s for first 5 points, plateaus afterwards
        abs_vals = [0.0, 0.5, 1.0, 1.5, 2.0, 2.2, 2.25]
        res_raw = compute_initial_velocity(times, abs_vals)
        self.assertIsInstance(res_raw, InitialVelocityResult)
        self.assertEqual(res_raw.window_size, 5)
        self.assertAlmostEqual(res_raw.initial_velocity, 0.05, places=4)
        self.assertGreater(res_raw.r_squared, 0.999)

        res_conc = compute_initial_velocity(times, abs_vals, pathlength_cm=0.5, extinction_coeff=10.0)
        self.assertAlmostEqual(res_conc.initial_velocity, 0.05 / 5.0, places=5)
        self.assertEqual(res_conc.unit, "conc/time")

    def test_compute_initial_velocity_explicit_window(self) -> None:
        times = [0.0, 1.0, 2.0, 3.0, 4.0]
        vals = [1.0, 3.0, 5.0, 5.5, 5.6]
        res = compute_initial_velocity(times, vals, window_points=3)
        self.assertEqual(res.window_size, 3)
        self.assertAlmostEqual(res.initial_velocity, 2.0, places=6)

    def test_domain_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            fit_michaelis_menten([1.0, 2.0], [1.0, 2.0])
        with self.assertRaises(ValueError):
            fit_michaelis_menten([-1.0, 1.0, 2.0], [0.0, 1.0, 2.0])
        with self.assertRaises(ValueError):
            fit_substrate_inhibition([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
        with self.assertRaises(ValueError):
            fit_enzyme_inhibition([1.0] * 6, [0.0] * 6, [1.0] * 6)
        with self.assertRaises(ValueError):
            cheng_prusoff_ki(0.0, 10.0, 10.0)
        with self.assertRaises(ValueError):
            compute_initial_velocity([0.0, 2.0, 1.0], [0.0, 1.0, 2.0])

    def test_frozen_immutability_and_html_repr(self) -> None:
        mm = fit_michaelis_menten([1.0, 5.0, 10.0, 50.0], [9.1, 33.3, 50.0, 83.3])
        self.assertIsInstance(mm.residuals, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            mm.vmax = 500.0  # type: ignore[misc]
        self.assertIn("Michaelis-Menten Kinetics", mm._repr_html_())

        cp = cheng_prusoff_ki(10.0, 10.0, 10.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            cp.ki = 1.0  # type: ignore[misc]
        self.assertIn("Cheng-Prusoff", cp._repr_html_())

    def test_nan_inf_rejection_in_kinetics(self) -> None:
        with self.assertRaises(ValueError):
            fit_michaelis_menten([1.0, float("nan"), 10.0], [1.0, 2.0, 3.0])
        with self.assertRaises(ValueError):
            cheng_prusoff_ki(10.0, float("inf"), 10.0)

    def test_substrate_inhibition_invalid_lengths(self) -> None:
        with self.assertRaises(ValueError):
            fit_substrate_inhibition([1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0])

    def test_inhibition_result_immutability_and_html(self) -> None:
        s_vals = [2.0, 10.0, 50.0, 2.0, 10.0, 50.0]
        i_vals = [0.0, 0.0, 0.0, 10.0, 10.0, 10.0]
        v_vals = [(100.0 * s) / (10.0 * (1.0 + i / 5.0) + s) for s, i in zip(s_vals, i_vals)]
        inh = fit_enzyme_inhibition(s_vals, i_vals, v_vals)
        self.assertIsInstance(inh.model_scores, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            inh.best_mechanism = "other"  # type: ignore[misc]
        self.assertIn("Reversible Inhibition", inh._repr_html_())


if __name__ == "__main__":
    unittest.main()
