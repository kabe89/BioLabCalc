"""Tests for biolabcalc.thermal_shift (Savitzky-Golay DSF derivative & Boltzmann fitting)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
import random
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import biolabcalc
from biolabcalc.thermal_shift import (
    ThermalShiftComparisonResult,
    ThermalShiftResult,
    analyze_thermal_shift,
    compare_thermal_shifts,
    savitzky_golay_smooth_and_derivative,
)


def _simulate_dsf(
    temps: list[float],
    bottom: float,
    top: float,
    tm: float,
    slope_a: float,
    quench_after: float = 0.0,
) -> list[float]:
    out = []
    for t in temps:
        sig = bottom + (top - bottom) / (1.0 + math.exp((tm - t) / slope_a))
        if quench_after > 0.0 and t > tm + 6.0:
            sig -= quench_after * (t - (tm + 6.0))
        out.append(sig)
    return out


class TestThermalShift(unittest.TestCase):
    def test_public_exports(self) -> None:
        for sym in (
            "SUPPORTED_SG_WINDOWS",
            "ThermalShiftResult",
            "ThermalShiftComparisonResult",
            "savitzky_golay_smooth_and_derivative",
            "analyze_thermal_shift",
            "compare_thermal_shifts",
        ):
            self.assertTrue(hasattr(biolabcalc, sym), f"Missing public export: {sym}")

    def test_savitzky_golay_exact_cubic_windows(self) -> None:
        temps = [float(20 + i) for i in range(25)]
        # Exact quadratic f(T) = 2*T^2 - 50*T + 400 -> df/dT = 4*T - 50
        fluo = [2.0 * t * t - 50.0 * t + 400.0 for t in temps]
        for w in (5, 7, 9):
            sm, d1 = savitzky_golay_smooth_and_derivative(temps, fluo, window_size=w)
            self.assertEqual(len(sm), len(temps))
            self.assertEqual(len(d1), len(temps))
            for idx in range(len(temps)):
                self.assertAlmostEqual(sm[idx], fluo[idx], places=6)
                expected_slope = 4.0 * temps[idx] - 50.0
                self.assertAlmostEqual(d1[idx], expected_slope, places=6)

    def test_savitzky_golay_invalid_window_rejected(self) -> None:
        temps = [float(i) for i in range(15)]
        fluo = [float(i * i) for i in range(15)]
        with self.assertRaises(ValueError):
            savitzky_golay_smooth_and_derivative(temps, fluo, window_size=6)
        with self.assertRaises(ValueError):
            savitzky_golay_smooth_and_derivative(temps, fluo, window_size=3)

    def test_noiseless_dsf_recovery_with_post_peak_trim(self) -> None:
        temps = [25.0 + 0.5 * i for i in range(121)]  # 25..85 C
        true_tm = 54.3
        true_a = 1.8
        fluo = _simulate_dsf(temps, bottom=200.0, top=2200.0, tm=true_tm, slope_a=true_a, quench_after=85.0)

        res = analyze_thermal_shift(temps, fluo, trim_post_peak=True, window_size=7)
        self.assertIsInstance(res, ThermalShiftResult)
        self.assertTrue(res.converged)
        self.assertAlmostEqual(res.tm_derivative_c, true_tm, delta=0.25)
        self.assertAlmostEqual(res.tm_boltzmann_c, true_tm, delta=0.1)
        self.assertAlmostEqual(res.slope_a, true_a, delta=0.08)
        self.assertFalse(res.high_initial_baseline_warning)
        self.assertGreater(res.r_squared, 0.999)
        self.assertLess(len(res.temperatures_fitted_c), len(temps))

    def test_trim_post_peak_improves_fit_over_untrimmed_quenching(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(70)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=2500.0, tm=50.0, slope_a=2.0, quench_after=120.0)

        trimmed = analyze_thermal_shift(temps, fluo, trim_post_peak=True)
        untrimmed = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        self.assertGreater(trimmed.r_squared, untrimmed.r_squared)
        self.assertLess(abs(trimmed.tm_boltzmann_c - 50.0), 0.25)

    def test_noisy_dsf_recovery(self) -> None:
        rng = random.Random(42)
        temps = [25.0 + 0.5 * i for i in range(110)]
        fluo = _simulate_dsf(temps, bottom=300.0, top=1800.0, tm=58.0, slope_a=2.2, quench_after=40.0)
        noisy = [y + rng.gauss(0.0, 12.0) for y in fluo]

        res = analyze_thermal_shift(temps, noisy, trim_post_peak=True, window_size=9)
        self.assertAlmostEqual(res.tm_derivative_c, 58.0, delta=1.0)
        self.assertAlmostEqual(res.tm_boltzmann_c, 58.0, delta=0.5)
        self.assertGreater(res.r_squared, 0.99)

    def test_van_t_hoff_enthalpy_formula_and_sign(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(60)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=1500.0, tm=55.0, slope_a=2.0)
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        t_k = res.tm_boltzmann_c + 273.15
        expected_dh = 1.98720425864083e-3 * (t_k * t_k) / res.slope_a
        self.assertGreater(res.van_t_hoff_dh_kcal, 50.0)
        self.assertAlmostEqual(res.van_t_hoff_dh_kcal, expected_dh, places=5)

    def test_high_initial_baseline_warning_preunfolded(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(60)]
        # Static high hydrophobic background: 2000 -> 2600
        fluo = _simulate_dsf(temps, bottom=2000.0, top=2600.0, tm=55.0, slope_a=2.0)
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        self.assertTrue(res.high_initial_baseline_warning)
        self.assertTrue(any("baseline" in w.lower() for w in res.warnings))

    def test_high_initial_baseline_warning_early_melting(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(50)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=1100.0, tm=25.5, slope_a=2.0)
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        self.assertTrue(res.high_initial_baseline_warning)

    def test_unsorted_inputs_are_handled(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(40)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=1100.0, tm=45.0, slope_a=1.5)
        pairs = list(zip(temps, fluo))
        pairs.reverse()
        res = analyze_thermal_shift([p[0] for p in pairs], [p[1] for p in pairs], trim_post_peak=False)
        self.assertAlmostEqual(res.tm_boltzmann_c, 45.0, delta=0.1)

    def test_compare_thermal_shifts_stabilization_and_destabilization(self) -> None:
        apo = [51.9, 52.1, 52.0, 52.2]
        lig = [56.8, 57.1, 57.0, 56.9]
        stab = compare_thermal_shifts(apo, lig)
        self.assertIsInstance(stab, ThermalShiftComparisonResult)
        self.assertAlmostEqual(stab.delta_tm_c, 4.9, delta=0.1)
        self.assertLess(stab.welch_p_value, 1e-5)
        self.assertTrue(stab.significant_at_05)
        self.assertTrue(stab.stabilized)
        self.assertFalse(stab.destabilized)

        destab = compare_thermal_shifts(lig, apo)
        self.assertLess(destab.delta_tm_c, -4.5)
        self.assertTrue(destab.destabilized)
        self.assertFalse(destab.stabilized)

        ns_comp = compare_thermal_shifts([52.0, 52.5, 51.8], [52.1, 52.6, 51.9])
        self.assertFalse(ns_comp.significant_at_05)

    def test_predict_and_immutability_and_html(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(40)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=1100.0, tm=45.0, slope_a=2.0)
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        self.assertLess(res.predict(30.0), res.predict(45.0))
        self.assertLess(res.predict(45.0), res.predict(60.0))

        with self.assertRaises(FrozenInstanceError):
            res.tm_boltzmann_c = 99.0  # type: ignore[misc]
        self.assertIsInstance(res.df_dt, tuple)
        self.assertIn("Thermal Shift Assay", res._repr_html_())

        comp = compare_thermal_shifts([50.0, 50.2], [54.0, 54.2])
        with self.assertRaises(FrozenInstanceError):
            comp.delta_tm_c = 0.0  # type: ignore[misc]
        self.assertIn("Thermal Shift", comp._repr_html_())

    def test_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            analyze_thermal_shift([25.0, 26.0, 27.0], [100.0, 200.0, 300.0])  # < window_size
        with self.assertRaises(ValueError):
            analyze_thermal_shift([25.0, 25.0, 27.0, 28.0, 29.0, 30.0, 31.0], [1.0] * 7)
        with self.assertRaises(ValueError):
            analyze_thermal_shift([25.0, 26.0, 27.0, 28.0, 29.0, 30.0, 31.0], [1.0] * 6)
        with self.assertRaises(ValueError):
            compare_thermal_shifts([52.0], [56.0, 56.2])
        with self.assertRaises(ValueError):
            compare_thermal_shifts([52.0, float("nan")], [56.0, 56.2])

    def test_savitzky_golay_strictly_increasing_required(self) -> None:
        with self.assertRaises(ValueError):
            savitzky_golay_smooth_and_derivative(
                [30.0, 29.0, 31.0, 32.0, 33.0],
                [10.0, 11.0, 12.0, 13.0, 14.0],
                window_size=5,
            )

    def test_predict_rejects_unphysical_temperature(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(30)]
        fluo = _simulate_dsf(temps, bottom=100.0, top=1100.0, tm=40.0, slope_a=2.0)
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        with self.assertRaises(ValueError):
            res.predict(-300.0)

    def test_flat_curve_emits_no_positive_peak_or_baseline_warning(self) -> None:
        temps = [25.0 + 1.0 * i for i in range(25)]
        fluo = [500.0 for _ in temps]
        res = analyze_thermal_shift(temps, fluo, trim_post_peak=False)
        self.assertTrue(len(res.warnings) >= 1)


if __name__ == "__main__":
    unittest.main()
