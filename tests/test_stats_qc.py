from __future__ import annotations

import dataclasses
import math
import unittest

import biolabcalc
from biolabcalc.stats_qc import (
    AssayQCResult,
    OneWayAnovaResult,
    benjamini_hochberg,
    calculate_assay_qc,
    grubbs_outlier_test,
    mann_whitney_u,
    one_way_anova,
    welch_t_test,
)


class TestStatsQCModule(unittest.TestCase):
    """Sprint 4 tests for Welch t-test, Mann-Whitney U, ANOVA+BH, Grubbs, and Assay QC."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.welch_t_test, welch_t_test)
        self.assertIs(biolabcalc.one_way_anova, one_way_anova)
        self.assertIs(biolabcalc.calculate_assay_qc, calculate_assay_qc)

    def test_welch_t_test_clear_difference(self) -> None:
        a = [10.2, 9.8, 10.5, 10.1, 9.9]
        b = [5.1, 4.9, 5.2, 4.8, 5.0]
        res = welch_t_test(a, b)
        self.assertGreater(res.t_statistic, 15.0)
        self.assertLess(res.p_value, 1e-6)
        self.assertTrue(res.significant)
        self.assertGreater(res.cohens_d, 5.0)
        self.assertLess(res.ci95_diff[0], res.mean_a - res.mean_b)
        self.assertGreater(res.ci95_diff[1], res.mean_a - res.mean_b)

    def test_welch_t_test_equal_means_non_significant(self) -> None:
        a = [1.0, 2.0, 3.0, 4.0]
        b = [1.0, 2.0, 3.0, 4.0]
        res = welch_t_test(a, b)
        self.assertAlmostEqual(res.t_statistic, 0.0, places=9)
        self.assertAlmostEqual(res.p_value, 1.0, places=9)
        self.assertFalse(res.significant)

    def test_welch_t_test_identical_zero_variance_different_means_raises(self) -> None:
        with self.assertRaises(ValueError):
            welch_t_test([5.0, 5.0], [1.0, 1.0])

    def test_welch_t_test_identical_zero_variance_same_means_safe(self) -> None:
        res = welch_t_test([5.0, 5.0], [5.0, 5.0])
        self.assertEqual(res.p_value, 1.0)
        self.assertFalse(res.significant)

    def test_mann_whitney_u_exact_separation(self) -> None:
        a = [1.0, 2.0, 3.0, 4.0, 5.0]
        b = [10.0, 11.0, 12.0, 13.0, 14.0]
        res = mann_whitney_u(a, b)
        self.assertEqual(res.u_statistic, 0.0)
        self.assertLess(res.p_value, 0.02)
        self.assertTrue(res.significant)
        self.assertAlmostEqual(res.rank_biserial_r, -1.0, places=6)

    def test_mann_whitney_u_with_ties(self) -> None:
        a = [2.0, 2.0, 3.0, 5.0]
        b = [2.0, 3.0, 4.0, 6.0]
        res = mann_whitney_u(a, b)
        self.assertGreater(res.p_value, 0.05)
        self.assertFalse(res.significant)

    def test_benjamini_hochberg_step_up_monotonicity(self) -> None:
        raw = [0.001, 0.04, 0.03, 0.5]
        adj = benjamini_hochberg(raw)
        self.assertEqual(len(adj), 4)
        self.assertAlmostEqual(adj[0], 0.004, places=6)
        self.assertAlmostEqual(adj[2], 0.0533333333, places=6)
        self.assertAlmostEqual(adj[1], 0.0533333333, places=6)
        self.assertAlmostEqual(adj[3], 0.5, places=6)

    def test_benjamini_hochberg_validation(self) -> None:
        with self.assertRaises(ValueError):
            benjamini_hochberg([1.2, 0.1])
        with self.assertRaises(ValueError):
            benjamini_hochberg([-0.01])

    def test_one_way_anova_significant_and_eta_squared(self) -> None:
        groups = {
            "ctrl": [1.0, 1.1, 0.9, 1.05],
            "low": [2.5, 2.6, 2.4, 2.55],
            "high": [8.0, 8.2, 7.9, 8.1],
        }
        res = one_way_anova(groups)
        self.assertIsInstance(res, OneWayAnovaResult)
        self.assertTrue(res.significant)
        self.assertLess(res.p_value, 1e-6)
        self.assertGreater(res.eta_squared, 0.95)
        self.assertEqual(len(res.pairwise_comparisons), 3)
        self.assertTrue(all(c.significant for c in res.pairwise_comparisons))

    def test_one_way_anova_invalid_groups(self) -> None:
        with self.assertRaises(ValueError):
            one_way_anova({"only_one": [1.0, 2.0, 3.0]})

    def test_grubbs_outlier_detects_single_outlier(self) -> None:
        vals = [10.1, 10.0, 9.9, 10.2, 9.8, 10.1, 25.0]
        res = grubbs_outlier_test(vals, alpha=0.05)
        self.assertTrue(res.outlier_detected)
        self.assertEqual(res.outlier_index, 6)
        self.assertAlmostEqual(res.outlier_value, 25.0)
        self.assertGreater(res.g_statistic, res.g_critical)

    def test_grubbs_clean_normal_sample_no_outlier(self) -> None:
        vals = [10.0, 10.1, 9.9, 10.2, 9.8, 10.05, 9.95]
        res = grubbs_outlier_test(vals, alpha=0.05)
        self.assertFalse(res.outlier_detected)
        self.assertIsNone(res.outlier_index)

    def test_assay_qc_excellent_marginal_fail_tiers(self) -> None:
        exc = calculate_assay_qc([100.0, 101.0, 99.0, 100.5], [10.0, 10.2, 9.8, 10.1])
        self.assertIsInstance(exc, AssayQCResult)
        self.assertGreater(exc.z_prime, 0.9)
        self.assertEqual(exc.quality_tier, "EXCELLENT")
        self.assertGreater(exc.signal_to_background, 9.0)

        marg = calculate_assay_qc([100.0, 110.0, 90.0], [35.0, 45.0, 40.0])
        self.assertTrue(0.0 <= marg.z_prime < 0.5)
        self.assertEqual(marg.quality_tier, "MARGINAL")

        fail = calculate_assay_qc([55.0, 80.0, 40.0], [45.0, 70.0, 35.0])
        self.assertLess(fail.z_prime, 0.0)
        self.assertEqual(fail.quality_tier, "FAIL")

    def test_assay_qc_zero_window_and_nan_guards(self) -> None:
        with self.assertRaises(ValueError):
            calculate_assay_qc([10.0, 11.0], [10.5, 10.5])
        with self.assertRaises(ValueError):
            calculate_assay_qc([10.0, float("nan")], [1.0, 2.0])

    def test_frozen_immutability_and_repr_html_escaping(self) -> None:
        res = one_way_anova({"<script>": [1.0, 1.1, 1.2], "b": [2.0, 2.1, 2.2]})
        with self.assertRaises(dataclasses.FrozenInstanceError):
            res.p_value = 0.99  # type: ignore[misc]
        self.assertNotIn("<script>", res._repr_html_())


if __name__ == "__main__":
    unittest.main()
