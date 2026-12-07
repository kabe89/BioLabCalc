from __future__ import annotations

import dataclasses
import math
import unittest

import biolabcalc
from biolabcalc.qpcr import (
    DDCtResult,
    MIQEQCResult,
    MeltCurveResult,
    PfafflResult,
    analyze_ddct,
    analyze_melt_curve,
    analyze_pfaffl,
    evaluate_miqe_qc,
)


class TestQPCRModule(unittest.TestCase):
    """Sprint 5 tests for Livak ddCt, Pfaffl efficiency ratio, melt curve, and MIQE QC."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.analyze_ddct, analyze_ddct)
        self.assertIs(biolabcalc.analyze_pfaffl, analyze_pfaffl)
        self.assertIs(biolabcalc.analyze_melt_curve, analyze_melt_curve)
        self.assertIs(biolabcalc.evaluate_miqe_qc, evaluate_miqe_qc)

    def test_ddct_livak_upregulation_exact(self) -> None:
        # Target drops by 3 cycles (2^3 = 8x upregulation) when ref is unchanged
        res = analyze_ddct(
            control_target_cts=[24.0, 24.2, 23.8],
            control_ref_cts={"GAPDH": [18.0, 18.05, 17.95]},
            treatment_target_cts=[21.0, 21.2, 20.8],
            treatment_ref_cts={"GAPDH": [18.0, 18.05, 17.95]},
            target_gene="IL6",
        )
        self.assertIsInstance(res, DDCtResult)
        self.assertAlmostEqual(res.delta_delta_ct, -3.0, places=4)
        self.assertAlmostEqual(res.fold_change, 8.0, places=2)
        self.assertAlmostEqual(res.log2_fold_change, 3.0, places=4)
        self.assertIsNotNone(res.p_value)
        self.assertLess(res.p_value, 1e-4)
        self.assertTrue(res.significant)

    def test_ddct_multi_reference_geometric_normalization(self) -> None:
        # Two reference genes shift symmetrically -> average ref Ct constant -> ddCt exact -2.0 (4x)
        res = analyze_ddct(
            control_target_cts=[22.0, 22.0],
            control_ref_cts={"GAPDH": [18.0, 18.0], "ACTB": [20.0, 20.0]},
            treatment_target_cts=[20.0, 20.0],
            treatment_ref_cts={"GAPDH": [19.0, 19.0], "ACTB": [19.0, 19.0]},
        )
        self.assertAlmostEqual(res.delta_delta_ct, -2.0, places=6)
        self.assertAlmostEqual(res.fold_change, 4.0, places=6)
        self.assertEqual(res.reference_genes, ("ACTB", "GAPDH"))

    def test_ddct_single_replicate_skips_welch_gracefully(self) -> None:
        res = analyze_ddct(
            control_target_cts=[25.0],
            control_ref_cts={"GAPDH": [18.0]},
            treatment_target_cts=[23.0],
            treatment_ref_cts={"GAPDH": [18.0]},
        )
        self.assertAlmostEqual(res.fold_change, 4.0, places=5)
        self.assertIsNone(res.p_value)
        self.assertTrue(len(res.warnings) > 0)

    def test_pfaffl_equal_efficiency_matches_ddct(self) -> None:
        res = analyze_pfaffl(
            control_target_cts=[25.0, 25.0],
            treatment_target_cts=[23.0, 23.0],
            control_ref_cts=[18.0, 18.0],
            treatment_ref_cts=[18.0, 18.0],
            e_target=2.0,
            e_ref=2.0,
        )
        self.assertIsInstance(res, PfafflResult)
        self.assertAlmostEqual(res.ratio, 4.0, places=6)
        self.assertAlmostEqual(res.log2_fold_change, 2.0, places=6)

    def test_pfaffl_unequal_efficiency_correction(self) -> None:
        res = analyze_pfaffl(
            control_target_cts=[26.0],
            treatment_target_cts=[23.0],
            control_ref_cts=[19.0],
            treatment_ref_cts=[18.0],
            e_target=1.9,
            e_ref=2.05,
        )
        expected = (1.9 ** 3.0) / (2.05 ** 1.0)
        self.assertAlmostEqual(res.ratio, expected, places=6)

    def test_melt_curve_clean_single_amplicon_peak(self) -> None:
        temps = [65.0 + 0.5 * i for i in range(61)]  # 65..95 C
        tm = 84.5
        fluo = [1.0 / (1.0 + math.exp((t - tm) / 0.8)) for t in temps]
        res = analyze_melt_curve(temps, fluo)
        self.assertIsInstance(res, MeltCurveResult)
        self.assertAlmostEqual(res.primary_tm_c, tm, delta=0.6)
        self.assertTrue(res.single_specific_peak)
        self.assertFalse(res.primer_dimer_detected)

    def test_melt_curve_detects_primer_dimer_peak(self) -> None:
        temps = [65.0 + 0.5 * i for i in range(61)]
        # Double sigmoid: dimer at 73 C + amplicon at 86 C
        fluo = [
            0.35 / (1.0 + math.exp((t - 73.0) / 0.7)) + 0.65 / (1.0 + math.exp((t - 86.0) / 0.7))
            for t in temps
        ]
        res = analyze_melt_curve(temps, fluo, min_relative_prominence=0.1)
        self.assertAlmostEqual(res.primary_tm_c, 86.0, delta=0.6)
        self.assertTrue(res.primer_dimer_detected)
        self.assertFalse(res.single_specific_peak)
        self.assertEqual(len(res.peaks), 2)

    def test_miqe_qc_pass_and_failure_flags(self) -> None:
        ok = evaluate_miqe_qc(
            replicate_cts=[20.1, 20.15, 20.2],
            ntc_ct=39.0,
            amplification_efficiency_pct=98.5,
            standard_curve_r2=0.996,
            min_sample_ct=20.1,
        )
        self.assertIsInstance(ok, MIQEQCResult)
        self.assertTrue(ok.passed)
        self.assertEqual(ok.flags, ())

        bad = evaluate_miqe_qc(
            replicate_cts=[20.0, 21.5, 20.2],
            ntc_ct=29.0,
            amplification_efficiency_pct=118.0,
            standard_curve_r2=0.96,
            min_sample_ct=25.0,
        )
        self.assertFalse(bad.passed)
        self.assertEqual(len(bad.flags), 4)

    def test_miqe_ntc_delta_ct_guard(self) -> None:
        res = evaluate_miqe_qc(ntc_ct=36.0, min_sample_ct=33.0)
        self.assertFalse(res.passed)
        self.assertTrue(any("NTC_DELTA_CT_LOW" in f for f in res.flags))

    def test_ddct_domain_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            analyze_ddct([70.0, 22.0], {"G": [18.0, 18.0]}, [20.0, 20.0], {"G": [18.0, 18.0]})
        with self.assertRaises(ValueError):
            analyze_ddct([22.0, 22.0], {"G": [18.0]}, [20.0, 20.0], {"G": [18.0, 18.0]})
        with self.assertRaises(ValueError):
            analyze_ddct([22.0, 22.0], {"G": [18.0, 18.0]}, [20.0, 20.0], {"ACTB": [18.0, 18.0]})
        with self.assertRaises(ValueError):
            analyze_ddct([float("nan"), 22.0], {"G": [18.0, 18.0]}, [20.0, 20.0], {"G": [18.0, 18.0]})

    def test_pfaffl_and_melt_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            analyze_pfaffl([22.0], [20.0], [18.0], [18.0], e_target=0.9)
        with self.assertRaises(ValueError):
            analyze_melt_curve([80.0, 75.0, 70.0, 65.0, 60.0], [1, 2, 3, 4, 5])
        with self.assertRaises(ValueError):
            analyze_melt_curve([65.0, 70.0, 75.0, 80.0], [1, 2, 3, 4])

    def test_frozen_immutability_and_html_xss(self) -> None:
        res = analyze_ddct(
            [24.0, 24.1], {"G": [18.0, 18.1]}, [21.0, 21.1], {"G": [18.0, 18.1]}, target_gene="<script>x</script>"
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            res.fold_change = 1.0  # type: ignore[misc]
        self.assertIsInstance(res.reference_genes, tuple)
        self.assertNotIn("<script>", res._repr_html_())
        self.assertIn("&lt;script&gt;", res._repr_html_())

    def test_miqe_qc_immutability(self) -> None:
        qc = evaluate_miqe_qc(replicate_cts=[20.0, 20.5])
        self.assertIsInstance(qc.flags, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            qc.passed = True  # type: ignore[misc]

    def test_melt_curve_html_repr(self) -> None:
        temps = [70.0 + i for i in range(20)]
        fluo = [1.0 / (1.0 + math.exp((t - 80.0) / 0.8)) for t in temps]
        mc = analyze_melt_curve(temps, fluo)
        self.assertIn("Melt Curve Analysis", mc._repr_html_())


if __name__ == "__main__":
    unittest.main()
