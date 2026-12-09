"""Accessibility & Inclusive Design tests for Sprint 9 (WCAG 2.1 AA, Okabe-Ito palette, Excel Onboarding & Gloved-Hand Web UI)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import biolabcalc  # noqa: F401
from biolabcalc.excel_extension import (
    BOX_COLOR_HEX,
    OKABE_ITO_BOX_COLORS,
    _contrast_text_hex,
    _wcag_contrast_ratio,
)
from biolabcalc.tube_inventory import FreezerBoxSpec, TubeRecord

try:
    import openpyxl
    from biolabcalc.excel_extension import (
        generate_box_logging_sheet,
        generate_general_reagents_sheet,
        generate_mass_box_logging_sheets,
    )
except ImportError:
    openpyxl = None


class TestInventoryAccessibility(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_wcag_contrast_all_standard_box_colors_exceed_4_5(self) -> None:
        for name, bg_hex in BOX_COLOR_HEX.items():
            fg = _contrast_text_hex(bg_hex)
            ratio = _wcag_contrast_ratio(bg_hex, fg)
            self.assertGreaterEqual(
                ratio,
                4.5,
                msg=f"Standard color '{name}' ({bg_hex}) with text {fg} got contrast {ratio:.2f} < 4.5",
            )

    def test_wcag_contrast_all_okabe_ito_colors_exceed_4_5(self) -> None:
        self.assertEqual(set(OKABE_ITO_BOX_COLORS.keys()), set(BOX_COLOR_HEX.keys()))
        for name, bg_hex in OKABE_ITO_BOX_COLORS.items():
            fg = _contrast_text_hex(bg_hex)
            ratio = _wcag_contrast_ratio(bg_hex, fg)
            self.assertGreaterEqual(
                ratio,
                4.5,
                msg=f"Okabe-Ito color '{name}' ({bg_hex}) with text {fg} got contrast {ratio:.2f} < 4.5",
            )

    def test_contrast_text_hex_picks_black_on_yellow_white_on_blue(self) -> None:
        self.assertEqual(_contrast_text_hex("F0E442"), "000000")
        self.assertEqual(_contrast_text_hex("0072B2"), "FFFFFF")

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_box_sheet_contains_start_here_quick_guide_tab(self) -> None:
        out = str(self.tmp_path / "box_a11y.xlsx")
        generate_box_logging_sheet(output_path=out, box_label="A11yBox", color_tag="yellow")
        wb = openpyxl.load_workbook(out)
        try:
            self.assertIn("START_HERE_Quick_Guide", wb.sheetnames)
            ws_guide = wb["START_HERE_Quick_Guide"]
            self.assertEqual(ws_guide.freeze_panes, "A5")
            guide_text = " ".join(
                str(ws_guide.cell(row=r, column=c).value or "")
                for r in range(1, ws_guide.max_row + 1)
                for c in range(1, 6)
            )
            self.assertIn("Step 1", guide_text)
            self.assertIn("Step 5", guide_text)
            self.assertIn("10% APS", guide_text)
            self.assertIn("6X DNA Loading Dye", guide_text)
            self.assertIn("10X TBE", guide_text)
        finally:
            wb.close()

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_general_reagents_contains_start_here_tab_and_autofilter(self) -> None:
        out = str(self.tmp_path / "reagents_a11y.xlsx")
        generate_general_reagents_sheet(output_path=out, colorblind_safe=True)
        wb = openpyxl.load_workbook(out)
        try:
            self.assertIn("START_HERE_Quick_Guide", wb.sheetnames)
            ws = wb["General_Reagents_Log"]
            self.assertIsNotNone(ws.auto_filter.ref)
            self.assertEqual(ws.cell(row=4, column=1).font.size, 11)
        finally:
            wb.close()

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_mass_combined_contains_start_here_and_okabe_ito(self) -> None:
        out = str(self.tmp_path / "combined_a11y.xlsx")
        generate_mass_box_logging_sheets(
            box_specs=[FreezerBoxSpec.from_slot_count("CbBox", "-80C", color_tag="blue")],
            output_dir=out,
            mode="combined",
            colorblind_safe=True,
        )
        wb = openpyxl.load_workbook(out)
        try:
            self.assertIn("START_HERE_Quick_Guide", wb.sheetnames)
            log_sheet = [s for s in wb.sheetnames if s.startswith("Log_")][0]
            self.assertEqual(wb[log_sheet].sheet_properties.tabColor.rgb[-6:], OKABE_ITO_BOX_COLORS["blue"])
        finally:
            wb.close()

    @unittest.skipUnless(openpyxl is not None, "openpyxl not installed")
    def test_box_grid_map_explicit_text_badges_and_header_contrast(self) -> None:
        out = str(self.tmp_path / "grid_badges.xlsx")
        generate_box_logging_sheet(
            output_path=out,
            box_label="BadgeBox",
            color_tag="yellow",
            colorblind_safe=True,
            existing_tubes=[
                TubeRecord(tube_id="T1", sample_name="10% APS", is_communal=True, slot="A1"),
            ],
        )
        wb = openpyxl.load_workbook(out)
        try:
            ws_log = wb["Box_Log_Sheet"]
            self.assertIsNotNone(ws_log.auto_filter.ref)
            self.assertEqual(ws_log.cell(row=5, column=1).font.size, 11)
            ws_map = wb["Box_Grid_Map"]
            self.assertEqual(ws_map.freeze_panes, "B5")
            # Yellow Okabe-Ito (#F0E442) must pick dark #000000 header text
            col_hdr_cell = ws_map.cell(row=4, column=2)
            self.assertEqual(col_hdr_cell.font.color.rgb[-6:], "000000")
            formula = str(ws_map.cell(row=5, column=2).value)
            self.assertIn("[EMPTY]", formula)
            self.assertIn("[LOW]", formula)
            self.assertIn("[EXP]", formula)
            self.assertIn("[DEP]", formula)
            self.assertIn("[COM]", formula)
        finally:
            wb.close()

    def test_freezer_grid_js_wcag_roles_and_aria_attributes(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        for token in (
            "setAttribute('role', 'grid')",
            "setAttribute('role', 'row')",
            "setAttribute('role', 'gridcell')",
            "setAttribute('aria-label'",
            "setAttribute('aria-live', 'polite')",
            "setAttribute('aria-pressed'",
            "setAttribute('aria-modal', 'true')",
        ):
            self.assertIn(token, js)

    def test_freezer_grid_js_keyboard_arrow_navigation_and_escape_trap(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        for key_tok in ("ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp", "Escape", "Home", "End"):
            self.assertIn(key_tok, js)

    def test_freezer_grid_js_gloved_touch_targets_and_focus_visible(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        self.assertIn("min-width: 44px; min-height: 44px;", js)
        self.assertIn(":focus-visible", js)

    def test_freezer_grid_js_print_media_freezer_door_stylesheet(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        self.assertIn("@media print", js)
        self.assertIn(".freezer-print-header", js)

    def test_freezer_grid_js_okabe_ito_toggle_and_owner_filter_chips(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        for token in (
            "Communal Only",
            "My Tubes",
            "Alumni / Left Lab",
            "biolabcalc_cb_safe",
            "#0072B2",
            "#009E73",
            "#D55E00",
        ):
            self.assertIn(token, js)

    def test_freezer_grid_js_text_badges_in_wells(self) -> None:
        js = (
            Path(__file__).resolve().parents[1]
            / "src" / "biolabcalc" / "eln" / "web" / "static" / "freezer_grid.js"
        ).read_text(encoding="utf-8")
        for tag in ("'[EXP]'", "'[LOW]'", "'[ALUMNI]'", "'[COM]'"):
            self.assertIn(tag, js)

    def test_relative_luminance_bounds_check(self) -> None:
        self.assertEqual(_wcag_contrast_ratio("FFFFFF", "000000"), 21.0)
        self.assertEqual(_wcag_contrast_ratio("123456", "123456"), 1.0)


if __name__ == "__main__":
    unittest.main()
