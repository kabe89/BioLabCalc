"""Sprint A5 verification tests: PI governance, honest compliance, SQLite DELETE default & doc sync."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from biolabcalc.cli import main as cli_main
from biolabcalc.lab_users import LabUser, mark_user_left_lab, upsert_user
from biolabcalc.resource_registry import LabResourceRegistry
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord

REPO_ROOT = Path(__file__).resolve().parent.parent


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


class TestSprintA5GovernanceAndDocs(unittest.TestCase):
    def test_resource_registry_default_delete_mode_and_wal_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_wal = os.environ.get("BIOLABCALC_SQLITE_WAL")
            try:
                os.environ.pop("BIOLABCALC_SQLITE_WAL", None)
                db1 = os.path.join(tmp, "del_reg.sqlite3")
                reg1 = LabResourceRegistry(db1)
                c1 = reg1._connect()
                try:
                    jmode = str(c1.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
                    fk = int(c1.execute("PRAGMA foreign_keys;").fetchone()[0])
                    self.assertEqual(jmode, "delete")
                    self.assertEqual(fk, 1)
                finally:
                    c1.close()

                os.environ["BIOLABCALC_SQLITE_WAL"] = "1"
                db2 = os.path.join(tmp, "wal_reg.sqlite3")
                reg2 = LabResourceRegistry(db2)
                c2 = reg2._connect()
                try:
                    jmode2 = str(c2.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
                    self.assertEqual(jmode2, "wal")
                finally:
                    c2.close()
            finally:
                if old_wal is None:
                    os.environ.pop("BIOLABCALC_SQLITE_WAL", None)
                else:
                    os.environ["BIOLABCALC_SQLITE_WAL"] = old_wal

    def test_portable_defaults_anonymize_logs_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("BIOLABCALC_HOME")
            try:
                os.environ["BIOLABCALC_HOME"] = tmp
                code, out, err = _run_cli(["portable"])
                self.assertEqual(code, 0, msg=err)
                self.assertIn("Anonymized Logs:     False", out)
            finally:
                if old_home is None:
                    os.environ.pop("BIOLABCALC_HOME", None)
                else:
                    os.environ["BIOLABCALC_HOME"] = old_home

    def test_pi_summary_capacity_alerts_and_alumni_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inv_path = os.path.join(tmp, "inv.json")
            db_path = os.path.join(tmp, "reg.sqlite3")
            out_md = os.path.join(tmp, "pi_report.md")

            reg = LabResourceRegistry(db_path)
            reg.init_db()
            upsert_user(LabUser(user_id="active_u", full_name="Active Member", initials="AM"), db_path=db_path)
            upsert_user(
                LabUser(user_id="alum_u", full_name="Departed Member", initials="DM", has_left_lab=True),
                db_path=db_path,
            )

            box = FreezerBoxSpec.from_slot_count(
                box_label="Vault Box 1",
                freezer_name="-80°C Cryo Vault",
                slots=81,
                box_id="box_vault_1",
            )
            t1 = TubeRecord.from_dict(
                {
                    "tube_id": "t_active",
                    "sample_name": "Active Buffer",
                    "box_id": "box_vault_1",
                    "box_label": "Vault Box 1",
                    "slot": "A1",
                    "volume": 100.0,
                    "owner_id": "active_u",
                    "is_communal": False,
                }
            )
            t2 = TubeRecord.from_dict(
                {
                    "tube_id": "t_alum_low",
                    "sample_name": "Alumni Aptamer",
                    "box_id": "box_vault_1",
                    "box_label": "Vault Box 1",
                    "slot": "A2",
                    "volume": 5.0,
                    "owner_id": "alum_u",
                    "is_communal": False,
                }
            )
            inv = TubeInventory(boxes=(box,), tubes=(t1, t2))
            inv.to_json(inv_path)

            code, out_json, err = _run_cli(
                ["pi-summary", "--inventory", inv_path, "--db", db_path, "--format", "json"]
            )
            self.assertEqual(code, 0, msg=err)
            data = json.loads(out_json)
            self.assertEqual(data["capacity"]["occupied_slots"], 2)
            self.assertEqual(data["capacity"]["total_slots"], 81)
            self.assertEqual(data["governance"]["alumni_unreassigned_personal_tubes"], 1)
            self.assertIn("alum_u", data["governance"]["alumni_pending_owners"])
            self.assertGreaterEqual(data["alerts_summary"]["low_volume"], 1)
            self.assertTrue(any("user mark-left --user alum_u --yes" in r for r in data["recommendations"]))

            code_md, _, err_md = _run_cli(
                ["pi-summary", "--inventory", inv_path, "--db", db_path, "--format", "markdown", "-o", out_md]
            )
            self.assertEqual(code_md, 0, msg=err_md)
            md_text = Path(out_md).read_text(encoding="utf-8")
            self.assertIn("# BioLabCalc PI Governance & Capacity Summary", md_text)

    def test_docs_and_sync_scripts_reconciled(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("GxP 21 CFR Part 11 Audit Trail", readme)
        self.assertIn("SHA-256 Tamper-Evident Audit Trail", readme)
        self.assertIn("biolabcalc[viz]", readme)
        self.assertIn("PyYAML", readme)
        self.assertNotIn("`numpy`", readme)
        self.assertIn("12-Tab Printable Excel Workbook", readme)
        self.assertIn("biolabcalc pi-summary", readme)
        self.assertIn("biolabcalc user mark-left", readme)

        upd = (REPO_ROOT / "scripts" / "update_readme.py").read_text(encoding="utf-8")
        self.assertNotIn('"0.4.0"', upd)
        self.assertNotIn("543", upd)

        ai_map_path = REPO_ROOT / ".ai_docs" / "CLI_AND_MODULE_MAP.md"
        if ai_map_path.is_file():
            ai_map = ai_map_path.read_text(encoding="utf-8")
            self.assertIn("`pi-summary`", ai_map)
            self.assertIn("biolabcalc.buffer_txt", ai_map)
            self.assertIn("biolabcalc.eln.parsers.biorad_parser", ai_map)
            self.assertIn("DELETE default", ai_map)


if __name__ == "__main__":
    unittest.main()
