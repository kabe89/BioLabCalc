"""Sprint 1 unit tests for frozen TubeRecord, FreezerBoxSpec, shorthand, and TubeInventory."""

from __future__ import annotations

import dataclasses
import os
import tempfile
import unittest

from biolabcalc.resource_registry import LabResourceRegistry, SequenceEntry
from biolabcalc.tube_inventory import (
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
    enrich_from_registry,
    parse_reagent_shorthand,
)


class TestTubeInventory(unittest.TestCase):
    def test_parse_reagent_shorthand_aps_edta_loading_dye_etoh(self) -> None:
        aps = parse_reagent_shorthand("10% APS")
        self.assertEqual(aps["clean_name"], "APS")
        self.assertAlmostEqual(aps["conc_value"], 10.0)
        self.assertEqual(aps["conc_unit"], "% w/v")
        self.assertIsNotNone(aps["acronym_hit"])

        edta = parse_reagent_shorthand("0.5 M EDTA pH 8.0")
        self.assertEqual(edta["clean_name"], "EDTA")
        self.assertAlmostEqual(edta["conc_value"], 0.5)
        self.assertEqual(edta["conc_unit"], "M")
        self.assertAlmostEqual(edta["ph"], 8.0)

        dye = parse_reagent_shorthand("6X DNA Loading Dye")
        self.assertEqual(dye["clean_name"], "6X DNA Loading Dye")
        self.assertAlmostEqual(dye["conc_value"], 6.0)
        self.assertEqual(dye["conc_unit"], "X")

        etoh = parse_reagent_shorthand("70% v/v EtOH")
        self.assertEqual(etoh["clean_name"], "EtOH")
        self.assertAlmostEqual(etoh["conc_value"], 70.0)
        self.assertEqual(etoh["conc_unit"], "% v/v")

    def test_ten_percent_aps_percent_wv_mass_and_molarity(self) -> None:
        tube = TubeRecord(
            tube_id="t_aps",
            sample_name="APS",
            sample_type="Reagent",
            volume_ul=10_000.0,
            volume_unit="mL",
            concentration_value=10.0,
            concentration_unit="% w/v",
        )
        self.assertAlmostEqual(tube.volume_in_unit, 10.0)
        self.assertEqual(tube.mw_source, "Acronym / Catalog")
        self.assertAlmostEqual(tube.effective_mw_da, 228.20, places=2)
        # 10% w/v in 10 mL = 1000 mg = 1 g
        self.assertAlmostEqual(tube.total_amount_mg, 1000.0, places=2)
        # 100 g/L / 228.20 = 0.438212 M = 438,212.09 uM
        self.assertAlmostEqual(tube.estimated_molarity_um, 438212.09, places=0)

    def test_loading_buffer_x_fold_working_volume_and_addition_ul(self) -> None:
        dye6 = TubeRecord(
            tube_id="t_6x",
            sample_name="6X DNA Loading Dye",
            sample_type="Loading Dye",
            volume_ul=5000.0,
            volume_unit="mL",
            concentration_value=6.0,
            concentration_unit="X",
        )
        self.assertAlmostEqual(dye6.working_volume_1x_ml, 30.0, places=2)
        self.assertAlmostEqual(dye6.loading_buffer_add_per_10ul_sample_ul, 2.0, places=3)

        buf4 = TubeRecord(
            tube_id="t_4x",
            sample_name="4X Laemmli SDS Loading Buffer",
            volume_ul=10000.0,
            concentration_value=4.0,
            concentration_unit="X",
        )
        self.assertAlmostEqual(buf4.loading_buffer_add_per_10ul_sample_ul, 3.333, places=3)

        buf2 = TubeRecord(
            tube_id="t_2x",
            sample_name="2X RNA Loading Dye",
            volume_ul=1000.0,
            concentration_value=2.0,
            concentration_unit="X",
        )
        self.assertAlmostEqual(buf2.loading_buffer_add_per_10ul_sample_ul, 10.0, places=3)

    def test_percent_vv_solute_volume_and_carboy_units(self) -> None:
        t = TubeRecord(
            tube_id="t_etoh",
            sample_name="70% EtOH",
            volume_ul=2_000_000.0,
            volume_unit="L",
            tube_type="2 L bottle",
            concentration_value=70.0,
            concentration_unit="% v/v",
        )
        self.assertAlmostEqual(t.volume_in_unit, 2.0, places=3)
        self.assertAlmostEqual(t.solute_volume_ml, 1400.0, places=2)

    def test_inline_sequence_exact_mw_and_molarity(self) -> None:
        t = TubeRecord(
            tube_id="t_oligo",
            sample_name="Oligo_Fwd",
            sample_type="Primer / Oligo",
            sequence="ATGCGATCGATCGATCGATC",
            volume_ul=100.0,
            concentration_value=500.0,
            concentration_unit="ng/uL",
        )
        self.assertEqual(t.mw_source, "Exact Sequence")
        self.assertEqual(t.length_bp, 20)
        self.assertGreater(t.effective_mw_da, 5500.0)
        self.assertAlmostEqual(t.total_amount_ug, 50.0, places=3)
        self.assertGreater(t.total_amount_pmol, 7000.0)

    def test_manual_mw_overrides_sequence_mw(self) -> None:
        t = TubeRecord(
            tube_id="t_man",
            sample_name="Modified_Oligo",
            sequence="ATGCGATC",
            mw_da=4500.0,
        )
        self.assertEqual(t.mw_source, "Manual")
        self.assertAlmostEqual(t.effective_mw_da, 4500.0)

    def test_enzyme_units_calculation(self) -> None:
        t = TubeRecord(
            tube_id="t_enz",
            sample_name="BsaI-HFv2",
            sample_type="Enzyme",
            volume_ul=50.0,
            concentration_value=20.0,
            concentration_unit="U/uL",
        )
        self.assertAlmostEqual(t.total_activity_units, 1000.0)

    def test_nullable_minimal_tube_record_no_errors(self) -> None:
        t = TubeRecord(tube_id="min1", sample_name="Unknown Prep", slot="A1")
        self.assertEqual(t.mw_source, "Unknown")
        self.assertIsNone(t.effective_mw_da)
        self.assertIsNone(t.total_amount_ng)
        self.assertEqual(t.effective_status, "Active")

    def test_frozen_immutability_and_validation(self) -> None:
        t = TubeRecord(
            tube_id="t1",
            sample_name="pUC19",
            alt_names=("Vector1",),
            custom_fields={"target": "LacZ"},  # type: ignore[arg-type]
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            t.sample_name = "Other"  # type: ignore[misc]
        with self.assertRaises(ValueError):
            TubeRecord(tube_id="t_neg", sample_name="Bad", volume_ul=-1.0)
        with self.assertRaises(ValueError):
            TubeRecord(tube_id="t_unit", sample_name="Bad", volume_unit="gal")

    def test_expiration_and_freeze_thaw_status(self) -> None:
        expired = TubeRecord(tube_id="e1", sample_name="OldBuf", expiration_date="2020-01-01", volume_ul=500.0)
        self.assertTrue(expired.is_expired)
        self.assertEqual(expired.effective_status, "Expired")

        ft = TubeRecord(tube_id="ft1", sample_name="Enzyme", freeze_thaw_cycles=5, max_freeze_thaw=5)
        self.assertTrue(ft.is_freeze_thaw_exceeded)

    def test_freezer_box_spec_9x9_10x10_and_general_reagents(self) -> None:
        b81 = FreezerBoxSpec.from_slot_count("Plasmid Box", "Freezer 2", slots=81, color_tag="pink")
        slots81 = b81.iter_slots()
        self.assertEqual(len(slots81), 81)
        self.assertEqual(slots81[0], "A1")
        self.assertEqual(slots81[-1], "I9")

        b100 = FreezerBoxSpec.from_slot_count("Oligo Box", "Freezer 1", slots=100, color_tag="blue")
        self.assertEqual(len(b100.iter_slots()), 100)
        self.assertEqual(b100.iter_slots()[-1], "J10")

        gen = FreezerBoxSpec.from_slot_count("Chem Shelf", "Bench", box_type="general_reagents")
        self.assertEqual(gen.box_type, "general_reagents")

    def test_enrich_from_registry_shorthand_and_sqlite_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            reg = LabResourceRegistry(os.path.join(tmpdir, "reg.sqlite3"))
            reg.seed_common_reagents()
            reg.upsert_sequence(
                SequenceEntry(
                    name="Aptamer_R5",
                    alt_names=("A5_Clone",),
                    biomolecule_type="Aptamer (RNA)",
                    cycle_number="R5",
                    sequence="GGGAGGCUUCGAU",
                )
            )

            t_aps = enrich_from_registry(TubeRecord(tube_id="1", sample_name="10% APS", volume_ul=5000.0), reg)
            self.assertAlmostEqual(t_aps.concentration_value, 10.0)
            self.assertEqual(t_aps.concentration_unit, "% w/v")
            self.assertAlmostEqual(t_aps.effective_mw_da, 228.20, places=2)

            t_apt = enrich_from_registry(TubeRecord(tube_id="2", sample_name="A5_Clone"), reg)
            self.assertEqual(t_apt.sequence, "GGGAGGCUUCGAU")
            self.assertIn("Aptamer_R5", t_apt.alt_names)

    def test_place_aliquots_consume_and_move(self) -> None:
        box1 = FreezerBoxSpec.from_slot_count("Plasmids", "Freezer 2", slots=81, color_tag="pink", box_id="b1")
        box2 = FreezerBoxSpec.from_slot_count("Archive", "Freezer 2", slots=81, color_tag="blue", box_id="b2")
        inv = TubeInventory().add_box(box1).add_box(box2)
        base = TubeRecord(tube_id="pUC19", sample_name="pUC19", sample_type="Plasmid", volume_ul=50.0)
        inv = inv.place_aliquots(base, "b1", ["A1", "A2", "A3"], volume_each_ul=20.0)
        self.assertEqual(len(inv.tubes), 3)
        self.assertEqual(inv.get_tube("pUC19_aliquot_1").box_color, "pink")

        inv = inv.consume_volume("pUC19_aliquot_1", 19.0)
        t1 = inv.get_tube("pUC19_aliquot_1")
        self.assertAlmostEqual(t1.volume_ul, 1.0)
        self.assertEqual(t1.freeze_thaw_cycles, 1)
        self.assertEqual(t1.effective_status, "Low Vol")

        inv = inv.move_tube("pUC19_aliquot_2", "b2", "C4")
        t2 = inv.get_tube("pUC19_aliquot_2")
        self.assertEqual(t2.box_id, "b2")
        self.assertEqual(t2.slot, "C4")

    def test_merge_tubes_conflict_policies(self) -> None:
        box = FreezerBoxSpec.from_slot_count("Box1", "F1", box_id="b1")
        t_orig = TubeRecord(tube_id="t1", sample_name="SampleA", box_id="b1", slot="A1", volume_ul=100.0)
        inv = TubeInventory(boxes=(box,), tubes=(t_orig,))

        t_upd = TubeRecord(tube_id="new_id", sample_name="SampleA_Updated", box_id="b1", slot="A1", volume_ul=80.0)
        inv_skip, st_skip = inv.merge_tubes([t_upd], conflict_policy="skip")
        self.assertEqual(st_skip["skipped"], 1)
        self.assertEqual(inv_skip.get_tube("t1").sample_name, "SampleA")

        inv_ups, st_ups = inv.merge_tubes([t_upd], conflict_policy="upsert")
        self.assertEqual(st_ups["updated"], 1)
        self.assertEqual(inv_ups.get_tube("t1").sample_name, "SampleA_Updated")

        with self.assertRaises(ValueError):
            inv.merge_tubes([t_upd], conflict_policy="error")

    def test_filter_tubes_alias_cycle_custom_fields_and_sequence(self) -> None:
        t1 = TubeRecord(
            tube_id="t1",
            sample_name="Aptamer_Lead",
            alt_names=("FN58", "GluK2_Binder"),
            cycle_number="R5",
            sequence="GGGAGGCUUCGAU",
            composition_summary="20 mM HEPES pH 7.4",
            custom_fields={"target": "GluK2", "assay_score": "0.94"},  # type: ignore[arg-type]
        )
        t2 = TubeRecord(tube_id="t2", sample_name="10X TBE", cycle_number="Batch2")
        inv = TubeInventory(tubes=(t1, t2))

        self.assertEqual(len(inv.filter_tubes(query="FN58")), 1)
        self.assertEqual(len(inv.filter_tubes(query="GluK2")), 1)
        self.assertEqual(len(inv.filter_tubes(cycle_number="R5")), 1)
        self.assertEqual(len(inv.filter_tubes(sequence_query="GCUUCG")), 1)
        self.assertEqual(len(inv.filter_tubes(query="HEPES")), 1)

    def test_atomic_json_and_formula_safe_csv_roundtrip(self) -> None:
        box = FreezerBoxSpec.from_slot_count("Plasmid Box", "Freezer 2", color_tag="pink", box_id="b1")
        t = TubeRecord(
            tube_id="t1",
            sample_name="=CMD_INJECT",
            alt_names=("+Kan50", "-80C_stock"),
            cycle_number="R7",
            sequence="ATGCGATC",
            box_id="b1",
            slot="B3",
            volume_ul=100.0,
            custom_fields={"project": "NR1_Screen"},  # type: ignore[arg-type]
        )
        inv = TubeInventory(boxes=(box,), tubes=(t,))

        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = os.path.join(tmpdir, "inv.json")
            csv_path = os.path.join(tmpdir, "inv.csv")
            inv.to_json(json_path)
            inv.to_csv(csv_path)

            loaded_json = TubeInventory.from_json(json_path)
            self.assertEqual(len(loaded_json.tubes), 1)
            self.assertEqual(loaded_json.tubes[0].cycle_number, "R7")

            with open(csv_path, encoding="utf-8") as cf:
                csv_raw = cf.read()
            self.assertIn("'=CMD_INJECT", csv_raw)
            loaded_csv = TubeInventory.from_csv(csv_path)
            self.assertEqual(loaded_csv.tubes[0].sample_name, "=CMD_INJECT")
            self.assertEqual(loaded_csv.tubes[0].custom_fields_dict()["project"], "NR1_Screen")

    def test_summary_stats(self) -> None:
        inv = TubeInventory(
            boxes=(FreezerBoxSpec.from_slot_count("B1", "F1"),),
            tubes=(
                TubeRecord(tube_id="1", sample_name="P1", sample_type="Plasmid", volume_ul=100.0),
                TubeRecord(tube_id="2", sample_name="B1", sample_type="Buffer", volume_ul=0.0),
            ),
        )
        stats = inv.summary_stats()
        self.assertEqual(stats["total_boxes"], 1)
        self.assertEqual(stats["total_tubes"], 2)
        self.assertAlmostEqual(stats["total_volume_ul"], 100.0)
        self.assertEqual(stats["by_status"]["Depleted"], 1)

    def test_molar_concentration_units_and_total_mass(self) -> None:
        t = TubeRecord(
            tube_id="m1",
            sample_name="EDTA",
            volume_ul=50_000.0,
            volume_unit="mL",
            concentration_value=0.5,
            concentration_unit="M",
        )
        self.assertAlmostEqual(t.estimated_molarity_um, 500_000.0)
        # 0.5 M * 0.05 L * 292.24 g/mol = 7.306 g = 7306 mg
        self.assertAlmostEqual(t.total_amount_mg, 7306.0, places=1)

    def test_milligram_per_ml_protein_molarity_and_pmol(self) -> None:
        t = TubeRecord(
            tube_id="p1",
            sample_name="BSA",
            sample_type="Protein",
            volume_ul=1000.0,
            concentration_value=10.0,
            concentration_unit="mg/mL",
        )
        self.assertAlmostEqual(t.effective_mw_da, 66430.0)
        self.assertAlmostEqual(t.total_amount_mg, 10.0)
        self.assertAlmostEqual(t.estimated_molarity_um, 150.5344, places=2)

    def test_direct_mass_units_ng_ug_mg_g(self) -> None:
        self.assertAlmostEqual(TubeRecord(tube_id="1", sample_name="A", concentration_value=50.0, concentration_unit="ug").total_amount_ug, 50.0)
        self.assertAlmostEqual(TubeRecord(tube_id="2", sample_name="B", concentration_value=2.0, concentration_unit="g").total_amount_mg, 2000.0)

    def test_length_estimate_mw_source_dsdna_and_rna(self) -> None:
        dna = TubeRecord(tube_id="d1", sample_name="Amplicon", sample_type="Plasmid", length_bp=1000)
        self.assertEqual(dna.mw_source, "Est. Length")
        self.assertAlmostEqual(dna.effective_mw_da, 650_000.0)

        rna = TubeRecord(tube_id="r1", sample_name="mRNA", sample_type="RNA", length_bp=100)
        self.assertAlmostEqual(rna.effective_mw_da, 33_000.0)

    def test_tube_record_to_dict_and_from_dict_roundtrip(self) -> None:
        t = TubeRecord(
            tube_id="rt1",
            sample_name="T7_RNAP",
            alt_names=("T7Pol", "Pol1"),
            cycle_number="Batch9",
            volume_ul=2000.0,
            volume_unit="mL",
            concentration_value=5.0,
            concentration_unit="mg/mL",
            molecular_weight_kda=98.8,
            ph=7.5,
            ph_temp_c=4.0,
            prep_scale="Large-Scale",
            is_large_scale=True,
            is_purified_single_band=True,
            custom_fields={"purity_pct": 98},  # type: ignore[arg-type]
        )
        d = t.to_dict()
        t2 = TubeRecord.from_dict(d)
        self.assertEqual(t2.sample_name, "T7_RNAP")
        self.assertEqual(t2.alt_names, ("T7Pol", "Pol1"))
        self.assertEqual(t2.cycle_number, "Batch9")
        self.assertEqual(t2.custom_fields_dict()["purity_pct"], 98)

    def test_from_dict_accepts_volume_with_ml_or_l_unit(self) -> None:
        t = TubeRecord.from_dict({"sample_name": "10X TBE", "volume": 2.0, "volume_unit": "L"})
        self.assertAlmostEqual(t.volume_ul, 2_000_000.0)
        self.assertAlmostEqual(t.volume_in_unit, 2.0)

    def test_inventory_immutability_and_missing_tube_errors(self) -> None:
        inv = TubeInventory()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            inv.tubes = ()  # type: ignore[misc]
        with self.assertRaises(KeyError):
            inv.consume_volume("missing_id", 10.0)
        with self.assertRaises(KeyError):
            inv.move_tube("missing_id", "b1", "A1")
        with self.assertRaises(ValueError):
            inv.place_aliquots(TubeRecord(tube_id="x", sample_name="X"), "b1", [])

    def test_consume_to_zero_marks_depleted(self) -> None:
        inv = TubeInventory().add_tube(TubeRecord(tube_id="t1", sample_name="Buffer", volume_ul=10.0))
        inv2 = inv.consume_volume("t1", 25.0)
        self.assertEqual(inv2.get_tube("t1").volume_ul, 0.0)
        self.assertEqual(inv2.get_tube("t1").effective_status, "Depleted")
        self.assertEqual(inv.get_tube("t1").volume_ul, 10.0)

    def test_filter_tubes_by_protein_type_freezer_box_and_status(self) -> None:
        b = FreezerBoxSpec.from_slot_count("Proteins", "Freezer -80", color_tag="teal", box_id="bp")
        t1 = TubeRecord(tube_id="p1", sample_name="GluK2", sample_type="Protein", protein_type="Receptor", box_id="bp", volume_ul=100.0)
        t2 = TubeRecord(tube_id="p2", sample_name="BSA", sample_type="Protein", protein_type="Carrier", box_id="bp", volume_ul=0.0)
        inv = TubeInventory().add_box(b).add_tube(t1).add_tube(t2)
        self.assertEqual(len(inv.filter_tubes(protein_type="Receptor", freezer_location="-80", box_label="Proteins")), 1)
        self.assertEqual(len(inv.filter_tubes(status="Depleted")), 1)

    def test_invalid_path_guards_on_json_and_csv(self) -> None:
        with self.assertRaises(ValueError):
            TubeInventory.from_json("bad\npath.json")
        with self.assertRaises(ValueError):
            TubeInventory.from_csv("bad\npath.csv")

    def test_half_box_and_tray_slot_layouts(self) -> None:
        half = FreezerBoxSpec(box_id="half1", box_label="Half Box", freezer_name="-80C", box_type="half-box")
        self.assertEqual((half.box_type, half.rows, half.cols), ("5x9", 5, 9))
        half_slots = half.iter_slots()
        self.assertEqual(len(half_slots), 45)
        self.assertEqual(half_slots[0], "A1")
        self.assertEqual(half_slots[-1], "E9")

        tray24 = FreezerBoxSpec.from_slot_count("Tray 24", "4C Fridge", slots=24, box_id="t24")
        self.assertEqual((tray24.box_type, tray24.rows, tray24.cols), ("4x6", 4, 6))
        self.assertEqual(tray24.iter_slots()[-1], "D6")

        tray96 = FreezerBoxSpec.from_slot_count("Plate 96", "-20C", slots=96, box_type="96-well", box_id="t96")
        self.assertEqual((tray96.box_type, tray96.rows, tray96.cols), ("8x12", 8, 12))
        self.assertEqual(len(tray96.iter_slots()), 96)
        self.assertEqual(tray96.iter_slots()[-1], "H12")

        from biolabcalc.restriction_engine import FrozenDict

        fd = FrozenDict({"supercoiled": 2000})
        with self.assertRaises(TypeError):
            fd["supercoiled"] = 100


if __name__ == "__main__":
    unittest.main()
