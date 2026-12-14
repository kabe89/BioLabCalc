"""Sprint A4 verification tests: CLI safety, unit parsing, undo, dry-run/read-only & WCAG AAA contrast."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from biolabcalc import __version__
from biolabcalc.cli import build_parser, main as cli_main
from biolabcalc.easy import dilute
from biolabcalc.tube_inventory import DEFAULT_FREEZER_NAME
from biolabcalc.units import UnitParser


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        try:
            cli_main(argv)
        except SystemExit as exc:
            code = int(exc.code) if isinstance(exc.code, int) else (1 if exc.code else 0)
    return code, out_buf.getvalue(), err_buf.getvalue()


def _srgb_channel(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _contrast_ratio(hex1: str, hex2: str) -> float:
    def lum(hx: str) -> float:
        hx = hx.lstrip("#")
        if len(hx) == 3:
            hx = "".join(ch * 2 for ch in hx)
        r = _srgb_channel(int(hx[0:2], 16) / 255.0)
        g = _srgb_channel(int(hx[2:4], 16) / 255.0)
        b = _srgb_channel(int(hx[4:6], 16) / 255.0)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    l1, l2 = lum(hex1), lum(hex2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class TestSprintA4CliSafetyAndContrast(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.inv_path = str(self.tmp_dir / "inv.json")
        self.db_path = str(self.tmp_dir / "reg.sqlite3")
        self.seq_path = str(self.tmp_dir / "seqs.json")
        self.audit_path = str(self.tmp_dir / "inventory_audit.jsonl")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unit_parser_and_dilute_preserves_units(self) -> None:
        self.assertAlmostEqual(UnitParser.parse_unit_quantity("100 uL", default_unit="ul", category="volume"), 100.0)
        self.assertAlmostEqual(UnitParser.parse_unit_quantity("0.5 mL", default_unit="ul", category="volume"), 500.0)
        self.assertAlmostEqual(UnitParser.parse_unit_quantity("50 nL", default_unit="ul", category="volume"), 0.05)
        with self.assertRaises(ValueError):
            UnitParser.parse_unit_quantity("100 bananas", default_unit="ul", category="volume")

        d = dilute(c1="10X", c2="1X", v2="25 uL")
        self.assertEqual(d["conc_unit"], "X")
        self.assertEqual(d["vol_unit"], "µL")
        self.assertAlmostEqual(d["v1"], 2.5, places=4)
        self.assertAlmostEqual(d["diluent_needed"], 22.5, places=4)

        code, out, err = _run_cli(["dilute", "-c1", "10X", "-c2", "1X", "-v2", "25 uL"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("10.0 X", out)
        self.assertIn("1.0 X", out)
        self.assertIn("2.50 µL", out)

    def test_unit_flags_and_unknown_unit_rejection(self) -> None:
        code, out, err = _run_cli(["nanodrop", "-u", "4 uM", "-v", "0.5 mL", "-t", "rna"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("500.0 µL", out)

        code_bad, _, err_bad = _run_cli(["precipitate", "-v", "100 bananas"])
        self.assertNotEqual(code_bad, 0)
        self.assertIn("invalid", err_bad.lower())

        code_ver, out_ver, _ = _run_cli(["-V"])
        self.assertEqual(code_ver, 0)
        self.assertIn(__version__, out_ver)

        # Ensure ntp-ph preserves -v1 / -v2 without colliding on -V
        code_ntp, out_ntp, err_ntp = _run_cli(["ntp-ph", "-v1", "4.0", "-v2", "16.0"])
        self.assertEqual(code_ntp, 0, msg=err_ntp)
        self.assertIn("16.0 mL", out_ntp)

    def test_beginner_menu_grouped_help_start_and_flag_typo_hints(self) -> None:
        code_bare, out_bare, _ = _run_cli([])
        self.assertEqual(code_bare, 0)
        self.assertIn("Quick-Start", out_bare)
        self.assertIn("biolabcalc start", out_bare)

        code_help, out_help, _ = _run_cli(["--help"])
        self.assertEqual(code_help, 0)
        self.assertIn("Wet-Bench Calculations", out_help)
        self.assertIn("Freezer & Tube Inventory", out_help)

        code_start, out_start, _ = _run_cli(["start", "--non-interactive", "--json"])
        self.assertEqual(code_start, 0)
        payload = json.loads(out_start)
        self.assertEqual(payload["status"], "success")
        self.assertGreaterEqual(len(payload["quick_start_tasks"]), 5)

        code_typo, _, err_typo = _run_cli(["dilute", "--volum", "10"])
        self.assertNotEqual(code_typo, 0)
        self.assertIn("Did you mean", err_typo)

    def test_inventory_safe_defaults_box_typo_search_and_mark_left(self) -> None:
        parser = build_parser()
        imp_ns = parser.parse_args(["tube", "import-excel", "-i", "dummy.xlsx"])
        self.assertEqual(imp_ns.conflict, "skip")
        sync_ns = parser.parse_args(["tube", "sync-excel", "-i", "dummy.xlsx"])
        self.assertEqual(sync_ns.conflict, "skip")

        # Default freezer string consistency
        add_ns = parser.parse_args(["tube", "add", "--name", "SampleA"])
        self.assertEqual(add_ns.freezer, DEFAULT_FREEZER_NAME)

        # Missing box without --create-box fails
        c_fail, _, e_fail = _run_cli(
            [
                "tube",
                "add",
                "--name",
                "SampleA",
                "--box-label",
                "Enzyme Box",
                "--volume",
                "100 uL",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
            ]
        )
        self.assertNotEqual(c_fail, 0)
        self.assertIn("--create-box", e_fail)

        # With --create-box succeeds; typo box suggests close match
        c_ok, _, e_ok = _run_cli(
            [
                "tube",
                "add",
                "--name",
                "T7 RNAP",
                "--box-label",
                "Enzyme Box",
                "--create-box",
                "--volume",
                "100 uL",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--audit-log",
                self.audit_path,
                "--json",
            ]
        )
        self.assertEqual(c_ok, 0, msg=e_ok)

        c_typo_box, _, e_typo_box = _run_cli(
            [
                "tube",
                "add",
                "--name",
                "SampleB",
                "--box-label",
                "Enzime Box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
            ]
        )
        self.assertNotEqual(c_typo_box, 0)
        self.assertIn("Did you mean: Enzyme Box?", e_typo_box)

        # Search supports positional AND --query
        c_s1, out_s1, _ = _run_cli(["tube", "search", "T7", "--inventory", self.inv_path, "--json"])
        self.assertEqual(c_s1, 0)
        self.assertEqual(json.loads(out_s1)["count"], 1)

        # Export supports --output and --out alias
        fasta_out = str(self.tmp_dir / "out.fasta")
        c_exp, _, err_exp = _run_cli(["tube", "export-fasta", "--output", fasta_out, "--inventory", self.inv_path, "--json"])
        self.assertEqual(c_exp, 0, msg=err_exp)
        self.assertTrue(os.path.isfile(fasta_out))

        # mark-left requires --yes when auto_communal is True
        c_set, _, err_set = _run_cli(["user", "set-me", "--name", "Undergrad One", "--db", self.db_path, "--config", str(self.tmp_dir / "u.json"), "--json"])
        self.assertEqual(c_set, 0, msg=err_set)
        c_left_no, _, e_left_no = _run_cli(["user", "mark-left", "--user", "undergrad_one", "--db", self.db_path, "--inventory", self.inv_path])
        self.assertNotEqual(c_left_no, 0)
        self.assertIn("--yes", e_left_no)

    def test_undo_consume_move_add_and_seq_delete(self) -> None:
        # 1. Add tube -> verify undo add
        c_add, out_add, err_add = _run_cli(
            [
                "tube",
                "add",
                "--name",
                "Taq Polymerase",
                "--box-label",
                "Box1",
                "--create-box",
                "--slot",
                "A1",
                "--volume",
                "100 uL",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--audit-log",
                self.audit_path,
                "--json",
            ]
        )
        self.assertEqual(c_add, 0, msg=err_add)
        tid = json.loads(out_add)["tubes"][0]["tube_id"]

        # 2. Invalid unit on consume fails cleanly
        c_bad_u, _, e_bad_u = _run_cli(
            ["tube", "consume", "--tube-id", tid, "--amount", "10", "--unit", "bananas", "--inventory", self.inv_path]
        )
        self.assertNotEqual(c_bad_u, 0)
        self.assertIn("unknown volume unit", e_bad_u.lower())

        # 3. Consume 20 uL -> move A1 to B2 -> undo move -> undo consume -> undo add
        c_cons, out_cons, _ = _run_cli(
            ["tube", "consume", "--tube-id", tid, "--amount", "20 uL", "--inventory", self.inv_path, "--audit-log", self.audit_path, "--json"]
        )
        self.assertEqual(c_cons, 0)
        self.assertAlmostEqual(json.loads(out_cons)["tube"]["volume_ul"], 80.0)

        c_mv, _, _ = _run_cli(
            ["tube", "move", "--tube-id", tid, "--to-slot", "B2", "--inventory", self.inv_path, "--audit-log", self.audit_path, "--json"]
        )
        self.assertEqual(c_mv, 0)

        # Undo move -> back to A1
        c_u1, out_u1, err_u1 = _run_cli(
            ["tube", "undo", "--yes", "--inventory", self.inv_path, "--audit-log", self.audit_path, "--json"]
        )
        self.assertEqual(c_u1, 0, msg=err_u1)
        self.assertEqual(json.loads(out_u1)["undone_action"], "move_tube")
        _, out_l1, _ = _run_cli(["tube", "list", "--inventory", self.inv_path, "--json"])
        self.assertEqual(json.loads(out_l1)["tubes"][0]["slot"], "A1")

        # Undo consume -> back to 100.0 uL & 0 F/T
        c_u2, out_u2, _ = _run_cli(
            ["tube", "undo", "--yes", "--inventory", self.inv_path, "--audit-log", self.audit_path, "--json"]
        )
        self.assertEqual(c_u2, 0)
        self.assertEqual(json.loads(out_u2)["undone_action"], "consume_volume")
        _, out_l2, _ = _run_cli(["tube", "list", "--inventory", self.inv_path, "--json"])
        self.assertAlmostEqual(json.loads(out_l2)["tubes"][0]["volume_ul"], 100.0)
        self.assertEqual(json.loads(out_l2)["tubes"][0]["freeze_thaw_cycles"], 0)

        # Undo add -> 0 tubes
        c_u3, out_u3, _ = _run_cli(
            ["tube", "undo", "--yes", "--inventory", self.inv_path, "--audit-log", self.audit_path, "--json"]
        )
        self.assertEqual(c_u3, 0)
        self.assertEqual(json.loads(out_u3)["undone_action"], "add_tube")
        self.assertEqual(json.loads(out_u3)["tube_count"], 0)

        # 4. seq delete -> tube undo restores sequence
        c_ss, _, err_ss = _run_cli(["seq", "save", "-n", "my_oligo", "-s", "ATGCGTAC", "--file-path", self.seq_path])
        self.assertEqual(c_ss, 0, msg=err_ss)
        c_sd, _, err_sd = _run_cli(["seq", "delete", "-n", "my_oligo", "--file-path", self.seq_path])
        self.assertEqual(c_sd, 0, msg=err_sd)
        c_su, out_su, err_su = _run_cli(["tube", "undo", "--yes", "--seq-store", self.seq_path, "--json"])
        self.assertEqual(c_su, 0, msg=err_su)
        self.assertEqual(json.loads(out_su)["restored_sequence_id"], "my_oligo")
        c_sg, out_sg, _ = _run_cli(["seq", "get", "-n", "my_oligo", "--file-path", self.seq_path, "--json"])
        self.assertEqual(c_sg, 0)
        self.assertEqual(json.loads(out_sg)["sequence"], "ATGCGTAC")

    def test_dry_run_and_read_only_write_protection(self) -> None:
        # --dry-run on add does not create inv.json or audit.jsonl
        c_dr, out_dr, err_dr = _run_cli(
            [
                "--dry-run",
                "tube",
                "add",
                "--name",
                "GhostTube",
                "--box-label",
                "GhostBox",
                "--create-box",
                "--volume",
                "50 uL",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(c_dr, 0, msg=err_dr)
        self.assertTrue(json.loads(out_dr)["dry_run"])
        self.assertFalse(os.path.exists(self.inv_path))

        # --read-only blocks mutating operations
        c_ro, _, err_ro = _run_cli(
            [
                "--read-only",
                "tube",
                "add",
                "--name",
                "BlockedTube",
                "--box-label",
                "Box1",
                "--create-box",
                "--inventory",
                self.inv_path,
            ]
        )
        self.assertNotEqual(c_ro, 0)
        self.assertIn("read-only", err_ro.lower())
        self.assertFalse(os.path.exists(self.inv_path))

        c_ro_seq, _, err_ro_seq = _run_cli(
            ["--read-only", "seq", "save", "-n", "x", "-s", "ATGC", "--file-path", self.seq_path]
        )
        self.assertNotEqual(c_ro_seq, 0)
        self.assertIn("read-only", err_ro_seq.lower())

    def test_theme_tokens_meet_wcag_aaa_contrast(self) -> None:
        css_path = (
            Path(__file__).resolve().parent.parent
            / "src"
            / "biolabcalc"
            / "eln"
            / "web"
            / "static"
            / "theme_tokens.css"
        )
        css_text = css_path.read_text(encoding="utf-8")
        # Parse theme blocks
        blocks = re.findall(r"(:root[^{]*\{[^}]+\}|\[data-theme=[^\]]+\]\s*\{[^}]+\})", css_text)
        self.assertGreaterEqual(len(blocks), 4)

        fg_tokens = ("--ink", "--ink-muted", "--accent", "--danger", "--ok", "--warn", "--readonly-ink")
        for blk in blocks:
            vars_map = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,6})", blk))
            bg = vars_map.get("--bg")
            surf = vars_map.get("--surface")
            self.assertIsNotNone(bg, msg=f"Missing --bg in block: {blk[:40]}")
            self.assertIsNotNone(surf, msg=f"Missing --surface in block: {blk[:40]}")
            for tok in fg_tokens:
                if tok in vars_map:
                    ratio_bg = _contrast_ratio(vars_map[tok], bg)
                    ratio_sf = _contrast_ratio(vars_map[tok], surf)
                    self.assertGreaterEqual(
                        ratio_bg,
                        7.0,
                        msg=f"{tok}={vars_map[tok]} vs --bg={bg} contrast {ratio_bg:.2f} < 7.0 in {blk[:40]}",
                    )
                    self.assertGreaterEqual(
                        ratio_sf,
                        7.0,
                        msg=f"{tok}={vars_map[tok]} vs --surface={surf} contrast {ratio_sf:.2f} < 7.0 in {blk[:40]}",
                    )
            if "--tooltip-bg" in vars_map and "--tooltip-ink" in vars_map:
                ratio_tt = _contrast_ratio(vars_map["--tooltip-ink"], vars_map["--tooltip-bg"])
                self.assertGreaterEqual(ratio_tt, 7.0)


if __name__ == "__main__":
    unittest.main()
