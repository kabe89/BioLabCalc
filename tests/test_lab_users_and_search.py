"""Tests for Sprint 6: LabUser SQLite DB, Set-Once Config, Communal/Alumni Handoff, and Unified Smart Search."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import List

import biolabcalc  # noqa: F401 - ensure Windows registry guard runs first
from biolabcalc.cli import main as cli_main
from biolabcalc.lab_report import LabReport
from biolabcalc.lab_search import search_lab_inventory
from biolabcalc.lab_users import (
    LabUser,
    derive_initials,
    get_active_user,
    get_user,
    list_users,
    mark_user_left_lab,
    normalize_user_id,
    resolve_users,
    set_active_user,
    upsert_user,
)
from biolabcalc.resource_registry import LabResourceRegistry, SequenceEntry
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeInventory, TubeRecord

try:
    import openpyxl
    from biolabcalc.excel_extension import (
        batch_import_tubes_from_excel,
        generate_box_logging_sheet,
        generate_general_reagents_sheet,
    )
except ImportError:
    openpyxl = None


def _run_cli_json(argv: List[str]) -> dict:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli_main(argv)
    return json.loads(buf.getvalue())


class TestLabUsersAndSearch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = str(self.tmp_path / "lab_registry.sqlite3")
        self.cfg_path = str(self.tmp_path / "user_config.json")
        self.inv_path = str(self.tmp_path / "tube_inventory.json")

        self._old_user = os.environ.get("BIOLABCALC_USER")
        self._old_cfg = os.environ.get("BIOLABCALC_USER_CONFIG")
        self._old_db = os.environ.get("BIOLABCALC_REGISTRY_DB")
        os.environ.pop("BIOLABCALC_USER", None)
        os.environ["BIOLABCALC_USER_CONFIG"] = self.cfg_path
        os.environ["BIOLABCALC_REGISTRY_DB"] = self.db_path

    def tearDown(self) -> None:
        if self._old_user is None:
            os.environ.pop("BIOLABCALC_USER", None)
        else:
            os.environ["BIOLABCALC_USER"] = self._old_user
        if self._old_cfg is None:
            os.environ.pop("BIOLABCALC_USER_CONFIG", None)
        else:
            os.environ["BIOLABCALC_USER_CONFIG"] = self._old_cfg
        if self._old_db is None:
            os.environ.pop("BIOLABCALC_REGISTRY_DB", None)
        else:
            os.environ["BIOLABCALC_REGISTRY_DB"] = self._old_db
        self._tmp.cleanup()

    def test_lab_user_frozen_immutability_and_slug_initials(self) -> None:
        u = LabUser(user_id="", full_name="Researcher Alpha", role="Graduate Researcher")
        self.assertEqual(u.user_id, "researcher_alpha")
        self.assertEqual(u.initials, "RA")
        self.assertEqual(u.status_label, "Active")
        self.assertEqual(derive_initials("Ada Lovelace"), "AL")
        self.assertEqual(normalize_user_id("Dr. Jane-Doe 2"), "dr_jane_doe_2")
        with self.assertRaises(Exception):
            u.full_name = "Other"  # type: ignore[misc]

    def test_sqlite_lab_users_crud_and_resolve_by_initials(self) -> None:
        alpha = upsert_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA", role="PhD"),
            db_path=self.db_path,
        )
        jane = upsert_user(
            LabUser(user_id="jane_doe", full_name="Jane Doe", initials="JD", role="Postdoc"),
            db_path=self.db_path,
        )
        self.assertEqual(get_user("RA", db_path=self.db_path).user_id, alpha.user_id)
        self.assertEqual(get_user("Jane Doe", db_path=self.db_path).user_id, jane.user_id)
        self.assertEqual(len(resolve_users("RA", db_path=self.db_path)), 1)
        self.assertEqual(len(list_users(db_path=self.db_path)), 2)

    def test_v_users_directory_sqlite_view(self) -> None:
        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        upsert_user(
            LabUser(
                user_id="alice_smith",
                full_name="Alice Smith",
                initials="AS",
                has_left_lab=True,
                left_lab_date="2026-08-15",
            ),
            db_path=self.db_path,
        )
        conn = reg._connect()
        try:
            row = conn.execute("SELECT * FROM v_users_directory WHERE user_id = 'alice_smith'").fetchone()
            self.assertIsNotNone(row)
            self.assertIn("Alumni", row["live_status"])
            self.assertIn("2026-08-15", row["live_status"])
        finally:
            conn.close()

    def test_set_once_config_and_env_override_live_hydration(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA", role="Researcher"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        self.assertTrue(os.path.isfile(self.cfg_path))
        active = get_active_user(db_path=self.db_path, config_path=self.cfg_path)
        self.assertIsNotNone(active)
        self.assertEqual(active.initials, "RA")
        self.assertFalse(active.has_left_lab)

        # Updating SQLite immediately updates live active user hydration without touching JSON
        mark_user_left_lab("researcher_alpha", left_date="2026-11-01", db_path=self.db_path)
        live = get_active_user(db_path=self.db_path, config_path=self.cfg_path)
        self.assertTrue(live.has_left_lab)
        self.assertEqual(live.status_label, "Alumni — Left 2026-11-01")

        # Env var overrides local JSON cleanly
        upsert_user(LabUser(user_id="sam_chen", full_name="Sam Chen", initials="SC"), db_path=self.db_path)
        os.environ["BIOLABCALC_USER"] = "sam_chen"
        env_active = get_active_user(db_path=self.db_path, config_path=self.cfg_path)
        self.assertEqual(env_active.user_id, "sam_chen")

    def test_lab_report_auto_populates_owner_and_live_alumni_status(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA", role="PhD Candidate"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        rep = LabReport(title="SELEX Assay", db_path=self.db_path, config_path=self.cfg_path)
        self.assertEqual(rep.experimenter, "Researcher Alpha")
        self.assertEqual(rep.owner_id, "researcher_alpha")
        self.assertEqual(rep.owner_status, "Active")

        rec = TubeRecord(tube_id="T-9", sample_name="GluK2_R5", sample_type="Aptamer", volume_ul=50.0)
        log_rec = rep.record_tube(rec)
        self.assertEqual(log_rec.owner_id, "researcher_alpha")
        self.assertFalse(log_rec.is_communal)

        md = rep.to_markdown()
        self.assertIn("Researcher Alpha", md)
        self.assertIn("Active", md)
        self.assertIn("Owner / Maker", md)

        data = json.loads(rep.to_json())
        self.assertEqual(data["owner"]["owner_initials"], "RA")

    def test_tube_record_default_communal_for_buffers_vs_aptamers(self) -> None:
        buf = TubeRecord(tube_id="T1", sample_name="10X TBE", sample_type="Buffer")
        apt = TubeRecord(tube_id="T2", sample_name="AptR5", sample_type="Aptamer")
        explicit_personal_buf = TubeRecord(
            tube_id="T3", sample_name="My Tris", sample_type="Buffer", is_communal=False
        )
        self.assertTrue(buf.is_communal)
        self.assertFalse(apt.is_communal)
        self.assertFalse(explicit_personal_buf.is_communal)

    def test_mark_user_left_lab_promotes_communal_and_reassigns_successor_preserving_maker(self) -> None:
        upsert_user(LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"), db_path=self.db_path)
        upsert_user(LabUser(user_id="jane_doe", full_name="Jane Doe", initials="JD"), db_path=self.db_path)

        inv = TubeInventory(
            tubes=(
                TubeRecord(
                    tube_id="T1",
                    sample_name="Aptamer_Lead",
                    sample_type="Aptamer",
                    maker_id="researcher_alpha",
                    owner_id="researcher_alpha",
                    is_communal=False,
                    volume_ul=80.0,
                ),
                TubeRecord(
                    tube_id="T2",
                    sample_name="Janes_Protein",
                    sample_type="Protein",
                    maker_id="jane_doe",
                    owner_id="jane_doe",
                    is_communal=False,
                    volume_ul=100.0,
                ),
            )
        )

        res = mark_user_left_lab(
            "researcher_alpha",
            left_date="2026-12-01",
            auto_make_communal=True,
            successor_user_id="jane_doe",
            inventory=inv,
            db_path=self.db_path,
        )
        self.assertEqual(res["tubes_updated_count"], 1)
        self.assertEqual(res["communal_promoted_count"], 1)
        self.assertEqual(res["reassigned_count"], 1)

        new_inv: TubeInventory = res["inventory"]
        t1 = new_inv.get_tube("T1")
        self.assertEqual(t1.maker_id, "researcher_alpha")  # Immutable maker provenance!
        self.assertEqual(t1.owner_id, "jane_doe")  # New active steward!
        self.assertTrue(t1.is_communal)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_excel_box_sheet_header_maker_once_and_blank_row_inheritance(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        out_xlsx = str(self.tmp_path / "researcher_box.xlsx")
        generate_box_logging_sheet(
            output_path=out_xlsx,
            box_label="Pink Plasmid Box",
            freezer_name="-80°C Cryo 2",
            color_tag="purple",
            registry_db_path=self.db_path,
        )

        wb = openpyxl.load_workbook(out_xlsx)
        try:
            ws = wb["Box_Log_Sheet"]
            self.assertEqual(ws.cell(row=3, column=1).value, "Default Maker / Owner:")
            self.assertEqual(ws.cell(row=3, column=2).value, "researcher_alpha")
            headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
            self.assertIn("Owner / Maker", headers)
            self.assertIn("Communal?", headers)

            # User writes sample name WITHOUT typing Owner/Maker in row 5
            name_col = headers.index("Sample / Reagent Name") + 1
            comm_col = headers.index("Communal?") + 1
            ws.cell(row=5, column=name_col, value="pUC19-GluK2")
            ws.cell(row=5, column=comm_col, value="Yes")
            wb.save(out_xlsx)
        finally:
            wb.close()

        imported = batch_import_tubes_from_excel(out_xlsx, registry_db_path=self.db_path)
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0].maker_id, "researcher_alpha")
        self.assertEqual(imported[0].owner_id, "researcher_alpha")
        self.assertTrue(imported[0].is_communal)

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_excel_general_reagents_default_communal_and_maker_inheritance(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        out_xlsx = str(self.tmp_path / "general_reagents.xlsx")
        generate_general_reagents_sheet(output_path=out_xlsx, registry_db_path=self.db_path)

        wb = openpyxl.load_workbook(out_xlsx)
        try:
            ws = wb["General_Reagents_Log"]
            self.assertEqual(ws.cell(row=3, column=2).value, "researcher_alpha")
            self.assertEqual(ws.cell(row=3, column=4).value, "Yes")
            headers = [ws.cell(row=4, column=c).value for c in range(1, ws.max_column + 1)]
            name_col = headers.index("Reagent Name or Acronym (e.g. APS, EDTA, 10X TBE)") + 1
            ws.cell(row=5, column=name_col, value="10% APS")
            wb.save(out_xlsx)
        finally:
            wb.close()

        imported = batch_import_tubes_from_excel(out_xlsx, registry_db_path=self.db_path)
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0].owner_id, "researcher_alpha")
        self.assertTrue(imported[0].is_communal)

    def test_search_lab_inventory_relevance_scoring_and_filters(self) -> None:
        upsert_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
        )
        upsert_user(
            LabUser(
                user_id="former_member",
                full_name="Former Grad",
                initials="FG",
                has_left_lab=True,
                left_lab_date="2026-01-10",
            ),
            db_path=self.db_path,
        )
        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        reg.seed_common_reagents()
        reg.upsert_sequence(
            SequenceEntry(
                name="GluK2_Lead",
                alt_names=("GK2-Lead",),
                biomolecule_type="Aptamer",
                cycle_number="R5",
                sequence="GGGAGGACGAUGCGG",
                author_name="researcher_alpha",
            )
        )

        inv = TubeInventory(
            boxes=(FreezerBoxSpec(box_id="B1", box_label="AptBox", freezer_name="-80°C 1"),),
            tubes=(
                TubeRecord(
                    tube_id="T_APS",
                    sample_name="10% APS",
                    alt_names=("APS",),
                    sample_type="Reagent",
                    freezer_location="4°C Fridge",
                    box_id="B1",
                    box_label="Reagent Rack",
                    slot="A1",
                    volume_ul=5000.0,
                    maker_id="researcher_alpha",
                    owner_id="researcher_alpha",
                    is_communal=True,
                ),
                TubeRecord(
                    tube_id="T_FG",
                    sample_name="Old Clone X",
                    sample_type="Plasmid",
                    freezer_location="-80°C 1",
                    box_id="B1",
                    box_label="AptBox",
                    slot="B2",
                    volume_ul=0.0,
                    maker_id="former_member",
                    owner_id="former_member",
                    is_communal=False,
                    sequence="AAATTTCCCGGG",
                ),
                TubeRecord(
                    tube_id="T_FG_ACTIVE",
                    sample_name="Alumni In-Stock Stock",
                    sample_type="Protein",
                    freezer_location="-80°C 1",
                    box_id="B1",
                    box_label="AptBox",
                    slot="C3",
                    volume_ul=40.0,
                    maker_id="former_member",
                    owner_id="former_member",
                    is_communal=False,
                ),
            ),
        )

        # Relevance rank: exact match scores highest
        hits_aps = search_lab_inventory(
            "10% APS", inventory=inv, registry=reg, user_db_path=self.db_path
        )
        self.assertGreaterEqual(len(hits_aps), 1)
        self.assertEqual(hits_aps[0]["id"], "T_APS")
        self.assertEqual(hits_aps[0]["score"], 100)

        # Initials filter + left-lab + in-stock
        hits_fg_stock = search_lab_inventory(
            "",
            inventory=inv,
            registry=reg,
            user_db_path=self.db_path,
            owner="FG",
            left_lab_only=True,
            in_stock_only=True,
        )
        self.assertEqual([h["id"] for h in hits_fg_stock], ["T_FG_ACTIVE"])

        # Communal filter excludes Old Clone X & Alumni In-Stock Stock
        hits_comm = search_lab_inventory(
            "APS",
            inventory=inv,
            registry=reg,
            user_db_path=self.db_path,
            communal_only=True,
        )
        self.assertTrue(all(h["is_communal"] for h in hits_comm))

        # Active-owners-only excludes FG's tubes
        hits_active = search_lab_inventory(
            "",
            inventory=inv,
            registry=reg,
            user_db_path=self.db_path,
            active_owners_only=True,
            in_stock_only=True,
        )
        self.assertNotIn("T_FG_ACTIVE", [h["id"] for h in hits_active])

        # Sequence search finds GluK2_Lead in registry
        hits_seq = search_lab_inventory(
            "",
            inventory=inv,
            registry=reg,
            user_db_path=self.db_path,
            seq_query="AGGACGAU",
            cycle_number="R5",
        )
        self.assertEqual([h["name"] for h in hits_seq], ["GluK2_Lead"])

    def test_cli_user_and_search_end_to_end(self) -> None:
        set_me = _run_cli_json(
            [
                "user",
                "set-me",
                "--name",
                "Researcher Alpha",
                "--initials",
                "RA",
                "--role",
                "PhD Candidate",
                "--db",
                self.db_path,
                "--config",
                self.cfg_path,
                "--json",
            ]
        )
        self.assertEqual(set_me["user"]["user_id"], "researcher_alpha")

        who = _run_cli_json(["user", "whoami", "--db", self.db_path, "--config", self.cfg_path, "--json"])
        self.assertEqual(who["user"]["initials"], "RA")

        # Add a tube without specifying --owner -> automatically inherits RA!
        added = _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "My Aptamer R5",
                "--type",
                "Aptamer",
                "--cycle",
                "R5",
                "--seq",
                "GGGAAAUUU",
                "--volume",
                "80",
                "--box-label",
                "MainBox",
                "--create-box",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(added["tubes"][0]["owner_id"], "researcher_alpha")
        self.assertEqual(added["tubes"][0]["maker_id"], "researcher_alpha")
        self.assertFalse(added["tubes"][0]["is_communal"])

        # Add communal reagent
        _run_cli_json(
            [
                "tube",
                "add",
                "--name",
                "10% APS",
                "--type",
                "Reagent",
                "--volume",
                "1000",
                "--box-label",
                "BenchBox",
                "--create-box",
                "--communal",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )

        # Unified search for communal items
        srch_c = _run_cli_json(
            [
                "search",
                "APS",
                "--communal-only",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertGreaterEqual(srch_c["count"], 1)
        self.assertTrue(all(r["is_communal"] for r in srch_c["results"]))

        # Mark Researcher Alpha left lab via CLI & verify alumni + communal promotion!
        left = _run_cli_json(
            [
                "user",
                "mark-left",
                "--user",
                "RA",
                "--date",
                "2026-12-09",
                "--yes",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertTrue(left["user"]["has_left_lab"])
        self.assertEqual(left["communal_promoted_count"], 1)

        srch_left = _run_cli_json(
            [
                "search",
                "--owner",
                "RA",
                "--left-lab-only",
                "--in-stock-only",
                "--inventory",
                self.inv_path,
                "--db",
                self.db_path,
                "--json",
            ]
        )
        self.assertEqual(srch_left["count"], 2)

        users_ls = _run_cli_json(["user", "list", "--alumni-only", "--db", self.db_path, "--json"])
        self.assertEqual(users_ls["count"], 1)
        self.assertEqual(users_ls["users"][0]["user_id"], "researcher_alpha")

    def test_search_personal_only_excludes_communal(self) -> None:
        inv = TubeInventory(
            tubes=(
                TubeRecord(tube_id="P1", sample_name="Personal Sample", sample_type="Aptamer", is_communal=False),
                TubeRecord(tube_id="C1", sample_name="Shared Sample", sample_type="Buffer", is_communal=True),
            )
        )
        hits = search_lab_inventory("Sample", inventory=inv, user_db_path=self.db_path, personal_only=True)
        self.assertEqual([h["id"] for h in hits], ["P1"])

    def test_search_by_maker_after_successor_handoff(self) -> None:
        upsert_user(LabUser(user_id="maker_u", full_name="Maker U", initials="MU"), db_path=self.db_path)
        upsert_user(LabUser(user_id="steward_u", full_name="Steward U", initials="SU"), db_path=self.db_path)
        inv = TubeInventory(
            tubes=(
                TubeRecord(
                    tube_id="T_M",
                    sample_name="Legacy Construct",
                    sample_type="Plasmid",
                    maker_id="maker_u",
                    owner_id="maker_u",
                    is_communal=False,
                ),
            )
        )
        res = mark_user_left_lab(
            "maker_u",
            auto_make_communal=True,
            successor_user_id="steward_u",
            inventory=inv,
            db_path=self.db_path,
        )
        # Active owner is steward_u, original maker is still maker_u!
        by_maker = search_lab_inventory(
            "", inventory=res["inventory"], user_db_path=self.db_path, maker="MU"
        )
        self.assertEqual(len(by_maker), 1)
        self.assertEqual(by_maker[0]["owner_id"], "steward_u")
        self.assertEqual(by_maker[0]["maker_id"], "maker_u")

    def test_search_box_label_and_freezer_excludes_abstract_catalog(self) -> None:
        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        reg.seed_common_reagents()
        inv = TubeInventory(
            tubes=(
                TubeRecord(
                    tube_id="T_B",
                    sample_name="10X TBE",
                    sample_type="Buffer",
                    freezer_location="Shelf 1",
                    box_label="Electrophoresis Rack",
                    slot="A1",
                ),
            )
        )
        hits = search_lab_inventory(
            "TBE", inventory=inv, registry=reg, user_db_path=self.db_path, box_label="Electrophoresis"
        )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["entity_type"], "tube")

    def test_user_list_active_only_excludes_alumni(self) -> None:
        upsert_user(LabUser(user_id="act_u", full_name="Active Person", initials="AP"), db_path=self.db_path)
        upsert_user(
            LabUser(user_id="alu_u", full_name="Alumni Person", initials="LP", has_left_lab=True),
            db_path=self.db_path,
        )
        active = list_users(db_path=self.db_path, active_only=True)
        self.assertEqual([u.user_id for u in active], ["act_u"])
        alumni = list_users(db_path=self.db_path, alumni_only=True)
        self.assertEqual([u.user_id for u in alumni], ["alu_u"])

    def test_box_spec_default_maker_propagates_to_added_tube(self) -> None:
        box = FreezerBoxSpec.from_slot_count(
            box_label="Shared Box",
            freezer_name="-80°C Vault",
            default_maker_id="alice_smith",
            default_communal=True,
        )
        inv = TubeInventory().add_box(box)
        inv = inv.add_tube(TubeRecord(tube_id="TB1", sample_name="SampleX", box_id=box.box_id, slot="A1"))
        t = inv.get_tube("TB1")
        self.assertEqual(t.maker_id, "alice_smith")
        self.assertEqual(t.owner_id, "alice_smith")
        self.assertTrue(t.is_communal)

    def test_get_active_user_returns_none_when_unset(self) -> None:
        empty_cfg = str(self.tmp_path / "missing_config.json")
        self.assertIsNone(get_active_user(db_path=self.db_path, config_path=empty_cfg))

    def test_mark_unknown_user_raises_key_error(self) -> None:
        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        with self.assertRaises(KeyError):
            mark_user_left_lab("nonexistent_person", db_path=self.db_path)

    def test_lab_report_html_includes_owner_status(self) -> None:
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        mark_user_left_lab("researcher_alpha", left_date="2026-10-10", db_path=self.db_path)
        rep = LabReport(title="HTML Status Test", db_path=self.db_path, config_path=self.cfg_path)
        html_doc = rep.to_html()
        self.assertIn("Researcher Alpha", html_doc)
        self.assertIn("Alumni", html_doc)

    def test_lab_report_to_excel_includes_owner_and_communal_columns(self) -> None:
        if openpyxl is None:
            self.skipTest("openpyxl not installed")
        set_active_user(
            LabUser(user_id="researcher_alpha", full_name="Researcher Alpha", initials="RA"),
            db_path=self.db_path,
            config_path=self.cfg_path,
        )
        rep = LabReport(title="Excel Owner Test", db_path=self.db_path, config_path=self.cfg_path)
        rep.record_tube(
            sample_name="10% APS",
            sample_type="Reagent",
            volume_ul=1000.0,
        )
        xlsx_out = str(self.tmp_path / "rep_owner.xlsx")
        rep.to_excel(xlsx_out)
        wb = openpyxl.load_workbook(xlsx_out)
        try:
            ws = wb["Tube_Inventory"]
            headers = [ws.cell(row=3, column=c).value for c in range(1, ws.max_column + 1)]
            self.assertIn("Owner / Maker", headers)
            self.assertIn("Communal?", headers)
            own_c = headers.index("Owner / Maker") + 1
            comm_c = headers.index("Communal?") + 1
            self.assertEqual(ws.cell(row=4, column=own_c).value, "researcher_alpha")
            self.assertEqual(ws.cell(row=4, column=comm_c).value, "Yes")
        finally:
            wb.close()

    def test_search_finds_tubes_for_linked_protein_and_coding_dna_sequences(self) -> None:
        from biolabcalc.resource_registry import ProteinEntry

        reg = LabResourceRegistry(self.db_path)
        reg.init_db()
        reg.upsert_protein(
            ProteinEntry(
                name="T7 RNA Polymerase",
                alt_names=("T7RNAP", "pET-28a-T7RNAP"),
                protein_type="Enzyme",
                sequence="MNTINIAKNDFSDIELAAIPFNTLADHYGERLAREQLALEHESYEMGEARFRKMFERQLK",
                notes="Bacteriophage T7 DNA-dependent RNA polymerase",
            )
        )
        inv = TubeInventory()
        inv = inv.add_box(FreezerBoxSpec.from_slot_count(box_label="Enzymes", freezer_name="-80C", slots=45, box_id="BOX-HALF"))
        inv = inv.add_tube(
            TubeRecord(
                tube_id="TUBE-PROT-SEQ",
                sample_name="Purified Aliquot #7",
                sample_type="Protein",
                box_id="BOX-HALF",
                box_label="Enzymes",
                slot="A1",
                volume_ul=50.0,
                sequence="MNTINIAKNDFSDIELAAIPFNTLADHYGERLAREQLALEHESYEMGEARFRKMFERQLK",
            )
        )
        inv = inv.add_tube(
            TubeRecord(
                tube_id="TUBE-PLASMID-ORF",
                sample_name="Expression Construct Stock",
                sample_type="Plasmid",
                box_id="BOX-HALF",
                box_label="Enzymes",
                slot="A2",
                volume_ul=40.0,
                # Coding DNA translating directly to MNTINIAKNDFSDIEL...
                sequence="ATGAACACGATTAACATCGCTAAGAACGACTTCTCTGACATCGAACTGGCAGCTATCCCGTTCAACACTCTGGCTGACCAT",
            )
        )

        # Unified search for "T7 RNA polymerase" finds both linked tubes + registry protein
        hits = search_lab_inventory(query="T7 RNA polymerase", inventory=inv, registry=reg)
        hit_tube_ids = {h["id"] for h in hits if h["entity_type"] == "tube"}
        self.assertIn("TUBE-PROT-SEQ", hit_tube_ids)
        self.assertIn("TUBE-PLASMID-ORF", hit_tube_ids)

        # TubeInventory.filter_tubes with registry finds both tubes too
        filtered = inv.filter_tubes(query="T7 RNA polymerase", registry=reg)
        self.assertEqual({t.tube_id for t in filtered}, {"TUBE-PROT-SEQ", "TUBE-PLASMID-ORF"})


if __name__ == "__main__":
    unittest.main()
