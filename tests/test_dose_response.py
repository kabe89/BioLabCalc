from __future__ import annotations

import dataclasses
import math
import unittest

import biolabcalc
from biolabcalc.dose_response import (
    DoseResponseFitResult,
    ELISAInterpolationResult,
    ViabilityAnalysisResult,
    analyze_viability_curve,
    fit_4pl,
    fit_5pl,
    interpolate_elisa,
)


def _gen_5pl(concs, bottom, top, c, hill, g):
    out = []
    for x in concs:
        if x == 0.0:
            out.append(top)
        else:
            out.append(bottom + (top - bottom) / ((1.0 + (x / c) ** hill) ** g))
    return out


class TestDoseResponseModule(unittest.TestCase):
    """Sprint 3 tests for 4PL/5PL regression, ELISA inverse curves, and cell viability."""

    def test_top_level_exports_available(self) -> None:
        self.assertIs(biolabcalc.fit_4pl, fit_4pl)
        self.assertIs(biolabcalc.fit_5pl, fit_5pl)
        self.assertIs(biolabcalc.interpolate_elisa, interpolate_elisa)
        self.assertIs(biolabcalc.analyze_viability_curve, analyze_viability_curve)
        self.assertIs(biolabcalc.DoseResponseFitResult, DoseResponseFitResult)
        self.assertIs(biolabcalc.ELISAInterpolationResult, ELISAInterpolationResult)
        self.assertIs(biolabcalc.ViabilityAnalysisResult, ViabilityAnalysisResult)

    def test_fit_4pl_noiseless_inhibition_recovery(self) -> None:
        concs = [0.001, 0.01, 0.1, 0.3, 1.0, 3.0, 10.0, 100.0, 1000.0]
        true_bottom, true_top, true_ic50, true_hill = 5.0, 100.0, 1.5, 1.2
        resps = _gen_5pl(concs, true_bottom, true_top, true_ic50, true_hill, 1.0)
        fit = fit_4pl(concs, resps)
        self.assertTrue(fit.converged)
        self.assertEqual(fit.model, "4PL")
        self.assertLess(abs(fit.ic50_or_ec50 - true_ic50) / true_ic50, 0.005)
        self.assertLess(abs(fit.hill_slope - true_hill) / true_hill, 0.005)
        self.assertGreater(fit.r_squared, 0.9999)
        self.assertLess(fit.rmse, 1e-3)
        self.assertEqual(len(fit.residuals), len(concs))
        self.assertLess(fit.ci95_ic50[0], fit.ic50_or_ec50)
        self.assertGreater(fit.ci95_ic50[1], fit.ic50_or_ec50)

    def test_fit_4pl_noiseless_activation_with_zero_concentration(self) -> None:
        concs = [0.0, 0.01, 0.1, 1.0, 10.0, 100.0, 1000.0]
        true_ec50 = 4.2
        resps = [0.1 + (2.5 - 0.1) / (1.0 + (x / true_ec50) ** 1.4) for x in concs]
        fit = fit_4pl(concs, resps)
        self.assertTrue(fit.converged)
        self.assertLess(abs(fit.ic50_or_ec50 - true_ec50) / true_ec50, 0.005)

    def test_fit_4pl_elisa_ascending_curve_recovery(self) -> None:
        concs = [0.1, 0.5, 2.0, 8.0, 32.0, 128.0, 512.0, 2048.0]
        # Monotonic increasing ELISA signal (bottom > top at 0 -> rising curve)
        resps = _gen_5pl(concs, 2.8, 0.05, 45.0, 1.1, 1.0)
        fit = fit_4pl(concs, resps)
        self.assertTrue(fit.converged)
        self.assertLess(abs(fit.ic50_or_ec50 - 45.0) / 45.0, 0.005)
        self.assertGreater(fit.r_squared, 0.9999)

    def test_fit_5pl_asymmetric_superior_aicc_over_4pl(self) -> None:
        concs = [0.01, 0.05, 0.2, 0.8, 2.0, 5.0, 15.0, 50.0, 200.0, 1000.0, 5000.0]
        resps = _gen_5pl(concs, 0.08, 2.6, 12.0, 1.35, 3.4)
        f4 = fit_4pl(concs, resps)
        f5 = fit_5pl(concs, resps)
        self.assertTrue(f5.converged)
        self.assertEqual(f5.model, "5PL")
        self.assertLess(f5.aic_c, f4.aic_c)
        self.assertLess(f5.rmse, f4.rmse)
        expected_ec50 = 12.0 * ((2.0 ** (1.0 / 3.4) - 1.0) ** (1.0 / 1.35))
        self.assertLess(abs(f5.ic50_or_ec50 - expected_ec50) / expected_ec50, 0.01)

    def test_fit_5pl_predict_matches_observations(self) -> None:
        concs = [0.1, 1.0, 5.0, 20.0, 80.0, 320.0, 1280.0]
        resps = _gen_5pl(concs, 0.05, 3.0, 25.0, 1.1, 2.2)
        fit = fit_5pl(concs, resps)
        for c, y in zip(concs, resps):
            self.assertAlmostEqual(fit.predict(c), y, places=2)

    def test_interpolate_elisa_exact_inversion_and_dilution_scaling(self) -> None:
        concs = [0.1, 0.5, 2.0, 8.0, 32.0, 128.0, 512.0, 2048.0]
        resps = _gen_5pl(concs, 3.1, 0.1, 30.0, 1.15, 1.8)
        fit = fit_5pl(concs, resps)
        target_raw = 18.5
        sig = fit.predict(target_raw)
        res = interpolate_elisa(fit, sig, dilution_factor=10.0)
        self.assertEqual(res.status_flag, "OK")
        self.assertTrue(res.within_range)
        self.assertIsNotNone(res.raw_concentration)
        self.assertLess(abs(res.raw_concentration - target_raw) / target_raw, 0.005)
        self.assertAlmostEqual(res.final_concentration, res.raw_concentration * 10.0, places=6)

    def test_interpolate_elisa_out_of_range_no_complex_crash(self) -> None:
        concs = [0.1, 1.0, 10.0, 100.0, 1000.0]
        resps = _gen_5pl(concs, 0.1, 2.5, 15.0, 1.2, 1.5)
        fit = fit_5pl(concs, resps)
        for oob in (-0.5, 0.05, 0.1, 2.5, 3.5, 100.0):
            res = interpolate_elisa(fit, oob, dilution_factor=5.0)
            self.assertEqual(res.status_flag, "OUT_OF_RANGE")
            self.assertFalse(res.within_range)
            self.assertIsNone(res.raw_concentration)
            self.assertIsNone(res.final_concentration)

    def test_interpolate_elisa_lloq_and_uloq_flags(self) -> None:
        concs = [0.5, 2.0, 8.0, 32.0, 128.0, 512.0]
        resps = _gen_5pl(concs, 0.05, 2.5, 25.0, 1.2, 1.0)
        fit = fit_4pl(concs, resps)
        low_res = interpolate_elisa(fit, fit.predict(1.0), dilution_factor=2.0, lloq=2.0, uloq=200.0)
        self.assertEqual(low_res.status_flag, "BELOW_LLOQ")
        self.assertFalse(low_res.within_range)
        high_res = interpolate_elisa(fit, fit.predict(300.0), dilution_factor=2.0, lloq=2.0, uloq=200.0)
        self.assertEqual(high_res.status_flag, "ABOVE_ULOQ")
        self.assertFalse(high_res.within_range)

    def test_viability_curve_normalization_and_ic50(self) -> None:
        concs = [0.01, 0.1, 1.0, 10.0, 100.0, 1000.0]
        blank = [0.08, 0.09, 0.07]  # mean 0.08
        vehicle = [1.08, 1.08]  # mean 1.08 -> denom = 1.00
        viability_pct = _gen_5pl(concs, 5.0, 100.0, 12.5, 1.1, 1.0)
        raw_abs = [0.08 + (p / 100.0) * 1.0 for p in viability_pct]
        res = analyze_viability_curve(concs, raw_abs, vehicle_signals=vehicle, blank_signals=blank)
        self.assertAlmostEqual(res.blank_mean, 0.08, places=6)
        self.assertAlmostEqual(res.vehicle_mean, 1.08, places=6)
        self.assertIsNotNone(res.ic50)
        self.assertLess(abs(res.ic50 - 12.5) / 12.5, 0.01)

    def test_viability_zero_denominator_guard(self) -> None:
        concs = [0.1, 1.0, 10.0, 100.0]
        with self.assertRaisesRegex(ValueError, "denominator"):
            analyze_viability_curve(concs, [0.5, 0.4, 0.3, 0.2], vehicle_signals=[0.1, 0.1], blank_signals=[0.1, 0.1])

    def test_domain_validation_nan_inf_negative_and_length(self) -> None:
        with self.assertRaises(ValueError):
            fit_4pl([1.0, 2.0, 3.0], [10.0, 5.0, 2.0])
        with self.assertRaises(ValueError):
            fit_5pl([1.0, 2.0, 3.0, 4.0], [10.0, 5.0, 2.0, 1.0])
        with self.assertRaises(ValueError):
            fit_4pl([1.0, 2.0, 3.0, 4.0], [10.0, 5.0, 2.0])
        with self.assertRaises(ValueError):
            fit_4pl([1.0, float("nan"), 3.0, 4.0], [10.0, 5.0, 2.0, 1.0])
        with self.assertRaises(ValueError):
            fit_4pl([1.0, 2.0, 3.0, 4.0], [10.0, float("inf"), 2.0, 1.0])
        with self.assertRaises(ValueError):
            fit_4pl([-1.0, 1.0, 10.0, 100.0], [100.0, 80.0, 20.0, 5.0])
        with self.assertRaises(ValueError):
            fit_4pl([0.0, 0.0, 0.0, 0.0], [100.0, 99.0, 98.0, 97.0])

    def test_elisa_invalid_inputs_rejected(self) -> None:
        concs = [0.1, 1.0, 10.0, 100.0]
        fit = fit_4pl(concs, [1.0, 0.8, 0.2, 0.05])
        with self.assertRaises(ValueError):
            interpolate_elisa(fit, float("nan"))
        with self.assertRaises(ValueError):
            interpolate_elisa(fit, 0.5, dilution_factor=0.0)
        with self.assertRaises(ValueError):
            interpolate_elisa(fit, 0.5, dilution_factor=-2.0)

    def test_frozen_dataclass_immutability_and_tuple_coercion(self) -> None:
        concs = [0.1, 1.0, 10.0, 100.0, 1000.0]
        fit = fit_4pl(concs, [100.0, 85.0, 50.0, 15.0, 2.0])
        self.assertIsInstance(fit.residuals, tuple)
        self.assertIsInstance(fit.ci95_ic50, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            fit.ic50_or_ec50 = 999.0  # type: ignore[misc]
        elisa = interpolate_elisa(fit, 50.0, lloq=100.0)
        self.assertIsInstance(elisa.warnings, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            elisa.status_flag = "HACKED"  # type: ignore[misc]

    def test_repr_html_xss_escaping(self) -> None:
        payload = "<script>alert(1)</script>"
        fake_fit = DoseResponseFitResult(
            model=payload,
            bottom=0.0,
            top=100.0,
            ic50_or_ec50=10.0,
            hill_slope=1.0,
            asymmetry_g=1.0,
            inflection_c=10.0,
            r_squared=0.99,
            rmse=0.1,
            aic_c=1.0,
            ci95_ic50=(8.0, 12.0),
            residuals=(0.1,),
            converged=True,
            iterations=10,
        )
        rendered = fake_fit._repr_html_()
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)

        fake_elisa = ELISAInterpolationResult(
            observed_signal=1.0,
            dilution_factor=1.0,
            raw_concentration=10.0,
            final_concentration=10.0,
            status_flag=payload,
            within_range=True,
        )
        self.assertNotIn("<script>", fake_elisa._repr_html_())

    def test_fit_5pl_less_than_one_asymmetry_recovery(self) -> None:
        concs = [0.005, 0.02, 0.08, 0.3, 1.2, 5.0, 20.0, 80.0, 320.0, 1280.0]
        resps = _gen_5pl(concs, 2.0, 98.0, 8.0, 1.4, 0.45)
        f4 = fit_4pl(concs, resps)
        f5 = fit_5pl(concs, resps)
        self.assertTrue(f5.converged)
        self.assertLess(f5.aic_c, f4.aic_c)
        expected_ic50 = 8.0 * ((2.0 ** (1.0 / 0.45) - 1.0) ** (1.0 / 1.4))
        self.assertLess(abs(f5.ic50_or_ec50 - expected_ic50) / expected_ic50, 0.02)

    def test_elisa_midpoint_signal_recovers_ec50(self) -> None:
        concs = [0.1, 1.0, 10.0, 100.0, 1000.0]
        resps = _gen_5pl(concs, 2.0, 0.0, 10.0, 1.0, 1.0)
        fit = fit_4pl(concs, resps)
        mid = 0.5 * (fit.top + fit.bottom)
        res = interpolate_elisa(fit, mid, dilution_factor=1.0)
        self.assertEqual(res.status_flag, "OK")
        self.assertAlmostEqual(res.raw_concentration, fit.ic50_or_ec50, places=2)

    def test_viability_default_blank_zero_and_immutability(self) -> None:
        concs = [0.01, 0.1, 1.0, 10.0, 100.0, 1000.0]
        pct = _gen_5pl(concs, 0.0, 100.0, 5.0, 1.0, 1.0)
        res = analyze_viability_curve(concs, pct, vehicle_signals=[100.0, 100.0])
        self.assertEqual(res.blank_mean, 0.0)
        self.assertIsNotNone(res.ic50)
        self.assertLess(abs(res.ic50 - 5.0) / 5.0, 0.01)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            res.ic50 = 1.0  # type: ignore[misc]
        self.assertIn("Cell Viability Curve", res._repr_html_())

    def test_fit_4pl_noisy_replicates_stable_convergence(self) -> None:
        concs = [0.01, 0.01, 0.1, 0.1, 1.0, 1.0, 10.0, 10.0, 100.0, 100.0]
        base = _gen_5pl([0.01, 0.1, 1.0, 10.0, 100.0], 5.0, 95.0, 2.5, 1.0, 1.0)
        resps = []
        for idx, b in enumerate(base):
            resps.extend([b + 1.2, b - 1.2])
        fit = fit_4pl(concs, resps)
        self.assertTrue(fit.converged)
        self.assertLess(abs(fit.ic50_or_ec50 - 2.5) / 2.5, 0.05)


if __name__ == "__main__":
    unittest.main()
