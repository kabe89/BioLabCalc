from __future__ import annotations

import dataclasses
import unittest

import biolabcalc
from biolabcalc.cell_culture import (
    CELL_LINE_CATALOG,
    CRISPRRNPResult,
    CellConfluencyResult,
    CellSeedingResult,
    HemocytometerResult,
    TransfectionPlanResult,
    VESSEL_FORMATS,
    calculate_hemocytometer_count,
    plan_cell_seeding,
    plan_crispr_rnp,
    plan_transfection,
    project_cell_confluency,
)


class TestCellCultureModule(unittest.TestCase):
    """Sprint 6 tests for hemocytometer, seeding, confluency, transfection, and CRISPR RNP."""

    def test_top_level_exports_and_catalogs(self) -> None:
        self.assertIs(biolabcalc.calculate_hemocytometer_count, calculate_hemocytometer_count)
        self.assertIs(biolabcalc.plan_cell_seeding, plan_cell_seeding)
        self.assertIs(biolabcalc.project_cell_confluency, project_cell_confluency)
        self.assertGreaterEqual(len(VESSEL_FORMATS), 8)
        self.assertEqual(len(CELL_LINE_CATALOG), 6)

    def test_hemocytometer_count_and_viability(self) -> None:
        res = calculate_hemocytometer_count(
            square_counts=[100, 110, 90, 100],
            dilution_factor=2.0,
            total_volume_ml=5.0,
            viable_counts=[95, 105, 85, 95],
        )
        self.assertIsInstance(res, HemocytometerResult)
        self.assertAlmostEqual(res.mean_per_square, 100.0, places=6)
        self.assertAlmostEqual(res.cells_per_ml, 2.0e6, places=2)
        self.assertAlmostEqual(res.total_cells, 1.0e7, places=2)
        self.assertAlmostEqual(res.viability_pct, 95.0, places=6)
        self.assertAlmostEqual(res.viable_cells_per_ml, 1.9e6, places=2)

    def test_hemocytometer_invalid_viable_exceeds_total(self) -> None:
        with self.assertRaises(ValueError):
            calculate_hemocytometer_count([50, 50], viable_counts=[60, 40])

    def test_plan_cell_seeding_across_vessel_formats(self) -> None:
        res = plan_cell_seeding(
            stock_cells_per_ml=1.0e6,
            vessel_format="6-well",
            n_wells=6,
            target_cells_per_well=2.0e5,
            extra_fraction=0.10,
        )
        self.assertIsInstance(res, CellSeedingResult)
        # 6 * 1.1 = 6.6 factor; total_cells = 1.32e6 -> 1.32 mL stock; media = 6.6*2.0 - 1.32 = 11.88 mL
        self.assertAlmostEqual(res.total_cells_required, 1.32e6, places=2)
        self.assertAlmostEqual(res.cell_stock_volume_ml, 1.32, places=4)
        self.assertAlmostEqual(res.media_volume_ml, 11.88, places=4)

    def test_plan_cell_seeding_dilute_stock_warning(self) -> None:
        res = plan_cell_seeding(stock_cells_per_ml=1.0e4, vessel_format="96-well", n_wells=10, target_cells_per_well=5.0e4)
        self.assertTrue(len(res.warnings) > 0)
        self.assertEqual(res.media_volume_ml, 0.0)

    def test_plan_cell_seeding_unknown_vessel_raises(self) -> None:
        with self.assertRaises(ValueError):
            plan_cell_seeding(1.0e6, "beaker-500ml")

    def test_project_cell_confluency_forward_and_target_hours(self) -> None:
        # Check exact 1 doubling from ~20% -> ~33.3% (logistic) vs small starting confluency ~1%
        fwd = project_cell_confluency("HEK293T", initial_confluency_pct=20.0, elapsed_hours=20.0, target_confluency_pct=80.0)
        self.assertIsInstance(fwd, CellConfluencyResult)
        self.assertEqual(fwd.doubling_time_hr, 20.0)
        self.assertAlmostEqual(fwd.projected_confluency_pct, 100.0 / (1.0 + 4.0 * 0.5), places=4)
        self.assertAlmostEqual(fwd.hours_to_target, 80.0, places=3)

    def test_project_cell_confluency_validation_guards(self) -> None:
        with self.assertRaises(ValueError):
            project_cell_confluency("UnknownCells", 10.0, elapsed_hours=12.0)
        with self.assertRaises(ValueError):
            project_cell_confluency("HeLa", 50.0, target_confluency_pct=40.0)
        with self.assertRaises(ValueError):
            project_cell_confluency("HeLa", 100.0, elapsed_hours=10.0)

    def test_plan_transfection_pei_and_lipofectamine(self) -> None:
        pei = plan_transfection("6-well", reagent="PEI", n_wells=2, extra_fraction=0.0)
        self.assertIsInstance(pei, TransfectionPlanResult)
        self.assertAlmostEqual(pei.total_dna_ug, 5.0, places=4)
        self.assertAlmostEqual(pei.reagent_volume_ul, 15.0, places=4)
        self.assertEqual(pei.p3000_volume_ul, 0.0)

        lipo = plan_transfection("6-well", reagent="Lipofectamine", n_wells=2, extra_fraction=0.0)
        self.assertAlmostEqual(lipo.p3000_volume_ul, 10.0, places=4)
        self.assertAlmostEqual(lipo.reagent_volume_ul, 7.5, places=4)

    def test_plan_transfection_invalid_reagent(self) -> None:
        with self.assertRaises(ValueError):
            plan_transfection("6-well", reagent="MagicDust")

    def test_plan_crispr_rnp_stoichiometry(self) -> None:
        res = plan_crispr_rnp(
            cas9_stock_um=20.0,
            sgrna_stock_um=100.0,
            reactions=4,
            cas9_pmol_per_rxn=20.0,
            sgrna_to_cas9_ratio=1.2,
            reaction_volume_ul=10.0,
        )
        self.assertIsInstance(res, CRISPRRNPResult)
        self.assertAlmostEqual(res.cas9_pmol_total, 80.0, places=6)
        self.assertAlmostEqual(res.sgrna_pmol_total, 96.0, places=6)
        self.assertAlmostEqual(res.cas9_volume_ul, 4.0, places=6)
        self.assertAlmostEqual(res.sgrna_volume_ul, 0.96, places=6)
        self.assertAlmostEqual(res.buffer_volume_ul, 40.0 - 4.96, places=6)

    def test_plan_crispr_rnp_volume_exceeded_guard(self) -> None:
        with self.assertRaises(ValueError):
            plan_crispr_rnp(cas9_stock_um=1.0, sgrna_stock_um=1.0, cas9_pmol_per_rxn=20.0, reaction_volume_ul=5.0)

    def test_frozen_immutability_and_html_repr(self) -> None:
        hc = calculate_hemocytometer_count([50, 52])
        self.assertIsInstance(hc.square_counts, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            hc.cells_per_ml = 0.0  # type: ignore[misc]
        self.assertIn("Hemocytometer Cell Count", hc._repr_html_())

        tx = plan_transfection("24-well", n_wells=4)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            tx.total_dna_ug = 999.0  # type: ignore[misc]
        self.assertIn("Transfection", tx._repr_html_())

    def test_yeast_doubling_time_projection(self) -> None:
        res = project_cell_confluency("S. cerevisiae", initial_confluency_pct=5.0, elapsed_hours=1.5)
        self.assertEqual(res.doubling_time_hr, 1.5)
        self.assertGreater(res.projected_confluency_pct, 9.0)

    def test_plan_cell_seeding_by_area_density(self) -> None:
        res = plan_cell_seeding(stock_cells_per_ml=2.0e6, vessel_format="T-25", n_wells=1, target_density_per_cm2=20000.0, extra_fraction=0.0)
        self.assertAlmostEqual(res.cells_per_well, 500000.0, places=2)
        self.assertAlmostEqual(res.cell_stock_volume_ml, 0.25, places=4)


if __name__ == "__main__":
    unittest.main()
