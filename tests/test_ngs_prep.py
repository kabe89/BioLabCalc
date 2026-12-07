from __future__ import annotations

import dataclasses
import unittest

import biolabcalc
from biolabcalc.ngs_prep import (
    AdapterLigationResult,
    LibraryMolarityResult,
    MultiplexPoolResult,
    SPRICleanupResult,
    calculate_library_molarity,
    plan_adapter_ligation,
    plan_multiplex_pool,
    plan_spri_cleanup,
)


class TestNGSPrepModule(unittest.TestCase):
    """Sprint 6 tests for NGS library molarity, adapter ligation, SPRI, and multiplex pooling."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.calculate_library_molarity, calculate_library_molarity)
        self.assertIs(biolabcalc.plan_adapter_ligation, plan_adapter_ligation)
        self.assertIs(biolabcalc.plan_spri_cleanup, plan_spri_cleanup)
        self.assertIs(biolabcalc.plan_multiplex_pool, plan_multiplex_pool)

    def test_library_molarity_exact_660_formula(self) -> None:
        # 6.6 ng/uL at 500 bp -> 6.6e6 / (660 * 500) = 20.0 nM exactly
        res = calculate_library_molarity(6.6, 500.0, target_loading_nm=4.0, target_pool_volume_ul=20.0)
        self.assertIsInstance(res, LibraryMolarityResult)
        self.assertAlmostEqual(res.molarity_nm, 20.0, places=6)
        self.assertAlmostEqual(res.library_volume_ul, 4.0, places=6)
        self.assertAlmostEqual(res.diluent_volume_ul, 16.0, places=6)
        self.assertTrue(res.feasible)

    def test_library_molarity_under_target_infeasible_warning(self) -> None:
        res = calculate_library_molarity(0.5, 500.0, target_loading_nm=4.0, target_pool_volume_ul=20.0)
        self.assertFalse(res.feasible)
        self.assertTrue(len(res.warnings) >= 1)

    def test_library_molarity_low_pipette_volume_warning(self) -> None:
        res = calculate_library_molarity(66.0, 500.0, target_loading_nm=4.0, target_pool_volume_ul=20.0)
        # 200 nM -> 0.4 uL < 0.5 uL
        self.assertTrue(res.feasible)
        self.assertTrue(any("pre-dilute" in w for w in res.warnings))

    def test_plan_adapter_ligation_stoichiometry(self) -> None:
        res = plan_adapter_ligation(dna_mass_ng=330.0, avg_insert_bp=500.0, adapter_stock_um=15.0, molar_ratio_adapter_to_insert=10.0)
        self.assertIsInstance(res, AdapterLigationResult)
        self.assertAlmostEqual(res.insert_pmol, 1.0, places=6)
        self.assertAlmostEqual(res.adapter_pmol_required, 10.0, places=6)
        self.assertAlmostEqual(res.adapter_volume_ul, 10.0 / 15.0, places=6)

    def test_spri_single_sided_ratios(self) -> None:
        res = plan_spri_cleanup(50.0, mode="single", ratio_low=0.8)
        self.assertIsInstance(res, SPRICleanupResult)
        self.assertAlmostEqual(res.first_bead_ul, 40.0, places=6)
        self.assertIsNone(res.second_bead_ul)

    def test_spri_double_sided_size_selection(self) -> None:
        res = plan_spri_cleanup(50.0, mode="double", ratio_low=0.55, ratio_high=0.80)
        self.assertAlmostEqual(res.first_bead_ul, 27.5, places=6)
        self.assertAlmostEqual(res.second_bead_ul, 12.5, places=6)

    def test_spri_validation_guards(self) -> None:
        with self.assertRaises(ValueError):
            plan_spri_cleanup(50.0, mode="single", ratio_low=0.2)
        with self.assertRaises(ValueError):
            plan_spri_cleanup(50.0, mode="double", ratio_low=0.8, ratio_high=0.6)
        with self.assertRaises(ValueError):
            plan_spri_cleanup(50.0, mode="triple")

    def test_multiplex_pool_equimolar_and_weighted(self) -> None:
        eq = plan_multiplex_pool(
            [
                {"name": "A", "molarity_nm": 20.0, "i7_index": "ATCACGAT"},
                {"name": "B", "molarity_nm": 40.0, "i7_index": "CGATGTCT"},
            ],
            target_pool_nm=4.0,
            total_pool_volume_ul=30.0,
        )
        self.assertIsInstance(eq, MultiplexPoolResult)
        self.assertEqual(len(eq.collisions), 0)
        self.assertEqual(eq.dark_cycle_positions, ())
        self.assertAlmostEqual(eq.entries[0].library_volume_ul, 3.0, places=5)
        self.assertAlmostEqual(eq.entries[1].library_volume_ul, 1.5, places=5)
        self.assertAlmostEqual(eq.diluent_volume_ul, 25.5, places=5)

        weighted = plan_multiplex_pool(
            [
                {"name": "A", "molarity_nm": 20.0, "i7_index": "ATCACGAT", "weight": 3.0},
                {"name": "B", "molarity_nm": 20.0, "i7_index": "CGATGTCT", "weight": 1.0},
            ],
            target_pool_nm=4.0,
            total_pool_volume_ul=40.0,
        )
        self.assertAlmostEqual(weighted.entries[0].library_volume_ul / weighted.entries[1].library_volume_ul, 3.0, places=5)

    def test_multiplex_hamming_collision_detection(self) -> None:
        res = plan_multiplex_pool(
            [
                {"name": "S1", "molarity_nm": 20.0, "i7_index": "ATTACTCG"},
                {"name": "S2", "molarity_nm": 20.0, "i7_index": "ATTACTCA"},  # Hamming=1 < 3
            ]
        )
        self.assertEqual(len(res.collisions), 1)
        self.assertEqual(res.collisions[0].hamming_distance, 1)

    def test_multiplex_illumina_two_channel_dark_cycle_warning(self) -> None:
        res = plan_multiplex_pool(
            [
                {"name": "S1", "molarity_nm": 20.0, "i7_index": "GTCACG"},
                {"name": "S2", "molarity_nm": 20.0, "i7_index": "GTGATG"},
            ],
            chemistry="two_channel",
        )
        # Position 1 and 6 are all 'G'
        self.assertEqual(res.dark_cycle_positions, (1, 6))
        self.assertTrue(any("dark cycle" in w for w in res.warnings))

    def test_multiplex_invalid_barcode_and_duplicate_names(self) -> None:
        with self.assertRaises(ValueError):
            plan_multiplex_pool([{"name": "S1", "molarity_nm": 20.0, "i7_index": "ATZG"}])
        with self.assertRaises(ValueError):
            plan_multiplex_pool(
                [
                    {"name": "Dup", "molarity_nm": 10.0, "i7_index": "ACGT"},
                    {"name": "Dup", "molarity_nm": 10.0, "i7_index": "TGCA"},
                ]
            )

    def test_frozen_immutability_and_html_xss(self) -> None:
        res = plan_multiplex_pool([{"name": "<script>X</script>", "molarity_nm": 20.0, "i7_index": "ACGT"}])
        self.assertIsInstance(res.entries, tuple)
        self.assertIsInstance(res.warnings, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            res.diluent_volume_ul = 0.0  # type: ignore[misc]
        self.assertIn("NGS Multiplex Pool", res._repr_html_())

        mol = calculate_library_molarity(6.6, 500.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            mol.molarity_nm = 1.0  # type: ignore[misc]
        self.assertIn("NGS Library Molarity", mol._repr_html_())

    def test_multiplex_dual_index_resolves_i7_similarity(self) -> None:
        res = plan_multiplex_pool(
            [
                {"name": "D1", "molarity_nm": 20.0, "i7_index": "ATTACTCG", "i5_index": "TATAGCCT"},
                {"name": "D2", "molarity_nm": 20.0, "i7_index": "ATTACTCA", "i5_index": "CGCGCGTA"},
            ]
        )
        self.assertEqual(len(res.collisions), 0)


if __name__ == "__main__":
    unittest.main()
