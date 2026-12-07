from __future__ import annotations

import dataclasses
import unittest

import biolabcalc
from biolabcalc.isothermal import (
    LAMPReactionResult,
    RCAReactionResult,
    RPAPrimerValidationResult,
    plan_lamp_reaction,
    plan_rca_reaction,
    validate_rpa_primers,
)


class TestIsothermalModule(unittest.TestCase):
    """Sprint 7 tests for LAMP, Phi29 RCA, and RPA primer validation."""

    def test_top_level_exports(self) -> None:
        self.assertIs(biolabcalc.plan_lamp_reaction, plan_lamp_reaction)
        self.assertIs(biolabcalc.plan_rca_reaction, plan_rca_reaction)
        self.assertIs(biolabcalc.validate_rpa_primers, validate_rpa_primers)

    def test_lamp_10x_primer_mix_with_and_without_loops(self) -> None:
        with_loops = plan_lamp_reaction(reactions=10, extra_fraction=0.0, primer_mix_stock_ul=100.0, primer_stock_um=100.0)
        self.assertIsInstance(with_loops, LAMPReactionResult)
        self.assertEqual(with_loops.temperature_c, 65.0)
        self.assertAlmostEqual(with_loops.primer_mix_10x.fip_volume_ul, 16.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.bip_volume_ul, 16.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.f3_volume_ul, 2.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.b3_volume_ul, 2.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.lf_volume_ul, 4.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.lb_volume_ul, 4.0, places=4)
        self.assertAlmostEqual(with_loops.primer_mix_10x.water_volume_ul, 56.0, places=4)

        no_loops = plan_lamp_reaction(include_loop_primers=False, primer_mix_stock_ul=100.0, primer_stock_um=100.0)
        self.assertEqual(no_loops.primer_mix_10x.lf_volume_ul, 0.0)
        self.assertAlmostEqual(no_loops.primer_mix_10x.water_volume_ul, 64.0, places=4)

    def test_lamp_colorimetric_tris_above_1mm_warning(self) -> None:
        warn_res = plan_lamp_reaction(colorimetric=True, tris_buffer_mm=2.5)
        self.assertIsNotNone(warn_res.colorimetric_warning)
        self.assertIn("Tris", warn_res.colorimetric_warning)
        self.assertEqual(len(warn_res.warnings), 1)

        clean_res = plan_lamp_reaction(colorimetric=True, tris_buffer_mm=0.5)
        self.assertIsNone(clean_res.colorimetric_warning)
        self.assertEqual(clean_res.warnings, ())

    def test_lamp_validation_guards(self) -> None:
        with self.assertRaises(ValueError):
            plan_lamp_reaction(reactions=0)
        with self.assertRaises(ValueError):
            plan_lamp_reaction(reaction_volume_ul=10.0, template_ul_per_rxn=8.0)

    def test_rca_reaction_plan_30c(self) -> None:
        res = plan_rca_reaction(reactions=4, reaction_volume_ul=20.0, extra_fraction=0.0)
        self.assertIsInstance(res, RCAReactionResult)
        self.assertEqual(res.temperature_c, 30.0)
        self.assertAlmostEqual(res.buffer_10x_ul, 8.0, places=4)
        self.assertAlmostEqual(res.dntp_ul, 8.0, places=4)
        self.assertAlmostEqual(res.hexamer_ul, 8.0, places=4)
        self.assertAlmostEqual(res.phi29_polymerase_ul, 4.0, places=4)
        self.assertAlmostEqual(res.water_ul, 52.0, places=4)

    def test_rca_excess_volume_raises(self) -> None:
        with self.assertRaises(ValueError):
            plan_rca_reaction(reaction_volume_ul=10.0, phi29_units_per_rxn=200.0, phi29_stock_u_ul=10.0)

    def test_rpa_primers_valid_pair(self) -> None:
        fwd = "ATGCTAGCTAGTCGATCGATCGATCGATCA"  # 30 nt, balanced GC
        rev = "CGATCGATCGATCGTAGCTAGCTAGCTGAC"  # 30 nt, balanced GC
        res = validate_rpa_primers(fwd, rev, amplicon_length_bp=180)
        self.assertIsInstance(res, RPAPrimerValidationResult)
        self.assertTrue(res.valid)
        self.assertEqual(res.warnings, ())

    def test_rpa_primers_length_and_amplicon_warnings(self) -> None:
        short_fwd = "ATGCTAGCTAGTCGATCGAT"  # 20 nt < 30
        rev = "CGATCGATCGATCGTAGCTAGCTAGCTGAC"
        res = validate_rpa_primers(short_fwd, rev, amplicon_length_bp=800)
        self.assertFalse(res.valid)
        self.assertGreaterEqual(len(res.warnings), 2)

    def test_rpa_primers_homopolymer_and_gc_warnings(self) -> None:
        bad_fwd = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"  # 32 A's -> GC 0% + homopolymer
        rev = "CGATCGATCGATCGTAGCTAGCTAGCTGGG"
        res = validate_rpa_primers(bad_fwd, rev)
        self.assertFalse(res.valid)
        self.assertTrue(any("homopolymer" in w for w in res.warnings))
        self.assertTrue(any("3' GC clamp" in w for w in res.warnings))

    def test_rpa_primers_3prime_dimer_detection(self) -> None:
        fwd = "ATGCATGCATGCATGCATGCATGCATGGGG"
        rev = "ATGCATGCATGCATGCATGCATGCATCCCC"  # 3' revcomp(CCCC) == GGGG matches fwd 3'
        res = validate_rpa_primers(fwd, rev)
        self.assertTrue(any("heterodimer" in w for w in res.warnings))

    def test_rpa_invalid_characters_raise(self) -> None:
        with self.assertRaises(ValueError):
            validate_rpa_primers("ATGCTAGCTAGTCGATCGATCGATCGATCX", "CGATCGATCGATCGTAGCTAGCTAGCTGAC")

    def test_frozen_immutability_and_html_repr(self) -> None:
        lamp = plan_lamp_reaction(colorimetric=True, tris_buffer_mm=5.0)
        self.assertIsInstance(lamp.warnings, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            lamp.reactions = 99  # type: ignore[misc]
        self.assertIn("LAMP Setup", lamp._repr_html_())

        rca = plan_rca_reaction()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rca.temperature_c = 65.0  # type: ignore[misc]
        self.assertIn("Phi29 RCA", rca._repr_html_())

        rpa = validate_rpa_primers("ATGCTAGCTAGTCGATCGATCGATCGATCA", "CGATCGATCGATCGTAGCTAGCTAGCTGAC")
        self.assertIn("RPA Primer QC", rpa._repr_html_())


if __name__ == "__main__":
    unittest.main()
