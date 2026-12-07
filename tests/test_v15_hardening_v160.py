"""Sprint 1 (v1.6.0) v1.5.0 module hardening tests: frozen dataclass immutability, tuple coercion, numeric guards, and plugin isolation."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError

_src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from biolabcalc.in_vivo import (
    MouseExperimentRecord,
    MouseObservation,
    MouseStrainModel,
    MouseSubject,
    calculate_mouse_dose,
    evaluate_mouse_welfare,
    export_arrive_report_html,
)
from biolabcalc.plugins import discover_plugins, load_all_plugins, load_plugin_module
from biolabcalc.protein_recommender import (
    ProteinBiophysicalProfile,
    ProteinRecommendationResult,
    recommend_protein_strategy,
)
from biolabcalc.theme import ThemeConfig


class TestV15HardeningV160(unittest.TestCase):
    """Verify BUG-06 hardening across in_vivo, protein_recommender, theme, and plugins."""

    def test_in_vivo_frozen_dataclasses_and_tuple_coercion(self) -> None:
        strain = MouseStrainModel(strain_id="S1", name="B6", modified_alleles=["Cre", "LoxP"])  # type: ignore[arg-type]
        self.assertIsInstance(strain.modified_alleles, tuple)
        with self.assertRaises(FrozenInstanceError):
            strain.name = "Changed"  # type: ignore[misc]

        obs = MouseObservation(
            observation_id="O1",
            subject_id="M1",
            timestamp="2026-01-01",
            weight_g=24.0,
            baseline_weight_g=25.0,
            weight_change_pct=-4.0,
            clinical_signs=["ruffled"],  # type: ignore[arg-type]
            endpoint_reasons={"none"},  # type: ignore[arg-type]
        )
        self.assertIsInstance(obs.clinical_signs, tuple)
        self.assertIsInstance(obs.endpoint_reasons, tuple)

        subj = MouseSubject(subject_id="M1", strain_id="S1")
        exp = MouseExperimentRecord(
            experiment_id="E1",
            iacuc_protocol_number="IACUC-1",
            title="Study",
            hypothesis_or_objective="Test",
            primary_investigator="PI",
            cohorts=["A", "B"],  # type: ignore[arg-type]
            subjects=[subj],  # type: ignore[arg-type]
            observations=[obs],  # type: ignore[arg-type]
            harvested_tissue_tube_ids=["T1"],  # type: ignore[arg-type]
        )
        self.assertIsInstance(exp.cohorts, tuple)
        self.assertIsInstance(exp.subjects, tuple)
        self.assertIsInstance(exp.observations, tuple)
        self.assertIsInstance(exp.harvested_tissue_tube_ids, tuple)

    def test_in_vivo_rejects_nan_and_inf(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), 0.0, -5.0):
            with self.assertRaises(ValueError):
                calculate_mouse_dose(bad, 10.0, 2.0, "IP")
            with self.assertRaises(ValueError):
                evaluate_mouse_welfare(bad, 20.0)

    def test_protein_recommender_nested_tuple_coercion_and_frozen(self) -> None:
        prof = ProteinBiophysicalProfile(
            sequence="MVKVY",
            length=5,
            molecular_weight_da=620.0,
            isoelectric_point=8.5,
            gravy_index=0.5,
            cysteine_count=0,
            predicted_disulfide_bonds=0,
            has_odd_cysteines=False,
            n_glycosylation_sites=[1, 3],  # type: ignore[arg-type]
            is_membrane_predicted=False,
        )
        self.assertIsInstance(prof.n_glycosylation_sites, tuple)
        res = ProteinRecommendationResult(
            target_name="Test",
            application="crystallography",
            biophysical_profile=prof,
            recommended_hosts=[["E. coli", "Fast", 90]],  # type: ignore[arg-type]
            recommended_tags=[["His6", "Compact"]],  # type: ignore[arg-type]
            recommended_cleavage_proteases=[["TEV", "Specific"]],  # type: ignore[arg-type]
            recommended_lysis_buffer_ph=7.5,
            recommended_sec_buffer_ph=7.5,
            buffer_rationale="Above pI",
            detergent_or_additive_guidance=["None"],  # type: ignore[arg-type]
            warnings=["Check solubility"],  # type: ignore[arg-type]
        )
        self.assertIsInstance(res.recommended_hosts, tuple)
        self.assertIsInstance(res.recommended_hosts[0], tuple)
        self.assertIsInstance(res.recommended_tags[0], tuple)
        self.assertIsInstance(res.recommended_cleavage_proteases[0], tuple)
        with self.assertRaises(FrozenInstanceError):
            res.target_name = "Other"  # type: ignore[misc]

    def test_theme_config_frozen_and_nan_font_scale_guarded(self) -> None:
        cfg = ThemeConfig(
            name="t",
            accent_hex="#1D4ED8",
            bg_hex="#FFFFFF",
            surface_hex="#F8FAFC",
            ink_hex="#0F172A",
            ink_muted_hex="#64748B",
            hairline_hex="#E2E8F0",
            font_scale=float("nan"),
        )
        self.assertEqual(cfg.font_scale, 1.0)
        self.assertTrue(math.isfinite(cfg.font_scale))
        with self.assertRaises(FrozenInstanceError):
            cfg.font_scale = 2.0  # type: ignore[misc]

    def test_plugins_isolate_malformed_and_traversal_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            old_home = os.environ.get("BIOLABCALC_HOME")
            try:
                os.environ["BIOLABCALC_HOME"] = tmpdir
                pdir = os.path.join(tmpdir, "plugins")
                os.makedirs(pdir, exist_ok=True)

                # 1. Valid plugin
                with open(os.path.join(pdir, "good_plugin.py"), "w", encoding="utf-8") as f:
                    f.write("OK = True\n")

                # 2. Syntax error plugin
                with open(os.path.join(pdir, "broken_syntax_plugin.py"), "w", encoding="utf-8") as f:
                    f.write("def broken(:\n")

                # 3. Runtime crash plugin
                with open(os.path.join(pdir, "crash_plugin.py"), "w", encoding="utf-8") as f:
                    f.write("raise RuntimeError('boom')\n")

                # 4. Malformed plugin.json
                bad_json_dir = os.path.join(pdir, "bad_json_plugin")
                os.makedirs(bad_json_dir, exist_ok=True)
                with open(os.path.join(bad_json_dir, "plugin.json"), "w", encoding="utf-8") as f:
                    f.write("{not valid json")

                # 5. Path traversal in plugin.json entry
                trav_dir = os.path.join(pdir, "traversal_plugin")
                os.makedirs(trav_dir, exist_ok=True)
                with open(os.path.join(trav_dir, "plugin.json"), "w", encoding="utf-8") as f:
                    json.dump({"name": "traversal_plugin", "entry": "../../outside.py"}, f)

                discovered = discover_plugins()
                names = {r.name for r in discovered}
                self.assertIn("good_plugin", names)
                self.assertIn("broken_syntax_plugin", names)
                self.assertIn("crash_plugin", names)

                # Malformed plugins fail gracefully and do not leave poisoned sys.modules entries
                for bad_name in ("broken_syntax_plugin", "crash_plugin", "bad_json_plugin", "traversal_plugin"):
                    rec = next(r for r in discovered if r.name == bad_name)
                    self.assertIsNone(load_plugin_module(rec))
                    self.assertNotIn(f"biolabcalc_plugin_{bad_name}", sys.modules)

                # load_all_plugins loads good_plugin without crashing
                results = load_all_plugins()
                by_name = {r.name: r for r in results}
                self.assertTrue(by_name["good_plugin"].loaded)
                self.assertFalse(by_name["broken_syntax_plugin"].loaded)
                self.assertFalse(by_name["crash_plugin"].loaded)
                self.assertIsNotNone(by_name["crash_plugin"].error)
            finally:
                sys.modules.pop("biolabcalc_plugin_good_plugin", None)
                if old_home is not None:
                    os.environ["BIOLABCALC_HOME"] = old_home
                else:
                    os.environ.pop("BIOLABCALC_HOME", None)

    def test_in_vivo_arrive_report_escapes_html_and_handles_tuple_coercion(self) -> None:
        exp = MouseExperimentRecord(
            experiment_id="EXP-XSS",
            iacuc_protocol_number="IACUC-<script>alert(1)</script>",
            title="<img src=x onerror=alert(1)>",
            hypothesis_or_objective="Safety",
            primary_investigator="PI",
            cohorts=["<script>"],  # type: ignore[arg-type]
        )
        html_out = export_arrive_report_html(exp)
        self.assertNotIn("<script>alert(1)</script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)

    def test_protein_recommender_rejects_empty_sequence_and_escapes_repr_html(self) -> None:
        with self.assertRaises(ValueError):
            recommend_protein_strategy("   ")
        res = recommend_protein_strategy("MVKVYAPASSANMSVGFDVLGAAVTPVDGALL", target_name="<script>x</script>")
        rendered = res._repr_html_()
        self.assertNotIn("<script>x</script>", rendered)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", rendered)


if __name__ == "__main__":
    unittest.main()
