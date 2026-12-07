from __future__ import annotations

import dataclasses
import unittest

import biolabcalc
from biolabcalc.proteomics import (
    InSolutionDigestResult,
    PROTEASE_RULES,
    ProteomicsDigestResult,
    digest_protein_sequence,
    plan_in_solution_digest,
)


class TestProteomicsModule(unittest.TestCase):
    """Sprint 7 tests for 7-protease cleavage, proline block, PTM m/z, GRAVY, StageTip."""

    def test_top_level_exports_and_seven_proteases(self) -> None:
        self.assertIs(biolabcalc.digest_protein_sequence, digest_protein_sequence)
        self.assertIs(biolabcalc.plan_in_solution_digest, plan_in_solution_digest)
        self.assertEqual(len(PROTEASE_RULES), 7)

    def test_trypsin_cleavage_and_proline_block(self) -> None:
        # K before P is blocked; second K cleaves; R cleaves; R before P blocked
        seq = "MKPAAAKGGGRLLRPDD"
        res = digest_protein_sequence(seq, protease="trypsin", max_missed_cleavages=0)
        self.assertIsInstance(res, ProteomicsDigestResult)
        seqs = [p.sequence for p in res.peptides]
        self.assertEqual(seqs, ["MKPAAAK", "GGGR", "LLRPDD"])
        self.assertEqual(res.proline_blocked_sites, (2, 14))
        self.assertAlmostEqual(res.sequence_coverage_pct, 100.0, places=5)

    def test_all_seven_proteases_execute(self) -> None:
        seq = "MAKDREFLWYP"
        for protease in ("trypsin", "lys_c", "arg_c", "asp_n", "glu_c", "chymotrypsin", "pepsin"):
            res = digest_protein_sequence(seq, protease=protease, max_missed_cleavages=0)
            self.assertGreaterEqual(len(res.peptides), 1, msg=f"No peptides for {protease}")

    def test_asp_n_n_terminal_cleavage(self) -> None:
        res = digest_protein_sequence("AAADGGGDEEE", protease="asp_n", max_missed_cleavages=0)
        self.assertEqual([p.sequence for p in res.peptides], ["AAA", "DGGG", "DEEE"])

    def test_missed_cleavages_0_to_3(self) -> None:
        seq = "AAKGGKLLKDDK"  # 4 tryptic peptides at missed=0
        r0 = digest_protein_sequence(seq, protease="trypsin", max_missed_cleavages=0)
        r1 = digest_protein_sequence(seq, protease="trypsin", max_missed_cleavages=1)
        r2 = digest_protein_sequence(seq, protease="trypsin", max_missed_cleavages=2)
        r3 = digest_protein_sequence(seq, protease="trypsin", max_missed_cleavages=3)
        self.assertEqual(len(r0.peptides), 4)
        self.assertEqual(len(r1.peptides), 4 + 3)
        self.assertEqual(len(r2.peptides), 4 + 3 + 2)
        self.assertEqual(len(r3.peptides), 4 + 3 + 2 + 1)

    def test_carbamidomethyl_c_and_met_oxidation_mass_shifts(self) -> None:
        unmod = digest_protein_sequence("ACMK", carbamidomethyl_c=False, met_oxidation=False, max_missed_cleavages=0)
        cam = digest_protein_sequence("ACMK", carbamidomethyl_c=True, met_oxidation=False, max_missed_cleavages=0)
        cam_ox = digest_protein_sequence("ACMK", carbamidomethyl_c=True, met_oxidation=True, max_missed_cleavages=0)
        m0 = unmod.peptides[0].monoisotopic_mass
        m_cam = cam.peptides[0].monoisotopic_mass
        m_ox = cam_ox.peptides[0].monoisotopic_mass
        self.assertAlmostEqual(m_cam - m0, 57.021464, places=5)
        self.assertAlmostEqual(m_ox - m_cam, 15.994915, places=5)

    def test_mz_charge_states_1_to_4_formula(self) -> None:
        res = digest_protein_sequence("AAK", max_missed_cleavages=0)
        pep = res.peptides[0]
        mzs = dict(pep.mz_by_charge)
        self.assertEqual(set(mzs.keys()), {1, 2, 3, 4})
        proton = 1.00727647
        for z in (1, 2, 3, 4):
            self.assertAlmostEqual(mzs[z], (pep.monoisotopic_mass + z * proton) / z, places=6)

    def test_gravy_hydrophobicity_hydrophobic_vs_hydrophilic(self) -> None:
        hydrophobic = digest_protein_sequence("IIIVVV", max_missed_cleavages=0).peptides[0].gravy
        hydrophilic = digest_protein_sequence("RRRKKK", max_missed_cleavages=0).peptides[0].gravy
        self.assertGreater(hydrophobic, 4.0)
        self.assertLess(hydrophilic, -4.0)

    def test_pepsin_ignores_proline_block(self) -> None:
        res = digest_protein_sequence("AFPK", protease="pepsin", max_missed_cleavages=0)
        self.assertEqual([p.sequence for p in res.peptides], ["AF", "PK"])
        self.assertEqual(res.proline_blocked_sites, ())

    def test_plan_in_solution_digest_stoichiometry_and_stagetip(self) -> None:
        res = plan_in_solution_digest(protein_mass_ug=60.0, sample_volume_ul=50.0, enzyme_to_substrate_ratio=50.0, trypsin_stock_ug_ul=0.5)
        self.assertIsInstance(res, InSolutionDigestResult)
        self.assertAlmostEqual(res.trypsin_mass_ug, 1.2, places=6)
        self.assertAlmostEqual(res.trypsin_volume_ul, 2.4, places=6)
        self.assertAlmostEqual(res.dtt_volume_ul, 1.0, places=6)
        self.assertEqual(res.stagetip_c18_disks, 4)

    def test_domain_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            digest_protein_sequence("")
        with self.assertRaises(ValueError):
            digest_protein_sequence("ACX")  # Unknown amino acid X
        with self.assertRaises(ValueError):
            digest_protein_sequence("AAK", protease="unknown_protease")
        with self.assertRaises(ValueError):
            digest_protein_sequence("AAK", max_missed_cleavages=4)
        with self.assertRaises(ValueError):
            plan_in_solution_digest(protein_mass_ug=0.0)
        with self.assertRaises(ValueError):
            plan_in_solution_digest(dtt_final_mm=600.0, dtt_stock_mm=500.0)

    def test_min_peptide_length_filter(self) -> None:
        res = digest_protein_sequence("AKGGGGGGK", protease="trypsin", max_missed_cleavages=0, min_peptide_length=5)
        self.assertEqual([p.sequence for p in res.peptides], ["GGGGGGK"])

    def test_frozen_immutability_and_html_repr(self) -> None:
        dig = digest_protein_sequence("AAKGGK", max_missed_cleavages=1)
        self.assertIsInstance(dig.peptides, tuple)
        self.assertIsInstance(dig.proline_blocked_sites, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            dig.sequence_coverage_pct = 0.0  # type: ignore[misc]
        self.assertIn("Proteomics Digest", dig._repr_html_())

        prep = plan_in_solution_digest()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            prep.stagetip_c18_disks = 99  # type: ignore[misc]
        self.assertIn("In-Solution Proteomics Prep", prep._repr_html_())

    def test_peptide_1based_coordinates(self) -> None:
        res = digest_protein_sequence("AAAAGGGK", protease="trypsin", max_missed_cleavages=0)
        pep = res.peptides[0]
        self.assertEqual(pep.start_1based, 1)
        self.assertEqual(pep.end_1based, 8)


if __name__ == "__main__":
    unittest.main()
