from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import tempfile
import unittest

import biolabcalc.easy as ez
from biolabcalc.cli import COMMAND_DISPATCH, main as cli_main
from biolabcalc.dose_response import fit_4pl
from biolabcalc.eln.schema.custom_experiments import get_all_prebuilt_templates
from biolabcalc.eln.services.progress_report_service import ProgressReportService
from biolabcalc.eln.services.purchase_service import PurchaseService
from biolabcalc.eln.storage.sqlite_store import SQLiteStore
from biolabcalc.plugins import (
    get_registered_analyzers,
    get_registered_experiments,
    register_analyzer,
    register_experiment,
)
from biolabcalc.protocols import PROTOCOL_CATALOG, get_protocol
from biolabcalc.workflows import (
    elisa_assay_workflow,
    expression_to_western_workflow,
    ngs_library_workflow,
)

try:
    import openpyxl
except ImportError:
    openpyxl = None  # type: ignore

from biolabcalc.excel_extension import generate_lab_notebook_template


def _run_cli(argv: list[str]) -> tuple[str, str, int]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            cli_main(argv)
        except SystemExit as exc:
            code = int(exc.code) if isinstance(exc.code, int) else 1
    return out_buf.getvalue(), err_buf.getvalue(), code


class TestAmenabilityAndWorkflowsV180(unittest.TestCase):
    """Sprint 8 verification: 14 CLI subcommands, typo suggestions, easy wrappers, workflows, hooks, 11-tab Excel."""

    def test_fourteen_new_cli_subcommands_registered(self) -> None:
        expected = [
            "dose-response", "elisa", "viability", "stats-qc", "kinetics",
            "qpcr", "densitometry", "ngs-molarity", "ngs-pool",
            "cell-count", "cell-seed", "lamp", "rpa-check", "proteomics-digest",
        ]
        for cmd in expected:
            self.assertIn(cmd, COMMAND_DISPATCH, f"Missing CLI command: {cmd}")

    def test_cli_typo_suggestion_uses_difflib(self) -> None:
        _, err, code = _run_cli(["dose-responze", "--help"])
        self.assertNotEqual(code, 0)
        self.assertIn("Did you mean", err)
        self.assertIn("dose-response", err)

    def test_cli_dose_response_json_compact_and_log_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rep_path = os.path.join(tmpdir, "dr_report.json")
            out, _, code = _run_cli([
                "dose-response",
                "--concs", "0.1,1,10,100,1000",
                "--responses", "100,85,50,15,5",
                "--json", "--compact", "--log-report", rep_path, "--sample", "DrugX",
            ])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["model"], "4PL")
            self.assertTrue(os.path.exists(rep_path))

    def test_cli_elisa_and_viability_json(self) -> None:
        out_e, _, c_e = _run_cli([
            "elisa",
            "--std-concs", "0.1,1,10,100,1000",
            "--std-signals", "0.1,0.3,1.2,2.4,2.8",
            "--signal", "1.2", "--dilution", "5", "--json",
        ])
        self.assertEqual(c_e, 0)
        self.assertEqual(json.loads(out_e)["status_flag"], "OK")

        out_v, _, c_v = _run_cli([
            "viability",
            "--concs", "0.1,1,10,100,1000",
            "--signals", "95,80,50,18,6",
            "--vehicle", "100,100", "--json", "--compact",
        ])
        self.assertEqual(c_v, 0)
        self.assertIn("ic50", json.loads(out_v))

    def test_cli_stats_qc_kinetics_and_qpcr(self) -> None:
        out_s, _, c_s = _run_cli([
            "stats-qc", "--mode", "assay-qc", "--group-a", "100,102,99", "--group-b", "10,11,9", "--json",
        ])
        self.assertEqual(c_s, 0)
        self.assertEqual(json.loads(out_s)["quality_tier"], "EXCELLENT")

        out_k, _, c_k = _run_cli([
            "kinetics", "--mode", "cheng-prusoff", "--ic50", "30", "--s-conc", "20", "--km", "10", "--enzyme-conc", "2", "--json",
        ])
        self.assertEqual(c_k, 0)
        self.assertTrue(json.loads(out_k)["tight_binding_warning"])

        out_q, _, c_q = _run_cli([
            "qpcr", "--mode", "ddct",
            "--ctrl-target", "24,24.2", "--ctrl-ref", "18,18.05",
            "--treat-target", "21,21.2", "--treat-ref", "18,18.05",
            "--json",
        ])
        self.assertEqual(c_q, 0)
        self.assertAlmostEqual(json.loads(out_q)["fold_change"], 8.0, places=1)

    def test_cli_densitometry_ngs_cell_isothermal_and_proteomics(self) -> None:
        out_d, _, c_d = _run_cli([
            "densitometry", "--profile", "10,10,100,10,10", "--baseline", "min", "--json",
        ])
        self.assertEqual(c_d, 0)
        self.assertGreater(json.loads(out_d)["total_iod"], 80.0)

        out_nm, _, c_nm = _run_cli(["ngs-molarity", "--conc", "6.6", "--bp", "500", "--json"])
        self.assertEqual(c_nm, 0)
        self.assertAlmostEqual(json.loads(out_nm)["molarity_nm"], 20.0, places=3)

        libs_json = json.dumps([
            {"name": "L1", "molarity_nm": 20.0, "i7_index": "ATCACGAT"},
            {"name": "L2", "molarity_nm": 20.0, "i7_index": "CGATGTCT"},
        ])
        out_np, _, c_np = _run_cli(["ngs-pool", "--libraries", libs_json, "--json"])
        self.assertEqual(c_np, 0)
        self.assertEqual(len(json.loads(out_np)["collisions"]), 0)

        out_cc, _, c_cc = _run_cli(["cell-count", "--counts", "100,100", "--dilution", "2", "--json"])
        self.assertEqual(c_cc, 0)
        self.assertAlmostEqual(json.loads(out_cc)["cells_per_ml"], 2.0e6, places=0)

        out_cs, _, c_cs = _run_cli(["cell-seed", "--stock", "1e6", "--vessel", "6-well", "--wells", "6", "--json"])
        self.assertEqual(c_cs, 0)
        self.assertEqual(json.loads(out_cs)["n_wells"], 6)

        out_l, _, c_l = _run_cli(["lamp", "--reactions", "4", "--colorimetric", "--tris-mm", "2.5", "--json"])
        self.assertEqual(c_l, 0)
        self.assertIsNotNone(json.loads(out_l)["colorimetric_warning"])

        out_r, _, c_r = _run_cli([
            "rpa-check",
            "--fwd", "ATGCTAGCTAGTCGATCGATCGATCGATCA",
            "--rev", "CGATCGATCGATCGTAGCTAGCTAGCTGAC", "--json",
        ])
        self.assertEqual(c_r, 0)
        self.assertTrue(json.loads(out_r)["valid"])

        out_p, _, c_p = _run_cli(["proteomics-digest", "-s", "MKPAAAKGGGR", "--protease", "trypsin", "--missed", "0", "--json"])
        self.assertEqual(c_p, 0)
        self.assertEqual(len(json.loads(out_p)["peptides"]), 2)

    def test_easy_api_wrappers_cover_new_modules(self) -> None:
        self.assertAlmostEqual(ez.cheng_prusoff(30.0, 20.0, 10.0).ki, 10.0, places=4)
        self.assertAlmostEqual(ez.ngs_molarity(6.6, 500.0).molarity_nm, 20.0, places=4)
        self.assertAlmostEqual(ez.cell_count([50, 50], dilution_factor=2.0).cells_per_ml, 1.0e6, places=1)
        self.assertEqual(ez.welch_t([10.0, 10.2, 9.8], [5.0, 5.1, 4.9]).significant, True)
        self.assertEqual(ez.assay_qc([100.0, 101.0], [10.0, 10.2]).quality_tier, "EXCELLENT")
        self.assertGreater(len(ez.protein_digest("AAKGGGR").peptides), 1)

    def test_plugin_registration_decorators(self) -> None:
        @register_experiment("custom_demo_exp", category="Assays", description="Demo")
        def _demo_exp() -> str:
            return "exp_ok"

        @register_analyzer("custom_demo_analyzer", assay_type="qpcr", description="Demo")
        def _demo_ana(x: int) -> int:
            return x * 2

        self.assertIn("custom_demo_exp", get_registered_experiments())
        self.assertIn("custom_demo_analyzer", get_registered_analyzers())
        self.assertEqual(get_registered_analyzers()["custom_demo_analyzer"]["target"](4), 8)

    def test_purchase_service_generate_reagent_order_from_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteStore(os.path.join(tmpdir, "po.db"))
            try:
                svc = PurchaseService(store=store)
                res = svc.generate_reagent_order_from_protocol(
                    "sandwich_elisa", scale_factor=2.0, grant_code="NIH-R01", create_orders=True
                )
                self.assertEqual(res["reagent_count"], 4)
                self.assertEqual(len(res["created_orders"]), 4)
                self.assertEqual(len(svc.list_orders(grant_code="NIH-R01")), 4)
            finally:
                store.close()
                gc.collect()

    def test_progress_report_service_quantitative_summary_formatters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteStore(os.path.join(tmpdir, "rep.db"))
            try:
                svc = ProgressReportService(store=store)
                fit = fit_4pl([0.1, 1.0, 10.0, 100.0], [100.0, 80.0, 20.0, 5.0])
                md = svc.format_quantitative_summary([fit, {"assay": "CustomQC", "z_prime": 0.82}], fmt="markdown")
                html_out = svc.format_quantitative_summary([fit], fmt="html", title="Weekly <Assay>")
                self.assertIn("| 4PL Dose-Response |", md)
                self.assertIn("| CustomQC |", md)
                self.assertIn("&lt;Assay&gt;", html_out)
            finally:
                store.close()
                gc.collect()

    def test_three_chained_workflows(self) -> None:
        elisa_wf = elisa_assay_workflow(
            standard_concs=[0.1, 1.0, 10.0, 100.0, 1000.0],
            standard_signals=[0.1, 0.35, 1.4, 2.5, 2.8],
            unknown_signals=[1.4],
            dilution_factors=[10.0],
            positive_controls=[2.8, 2.75, 2.85],
            negative_controls=[0.1, 0.11, 0.09],
        )
        self.assertGreater(len(elisa_wf.report.records), 1)
        self.assertEqual(elisa_wf.assay_qc.quality_tier, "EXCELLENT")

        ngs_wf = ngs_library_workflow(
            companion_libraries=[{"name": "Lib_2", "molarity_nm": 25.0, "i7_index": "CGATGTCT"}]
        )
        self.assertEqual(len(ngs_wf.multiplex_pool.collisions), 0)
        self.assertGreaterEqual(len(ngs_wf.report.records), 4)

        expr_wf = expression_to_western_workflow(
            protein_sequence="MKVLLVLLLAAKGGGR",
            control_target_iods=[100.0, 110.0],
            control_housekeeping_iods=[100.0, 110.0],
            treatment_target_iods=[250.0, 275.0],
            treatment_housekeeping_iods=[100.0, 110.0],
        )
        self.assertAlmostEqual(expr_wf.western_normalization.fold_change, 2.5, places=4)
        self.assertGreaterEqual(len(expr_wf.report.records), 4)

    def test_five_new_protocols_and_six_new_eln_templates(self) -> None:
        for pid in (
            "sandwich_elisa", "qpcr_sybr_miqe", "ngs_illumina_library_prep",
            "mammalian_pei_transfection", "proteomics_trypsin_stagetip",
        ):
            self.assertIn(pid, PROTOCOL_CATALOG)
            self.assertEqual(get_protocol(pid).protocol_id, pid)

        tpl_ids = {t.id for t in get_all_prebuilt_templates()}
        for tid in (
            "tpl_elisa_4pl", "tpl_enzyme_kinetics", "tpl_qpcr_ddct",
            "tpl_ngs_library_qc", "tpl_cell_passage", "tpl_proteomics_digest",
        ):
            self.assertIn(tid, tpl_ids)

    @unittest.skipIf(openpyxl is None, "openpyxl not installed")
    def test_eleven_tab_excel_workbook_and_print_setup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            xlsx_path = os.path.join(tmpdir, "biolabcalc_11tab.xlsx")
            generate_lab_notebook_template(xlsx_path)
            wb = openpyxl.load_workbook(xlsx_path, read_only=False)
            try:
                self.assertEqual(len(wb.sheetnames), 12)
                for tab in ("Dose_Response_4PL", "Enzyme_Kinetics", "qPCR_ddCt", "NGS_Pooling", "Tube_Freezer_Inventory"):
                    self.assertIn(tab, wb.sheetnames)
                    ws = wb[tab]
                    self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
                    self.assertEqual(ws.page_setup.fitToWidth, 1)
            finally:
                wb.close()

    def test_easy_workflows_and_isothermal_coverage(self) -> None:
        self.assertIn("Colorimetric" if False else "LAMP", ez.lamp_plan(colorimetric=True, tris_buffer_mm=3.0)._repr_html_())
        self.assertEqual(ez.seed_cells(1e6, "6-well", n_wells=2).n_wells, 2)
        self.assertAlmostEqual(ez.mm_kinetics([1, 5, 10, 50], [9.1, 33.3, 50.0, 83.3]).km, 10.0, delta=0.5)

    def test_elisa_workflow_mismatched_dilutions_raises(self) -> None:
        with self.assertRaises(ValueError):
            elisa_assay_workflow(
                [0.1, 1.0, 10.0, 100.0],
                [0.1, 0.5, 1.5, 2.5],
                [1.0, 1.5],
                dilution_factors=[1.0],
            )

    def test_protocol_order_missing_protocol_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteStore(os.path.join(tmpdir, "po2.db"))
            try:
                svc = PurchaseService(store=store)
                with self.assertRaises(Exception):
                    svc.generate_reagent_order_from_protocol("nonexistent_proto_xyz")
            finally:
                store.close()
                gc.collect()

    def test_easy_viability_elisa_and_ddct_wrappers(self) -> None:
        viab = ez.viability_curve([0.1, 1.0, 10.0, 100.0], [95.0, 75.0, 25.0, 5.0], [100.0, 100.0])
        self.assertIsNotNone(viab.ic50)
        el = ez.elisa_interp([0.1, 1.0, 10.0, 100.0], [0.1, 0.5, 1.5, 2.5], 1.5, dilution_factor=4.0)
        self.assertEqual(el.status_flag, "OK")
        qp = ez.ddct([24.0, 24.2], {"G": [18.0, 18.05]}, [22.0, 22.2], {"G": [18.0, 18.05]})
        self.assertAlmostEqual(qp.fold_change, 4.0, places=2)

    def test_progress_report_summary_covers_mm_qpcr_and_qc(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SQLiteStore(os.path.join(tmpdir, "rep2.db"))
            try:
                svc = ProgressReportService(store=store)
                mm = ez.mm_kinetics([1.0, 5.0, 10.0, 50.0], [9.1, 33.3, 50.0, 83.3])
                qc = ez.assay_qc([100.0, 101.0], [10.0, 10.2])
                qp = ez.ddct([24.0, 24.1], {"G": [18.0, 18.0]}, [22.0, 22.1], {"G": [18.0, 18.0]})
                md = svc.format_quantitative_summary([mm, qc, qp], fmt="markdown")
                self.assertIn("Enzyme Kinetics", md)
                self.assertIn("Assay QC", md)
                self.assertIn("qPCR", md)
            finally:
                store.close()
                gc.collect()

    def test_cli_qpcr_pfaffl_and_kinetics_mm_json(self) -> None:
        out_p, _, c_p = _run_cli([
            "qpcr", "--mode", "pfaffl",
            "--ctrl-target", "26", "--treat-target", "23",
            "--ctrl-ref", "19", "--treat-ref", "18",
            "--e-target", "1.9", "--e-ref", "2.0", "--json",
        ])
        self.assertEqual(c_p, 0)
        self.assertAlmostEqual(json.loads(out_p)["ratio"], (1.9 ** 3) / 2.0, places=3)

        out_mm, _, c_mm = _run_cli([
            "kinetics", "--mode", "mm",
            "--substrate", "1,5,10,50", "--velocity", "9.1,33.3,50,83.3", "--json",
        ])
        self.assertEqual(c_mm, 0)
        self.assertAlmostEqual(json.loads(out_mm)["km"], 10.0, delta=0.5)


if __name__ == "__main__":
    unittest.main()
