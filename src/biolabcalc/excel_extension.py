"""Built-in Excel extension for BioLabCalc: generating formatted lab workbooks, live formulas, and batch exports."""

from __future__ import annotations
import io
import json
import os
import re
import mimetypes
from pathlib import Path
from typing import Dict, List, Optional, Any, Sequence, Tuple, Union

if not getattr(mimetypes, "inited", False):
    try:
        mimetypes.init()
    except (PermissionError, OSError):
        mimetypes.inited = True

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.formatting.rule import CellIsRule
except Exception:
    openpyxl = None
    Font = PatternFill = Alignment = Border = Side = None  # type: ignore
    get_column_letter = None  # type: ignore
    DataValidation = None  # type ignore
    CellIsRule = None  # type: ignore

from .molecular_weight import (
    THERMOFISHER_CALC_METHOD,
    calculate_dna_mw,
    calculate_protein_mw,
    calculate_rna_mw,
    resolve_calculation_method,
)
from .transcription import IVTResult, calculate_ivt_yield
from .pcr import PCRResult, calculate_pcr_kinetics, build_master_mix
from .protein import ProteinYieldResult, calculate_extinction_coefficient, quantify_protein_a280
from .primers import PrimerPair, PrimerAnalysis, design_primers
from .spectroscopy import calculate_nucleic_acid_e260
from .seq_utils import reverse_complement
from .resource_registry import (
    COMMON_REAGENT_ACRONYMS,
    LabResourceRegistry,
    ProteinEntry,
    ReagentComponent,
    SequenceEntry,
    _find_acronym_spec,
    _format_components_summary,
    _sanitize_nullable_text,
    get_default_registry_db_path,
    get_effective_reagent_acronyms,
    parse_aliases,
)
from .tube_inventory import (
    VALID_CONCENTRATION_UNITS,
    VALID_PREP_SCALES,
    VALID_SAMPLE_TYPES,
    VALID_TUBE_TYPES,
    VALID_VOLUME_UNITS,
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
    enrich_from_registry,
    parse_reagent_shorthand,
    resolve_box_dimensions,
)

# Typography and Styling Theme
if PatternFill is not None and Font is not None and Border is not None:
    NAVY_HEADER = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    BLUE_SUBHEADER = PatternFill(start_color="2F5597", end_color="2F5597", fill_type="solid")
    ACCENT_FILL = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    INPUT_FILL = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")  # Light yellow for inputs
    CALC_FILL = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")   # Light green for calculated

    WHITE_BOLD_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    TITLE_FONT = Font(name="Calibri", size=16, bold=True, color="1F4E79")
    SECTION_FONT = Font(name="Calibri", size=12, bold=True, color="1F4E79")
    BOLD_FONT = Font(name="Calibri", size=11, bold=True)
    REGULAR_FONT = Font(name="Calibri", size=11)
    NOTE_FONT = Font(name="Calibri", size=9, italic=True, color="595959")

    THIN_BORDER = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )
    HEADER_BORDER = Border(
        left=Side(style="thin", color="BFBFBF"),
        right=Side(style="thin", color="BFBFBF"),
        top=Side(style="medium", color="1F4E79"),
        bottom=Side(style="medium", color="1F4E79"),
    )
    PLASMID_FILL = PatternFill(start_color="FCE7F3", end_color="FCE7F3", fill_type="solid")
    GLYCEROL_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    PROTEIN_FILL = PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid")
    RNA_PRIMER_FILL = PatternFill(start_color="EDE9FE", end_color="EDE9FE", fill_type="solid")
    RESOURCE_FILL = PatternFill(start_color="CCFBF1", end_color="CCFBF1", fill_type="solid")
    LOW_VOL_FILL = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    DEPLETED_FILL = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    EXPIRED_FILL = PatternFill(start_color="FCA5A5", end_color="FCA5A5", fill_type="solid")
    EMPTY_SLOT_FILL = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    CUSTOM_COL_FILL = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
else:
    NAVY_HEADER = BLUE_SUBHEADER = ACCENT_FILL = INPUT_FILL = CALC_FILL = None
    WHITE_BOLD_FONT = TITLE_FONT = SECTION_FONT = BOLD_FONT = REGULAR_FONT = NOTE_FONT = None
    THIN_BORDER = HEADER_BORDER = None
    PLASMID_FILL = GLYCEROL_FILL = PROTEIN_FILL = RNA_PRIMER_FILL = RESOURCE_FILL = None
    LOW_VOL_FILL = DEPLETED_FILL = EXPIRED_FILL = EMPTY_SLOT_FILL = CUSTOM_COL_FILL = None


BOX_COLOR_HEX: Dict[str, str] = {
    "pink": "F472B6",
    "blue": "3B82F6",
    "green": "10B981",
    "yellow": "FBBF24",
    "purple": "A855F7",
    "orange": "F97316",
    "red": "EF4444",
    "teal": "14B8A6",
    "gray": "94A3B8",
    "white": "E2E8F0",
}

OKABE_ITO_BOX_COLORS: Dict[str, str] = {
    "pink": "CC79A7",
    "blue": "0072B2",
    "green": "009E73",
    "yellow": "F0E442",
    "purple": "7E3AF2",
    "orange": "E69F00",
    "red": "D55E00",
    "teal": "56B4E9",
    "gray": "4D4D4D",
    "white": "E2E8F0",
}


def _relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 relative luminance for a 6-digit RGB hex color."""
    cleaned = str(hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        return 0.0
    r = int(cleaned[0:2], 16) / 255.0
    g = int(cleaned[2:4], 16) / 255.0
    b = int(cleaned[4:6], 16) / 255.0

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _wcag_contrast_ratio(hex_a: str, hex_b: str) -> float:
    """Compute WCAG 2.1 contrast ratio between two hex colors (1.0 .. 21.0)."""
    l1 = _relative_luminance(hex_a)
    l2 = _relative_luminance(hex_b)
    bright, dark = (l1, l2) if l1 >= l2 else (l2, l1)
    return (bright + 0.05) / (dark + 0.05)


def _contrast_text_hex(bg_hex: str) -> str:
    """Choose #000000 or #FFFFFF text for >= 4.5:1 WCAG contrast on background `bg_hex`."""
    c_black = _wcag_contrast_ratio(bg_hex, "000000")
    c_white = _wcag_contrast_ratio(bg_hex, "FFFFFF")
    return "000000" if c_black >= c_white else "FFFFFF"


def _build_start_here_tab(wb: Any, colorblind_safe: bool = False) -> Any:
    """Build accessible START_HERE_Quick_Guide onboarding tab with 5 steps + 4 examples."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    if "START_HERE_Quick_Guide" in wb.sheetnames:
        return wb["START_HERE_Quick_Guide"]

    ws = wb.create_sheet(title="START_HERE_Quick_Guide")
    ws.views.sheetView[0].showGridLines = True
    ws.sheet_properties.tabColor = "0072B2" if colorblind_safe else "1F4E79"

    title_f = Font(name="Calibri", size=14, bold=True, color="1F4E79")
    sec_f = Font(name="Calibri", size=12, bold=True, color="0F172A")
    hdr_f = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_f = Font(name="Calibri", size=11, color="0F172A")
    hdr_fill = PatternFill(start_color="0072B2" if colorblind_safe else "1F4E79", end_color="0072B2" if colorblind_safe else "1F4E79", fill_type="solid")
    step_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    thin = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    _set_safe_text(ws.cell(row=1, column=1), "BioLabCalc Freezer & Reagent Inventory — START HERE Quick Guide")
    ws.cell(row=1, column=1).font = title_f
    _set_safe_text(ws.cell(row=2, column=1), "5-Step Workflow (Designed for Benchtop Speed, Shorthand & Screen-Reader Accessibility)")
    ws.cell(row=2, column=1).font = sec_f

    steps = [
        ("Step 1 — Set Maker ONCE", "Enter your name/initials once in Row 3 (Default Maker / Owner) or run `biolabcalc user set-me`."),
        ("Step 2 — Log With Shorthand", "Type '10% APS', '0.5 M EDTA pH 8.0', '6X DNA Loading Dye', or any Sample / Alias."),
        ("Step 3 — Communal Access", "Set Communal? = Yes for shared buffers/dyes/reagents so teammates find them easily."),
        ("Step 4 — Accessible Grid Badges", "Box_Grid_Map shows text tags ([EMPTY], [LOW], [EXP], [DEP], [COM]) alongside colors."),
        ("Step 5 — Auto-Sync Back", "Run `biolabcalc tube import-dir -i <folder>` or upload in ELN Web UI (custom columns auto-saved)."),
    ]
    ws.cell(row=4, column=1, value="Step").fill = hdr_fill
    ws.cell(row=4, column=1).font = hdr_f
    ws.cell(row=4, column=2, value="Action & What BioLabCalc Does Automatically").fill = hdr_fill
    ws.cell(row=4, column=2).font = hdr_f
    for idx, (s_title, s_desc) in enumerate(steps, start=5):
        c1 = ws.cell(row=idx, column=1)
        c2 = ws.cell(row=idx, column=2)
        _set_safe_text(c1, s_title)
        _set_safe_text(c2, s_desc)
        c1.font = Font(name="Calibri", size=11, bold=True, color="0F172A")
        c2.font = body_f
        c1.fill = step_fill
        c2.fill = step_fill
        c1.border = thin
        c2.border = thin

    _set_safe_text(ws.cell(row=11, column=1), "Concrete Examples (Read-Only Reference)")
    ws.cell(row=11, column=1).font = sec_f
    ex_headers = ["Example Entry", "Category", "Volume", "Conc", "Auto-Calculated Result"]
    for ci, eh in enumerate(ex_headers, start=1):
        hc = ws.cell(row=12, column=ci, value=eh)
        hc.fill = hdr_fill
        hc.font = hdr_f
        hc.border = thin
    examples = [
        ("pUC19-GFP", "Plasmid", "50 uL", "350 ng/uL", "17.5 ug total; auto MW from sequence/catalog"),
        ("10% APS", "Reagent", "10 mL", "10 % w/v", "1.0 g Ammonium Persulfate (~0.438 M)"),
        ("6X DNA Loading Dye", "Loading Buffer", "10 mL", "6 X", "60.0 mL 1X working vol; add 2.0 uL / 10 uL sample"),
        ("10X TBE", "Buffer", "2 L", "10 X", "20 L 1X working vol; Buffer_Compositions scales masses"),
    ]
    for ri, ex in enumerate(examples, start=13):
        for ci, val in enumerate(ex, start=1):
            cell = ws.cell(row=ri, column=ci)
            _set_safe_text(cell, val)
            cell.font = body_f
            cell.border = thin
            cell.alignment = Alignment(vertical="center")

    ws.freeze_panes = "A5"
    _autofit_columns(ws, min_width=18, padding=3)
    _configure_print_setup(ws, orientation="landscape", title_rows="1:4", fit_to_width=1, fit_to_height=1)
    return ws


def _configure_print_setup(
    ws: Any,
    orientation: str = "landscape",
    title_rows: Optional[str] = None,
    fit_to_width: int = 1,
    fit_to_height: int = 0,
) -> None:
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = fit_to_width
    ws.page_setup.fitToHeight = fit_to_height
    ws.page_setup.orientation = (
        getattr(ws, "ORIENTATION_LANDSCAPE", "landscape")
        if orientation == "landscape"
        else getattr(ws, "ORIENTATION_PORTRAIT", "portrait")
    )
    ws.page_setup.paperSize = getattr(ws, "PAPERSIZE_LETTER", 1)
    ws.page_margins.left = 0.4
    ws.page_margins.right = 0.4
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    if title_rows:
        ws.print_title_rows = title_rows


_apply_print_setup = _configure_print_setup


def _autofit_columns(ws, min_width=12, padding=3):
    _configure_print_setup(ws)
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val = str(cell.value or "")
            lines = str(val).splitlines()
            val_len = max([len(l) for l in lines], default=0)
            if cell.number_format and "%" in cell.number_format:
                val_len += 3
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[col_letter].width = min(max(min_width, max_len + padding), 50)


def generate_lab_notebook_template(output_path: str) -> str:
    """Create a comprehensive, publication-ready multi-sheet Excel lab notebook template with live formulas."""
    wb = openpyxl.Workbook()
    try:
        return _build_lab_notebook_template(wb, output_path)
    finally:
        wb.close()


def _build_lab_notebook_template(wb: Any, output_path: str) -> str:
    # Sheet 1: IVT Reaction & Stoichiometry
    ws_ivt = wb.active
    ws_ivt.title = "IVT_Stoichiometry"
    ws_ivt.views.sheetView[0].showGridLines = True

    ws_ivt.cell(row=1, column=1, value="In Vitro Transcription (IVT) Stoichiometry & Yield Calculator").font = TITLE_FONT
    ws_ivt.cell(row=2, column=1, value="Interactive reaction worksheet. Enter values in light-yellow cells; green cells compute automatically.").font = NOTE_FONT

    # Input Section
    ws_ivt.cell(row=4, column=1, value="1. Reaction Setup Parameters").font = SECTION_FONT
    headers_setup = ["Parameter", "Value", "Unit", "Description / Notes"]
    for col_idx, h in enumerate(headers_setup, 1):
        c = ws_ivt.cell(row=5, column=col_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    setup_rows = [
        ("Reaction Volume", 20.0, "µL", "Total IVT reaction volume"),
        ("Template DNA Mass", 1000.0, "ng", "Input linearized plasmid or PCR template"),
        ("Template DNA Length", 3500, "bp", "Total base pairs of template plasmid"),
        ("Transcript Length", 1200, "nt", "Length of target synthesized RNA"),
        ("Transcript GC Content", 52.0, "%", "Approximate or exact GC percentage"),
        ("Measured RNA Yield", 45.0, "µg", "Post-purification quantified yield"),
        ("Starting ATP Conc.", 5.0, "mM", "Nucleotide starting concentration"),
        ("Starting CTP Conc.", 5.0, "mM", "Nucleotide starting concentration"),
        ("Starting GTP Conc.", 5.0, "mM", "Nucleotide starting concentration"),
        ("Starting UTP Conc.", 5.0, "mM", "Nucleotide starting concentration"),
    ]

    for idx, (param, val, unit, desc) in enumerate(setup_rows, 6):
        c1 = ws_ivt.cell(row=idx, column=1, value=param)
        c2 = ws_ivt.cell(row=idx, column=2, value=val)
        c3 = ws_ivt.cell(row=idx, column=3, value=unit)
        c4 = ws_ivt.cell(row=idx, column=4, value=desc)
        c1.font = BOLD_FONT
        c2.font = REGULAR_FONT
        c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER

    # Results Section with Formulas
    ws_ivt.cell(row=17, column=1, value="2. Stoichiometry & Yield Metrics (Calculated)").font = SECTION_FONT
    headers_results = ["Metric", "Excel Formula / Value", "Unit", "Significance"]
    for col_idx, h in enumerate(headers_results, 1):
        c = ws_ivt.cell(row=18, column=col_idx, value=h)
        c.fill = BLUE_SUBHEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    results_rows = [
        ("RNA Molecular Weight (approx)", "=B9*321.4+177.98", "g/mol", "Triphosphorylated 5' IVT transcript"),
        ("RNA Synthesized", "=B11", "µg", "Total mass synthesized"),
        ("RNA Amount (pmol)", "=(B20*1000000)/B19", "pmol", "Molar yield of RNA transcripts"),
        ("Total NTPs Initial per Base", "=B6*B12", "nmol", "Total moles available per NTP species"),
        ("Theoretical Max RNA Yield", "=(B22/(B9*0.25))*B19/1000", "µg", "Upper bound yield limited by NTP supply"),
        ("Incorporation Efficiency", "=(B20/B23)*100", "%", "Percent of limiting NTP converted to RNA"),
        ("Pyrophosphate (PPi) Released", "=(B21*(B9-1))/1000", "nmol", "Byproduct; can precipitate Mg2+"),
        ("Transcript Turnover Ratio", "=B21/((B7*1000)/(B8*617.96+36.04))", "RNA / DNA", "RNA copies produced per template"),
    ]

    for idx, (metric, formula, unit, sig) in enumerate(results_rows, 19):
        c1 = ws_ivt.cell(row=idx, column=1, value=metric)
        c2 = ws_ivt.cell(row=idx, column=2, value=formula)
        c3 = ws_ivt.cell(row=idx, column=3, value=unit)
        c4 = ws_ivt.cell(row=idx, column=4, value=sig)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER

    _autofit_columns(ws_ivt)

    # Sheet 2: PCR Optimization & Master Mix
    ws_pcr = wb.create_sheet(title="PCR_Optimization")
    ws_pcr.views.sheetView[0].showGridLines = True

    ws_pcr.cell(row=1, column=1, value="PCR Master Mix Setup & Amplification Stoichiometry").font = TITLE_FONT
    ws_pcr.cell(row=2, column=1, value="Dynamic master mix multiplier table and amplification efficiency calculator.").font = NOTE_FONT

    ws_pcr.cell(row=4, column=1, value="1. Master Mix Formulation").font = SECTION_FONT
    ws_pcr.cell(row=5, column=1, value="Number of Reactions:").font = BOLD_FONT
    c_n = ws_pcr.cell(row=5, column=2, value=12)
    c_n.font = BOLD_FONT
    c_n.fill = INPUT_FILL
    ws_pcr.cell(row=5, column=3, value="Excess Multiplier:").font = BOLD_FONT
    c_ex = ws_pcr.cell(row=5, column=4, value=1.10)
    c_ex.font = BOLD_FONT
    c_ex.fill = INPUT_FILL

    mm_headers = ["Reagent Component", "Stock Conc.", "Final Conc.", "1x Vol (µL)", "Master Mix Total (µL)"]
    for col_idx, h in enumerate(mm_headers, 1):
        c = ws_pcr.cell(row=7, column=col_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    mm_components = [
        ("Nuclease-Free Water", "-", "-", 34.5),
        ("5X PCR Buffer", "5X", "1X", 10.0),
        ("dNTP Mix", "10 mM each", "0.2 mM each", 1.0),
        ("Forward Primer", "10 µM", "0.4 µM", 2.0),
        ("Reverse Primer", "10 µM", "0.4 µM", 2.0),
        ("DNA Polymerase", "2 U/µL", "1 U", 0.5),
        ("Template DNA (add per tube)", "-", "-", 2.0),
    ]

    for idx, (reagent, stock, final_c, vol1) in enumerate(mm_components, 8):
        c1 = ws_pcr.cell(row=idx, column=1, value=reagent)
        c2 = ws_pcr.cell(row=idx, column=2, value=stock)
        c3 = ws_pcr.cell(row=idx, column=3, value=final_c)
        c4 = ws_pcr.cell(row=idx, column=4, value=vol1)
        if idx <= 13:
            form_tot = f"=D{idx}*$B$5*$D$5"
        else:
            form_tot = "Add 2.0 µL to each tube"
        c5 = ws_pcr.cell(row=idx, column=5, value=form_tot)
        c1.font = BOLD_FONT
        c2.font = REGULAR_FONT
        c3.font = REGULAR_FONT
        c4.font = REGULAR_FONT
        c4.alignment = Alignment(horizontal="right")
        c5.font = BOLD_FONT
        if isinstance(form_tot, str) and form_tot.startswith("="): c5.fill = CALC_FILL
        c5.alignment = Alignment(horizontal="right")
        for cell in (c1, c2, c3, c4, c5):
            cell.border = THIN_BORDER

    ws_pcr.cell(row=15, column=1, value="Total Reaction Volume").font = BOLD_FONT
    ws_pcr.cell(row=15, column=4, value="=SUM(D8:D14)").font = BOLD_FONT
    ws_pcr.cell(row=15, column=5, value="=SUM(E8:E13)").font = BOLD_FONT

    # qPCR Efficiency Calculator
    ws_pcr.cell(row=17, column=1, value="2. qPCR Standard Curve Efficiency").font = SECTION_FONT
    ws_pcr.cell(row=18, column=1, value="Slope (Ct vs log10 qty)").font = BOLD_FONT
    c_slope = ws_pcr.cell(row=18, column=2, value=-3.322)
    c_slope.fill = INPUT_FILL
    c_slope.font = BOLD_FONT

    ws_pcr.cell(row=19, column=1, value="Amplification Factor (1+E)").font = BOLD_FONT
    c_amp = ws_pcr.cell(row=19, column=2, value="=10^(-1/B18)")
    c_amp.fill = CALC_FILL
    c_amp.font = BOLD_FONT

    ws_pcr.cell(row=20, column=1, value="Efficiency (%)").font = BOLD_FONT
    c_eff = ws_pcr.cell(row=20, column=2, value="=(B19-1)*100")
    c_eff.fill = CALC_FILL
    c_eff.font = BOLD_FONT

    _autofit_columns(ws_pcr)

    # Sheet 3: Protein Quantification
    ws_prot = wb.create_sheet(title="Protein_Quantification")
    ws_prot.views.sheetView[0].showGridLines = True

    ws_prot.cell(row=1, column=1, value="Protein Quantification & Standard Curve Calculator").font = TITLE_FONT
    ws_prot.cell(row=2, column=1, value="Direct A280 Beer-Lambert calculations and colorimetric assay (BCA/Bradford) interpolation.").font = NOTE_FONT

    # A280 Direct Section
    ws_prot.cell(row=4, column=1, value="1. Direct A280 Method (NanoDrop / UV Spectrophotometer)").font = SECTION_FONT
    a280_headers = ["Parameter", "Input Value", "Unit", "Notes"]
    for col_idx, h in enumerate(a280_headers, 1):
        c = ws_prot.cell(row=5, column=col_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    a280_rows = [
        ("Protein MW", 45000.0, "g/mol (Da)", "From sequence or database"),
        ("Extinction Coeff (ε280)", 43824, "M^-1 cm^-1", "Pace et al. 1995 formula"),
        ("Absorbance at 280 nm", 0.850, "AU", "Pathlength-corrected reading"),
        ("Path Length", 1.0, "cm", "1.0 for cuvette, 0.1 for 1mm NanoDrop"),
        ("Sample Volume", 2.5, "mL", "Total volume of purified stock"),
        ("Dilution Factor", 1.0, "X", "Sample dilution before reading"),
    ]

    for idx, (param, val, unit, note) in enumerate(a280_rows, 6):
        c1 = ws_prot.cell(row=idx, column=1, value=param)
        c2 = ws_prot.cell(row=idx, column=2, value=val)
        c3 = ws_prot.cell(row=idx, column=3, value=unit)
        c4 = ws_prot.cell(row=idx, column=4, value=note)
        c1.font = BOLD_FONT
        c2.font = REGULAR_FONT
        c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER

    # Calculated A280 yields
    ws_prot.cell(row=13, column=1, value="Concentration (mg/mL)").font = BOLD_FONT
    ws_prot.cell(row=13, column=2, value="=(B8*B11)/(B7*B9)*B6").font = BOLD_FONT
    ws_prot.cell(row=13, column=2).fill = CALC_FILL

    ws_prot.cell(row=14, column=1, value="Concentration (µg/mL)").font = BOLD_FONT
    ws_prot.cell(row=14, column=2, value="=B13*1000").font = BOLD_FONT
    ws_prot.cell(row=14, column=2).fill = CALC_FILL

    ws_prot.cell(row=15, column=1, value="Total Yield (mg)").font = BOLD_FONT
    ws_prot.cell(row=15, column=2, value="=B13*B10").font = BOLD_FONT
    ws_prot.cell(row=15, column=2).fill = CALC_FILL

    ws_prot.cell(row=16, column=1, value="Total Yield (ng)").font = BOLD_FONT
    ws_prot.cell(row=16, column=2, value="=B15*1000000").font = BOLD_FONT
    ws_prot.cell(row=16, column=2).fill = CALC_FILL

    for r in range(13, 17):
        for c in range(1, 5):
            ws_prot.cell(row=r, column=c).border = THIN_BORDER

    # Colorimetric BCA / Bradford Standard Curve Section
    ws_prot.cell(row=18, column=1, value="2. Colorimetric Standard Curve (BCA / Bradford)").font = SECTION_FONT
    sc_headers = ["Standard BSA (µg/mL)", "Absorbance (AU)", "Unknown Sample ID", "Sample Abs (AU)", "Calc. Conc. (µg/mL)", "Sample Vol (mL)", "Total Yield (mg)", "Total Yield (ng)"]
    for col_idx, h in enumerate(sc_headers, 1):
        c = ws_prot.cell(row=19, column=col_idx, value=h)
        c.fill = BLUE_SUBHEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    standards = [(0, 0.05), (125, 0.18), (250, 0.32), (500, 0.58), (750, 0.85), (1000, 1.12)]
    samples = [("Elution_Fraction_1", 0.65, 1.5), ("Elution_Fraction_2", 0.42, 2.0), ("Wash_2", 0.08, 5.0)]

    for idx, (std_conc, std_abs) in enumerate(standards, 20):
        c1 = ws_prot.cell(row=idx, column=1, value=std_conc)
        c2 = ws_prot.cell(row=idx, column=2, value=std_abs)
        c1.fill = INPUT_FILL
        c2.fill = INPUT_FILL
        c1.alignment = Alignment(horizontal="right")
        c2.alignment = Alignment(horizontal="right")
        c1.border = THIN_BORDER
        c2.border = THIN_BORDER

    for s_idx, (s_name, s_abs, s_vol) in enumerate(samples, 20):
        c3 = ws_prot.cell(row=s_idx, column=3, value=s_name)
        c4 = ws_prot.cell(row=s_idx, column=4, value=s_abs)
        # Using linear regression: x = (y - intercept) / slope
        # In Excel: SLOPE(known_y, known_x), INTERCEPT(known_y, known_x)
        c5 = ws_prot.cell(row=s_idx, column=5, value=f"=(D{s_idx}-INTERCEPT($B$20:$B$25,$A$20:$A$25))/SLOPE($B$20:$B$25,$A$20:$A$25)")
        c6 = ws_prot.cell(row=s_idx, column=6, value=s_vol)
        c7 = ws_prot.cell(row=s_idx, column=7, value=f"=(E{s_idx}*F{s_idx})/1000")
        c8 = ws_prot.cell(row=s_idx, column=8, value=f"=G{s_idx}*1000000")

        c3.font = BOLD_FONT
        c4.fill = INPUT_FILL
        c4.alignment = Alignment(horizontal="right")
        c5.fill = CALC_FILL
        c5.alignment = Alignment(horizontal="right")
        c6.fill = INPUT_FILL
        c6.alignment = Alignment(horizontal="right")
        c7.fill = CALC_FILL
        c7.alignment = Alignment(horizontal="right")
        c8.fill = CALC_FILL
        c8.alignment = Alignment(horizontal="right")

        for cell in (c3, c4, c5, c6, c7, c8):
            cell.border = THIN_BORDER

    _autofit_columns(ws_prot)

    # Sheet 4: Primer Design Log
    ws_prim = wb.create_sheet(title="Primer_Design_Log")
    ws_prim.views.sheetView[0].showGridLines = True

    ws_prim.cell(row=1, column=1, value="Oligonucleotide Primer Design & Thermodynamic Tracking").font = TITLE_FONT
    ws_prim.cell(row=2, column=1, value="Record and evaluate candidate PCR and sequencing primers.").font = NOTE_FONT

    prim_headers = ["Primer ID", "Target Gene / Region", "Direction", "Sequence (5' -> 3')", "Length (nt)", "Tm (°C)", "GC (%)", "3' GC Clamp", "Dimer Score", "Amplicon (bp)"]
    for col_idx, h in enumerate(prim_headers, 1):
        c = ws_prim.cell(row=4, column=col_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    sample_primers = [
        ("GluK2_Exon1_F", "GluK2 Kainate Receptor", "Forward", "ATGCCGTCCAGGCTGCTGGTC", 21, 62.4, 61.9, "Yes (2)", 1, 485),
        ("GluK2_Exon1_R", "GluK2 Kainate Receptor", "Reverse", "TCACTTGTCGTCGTCATCCTT", 21, 58.7, 47.6, "No (0)", 0, 485),
        ("AMPA_GluA1_F", "AMPA GluA1 Subunit", "Forward", "GCGAACCCCTTTGTGTACAG", 20, 59.8, 55.0, "Yes (1)", 0, 320),
        ("AMPA_GluA1_R", "AMPA GluA1 Subunit", "Reverse", "GGTGGTTTTCCAGCACATCT", 20, 59.2, 50.0, "Yes (1)", 0, 320),
    ]

    for idx, row_data in enumerate(sample_primers, 5):
        for c_idx, val in enumerate(row_data, 1):
            cell = ws_prim.cell(row=idx, column=c_idx, value=val)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c_idx in (5, 6, 7, 9, 10):
                cell.alignment = Alignment(horizontal="right")
            elif c_idx in (1, 2, 3, 8):
                cell.alignment = Alignment(horizontal="center")

    _autofit_columns(ws_prim)


    # Sheet 5: Standardized Solution Prep & NanoDrop Predictor
    ws_sol = wb.create_sheet(title="Solution_Prep_NanoDrop")
    ws_sol.views.sheetView[0].showGridLines = True
    ws_sol.cell(row=1, column=1, value="Standardized Solution Prep & NanoDrop Absorbance Predictor").font = TITLE_FONT
    ws_sol.cell(row=2, column=1, value="Calculates exact required mass, moles, pipetting volumes, and what you should observe at the NanoDrop.").font = NOTE_FONT

    ws_sol.cell(row=4, column=1, value="1. Target Solution Parameters").font = SECTION_FONT
    sol_headers = ["Parameter", "Input Value", "Unit", "Description / Guidance"]
    for c_idx, h in enumerate(sol_headers, 1):
        c = ws_sol.cell(row=5, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    sol_inputs = [
        ("Target Molarity", 4.0, "µM", "Desired final concentration (e.g. 4.0 µM)"),
        ("Target Volume", 500.0, "µL", "Desired final total volume (e.g. 500.0 µL)"),
        ("Biomolecule Type", "ssRNA", "-", "ssRNA (40 µg/mL/AU), dsDNA (50), ssDNA (33)"),
        ("Transcript Length", 36, "nt", "Number of nucleotides or amino acids"),
        ("Molecular Weight", 11883.0, "g/mol (Da)", "Calculated or entered MW"),
        ("Stock Solution Conc.", 500.0, "ng/µL", "Concentration of stock if diluting (optional)"),
    ]
    for idx, (p, v, u, d) in enumerate(sol_inputs, 6):
        c1 = ws_sol.cell(row=idx, column=1, value=p)
        c2 = ws_sol.cell(row=idx, column=2, value=v)
        c3 = ws_sol.cell(row=idx, column=3, value=u)
        c4 = ws_sol.cell(row=idx, column=4, value=d)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    ws_sol.cell(row=13, column=1, value="2. Stoichiometry & Required Quantities").font = SECTION_FONT
    sol_res_headers = ["Metric", "Formula / Calculated Value", "Unit", "Interpretation"]
    for c_idx, h in enumerate(sol_res_headers, 1):
        c = ws_sol.cell(row=14, column=c_idx, value=h)
        c.fill = BLUE_SUBHEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    sol_results = [
        ("Required Amount (Moles)", "=(B6*B7)/1000", "nmol", "Molarity * Volume"),
        ("Required Amount (pmol)", "=B15*1000", "pmol", "Molar quantity in tube"),
        ("Required Mass (µg)", "=(B15*B10)/1000", "µg", "nmol * MW / 1000"),
        ("Required Mass (ng)", "=B17*1000", "ng", "Total nanograms needed"),
        ("Target Concentration", "=B18/B7", "ng/µL", "Direct concentration of solution"),
        ("Stock Volume to Pipette", "=IF(B11>0, B18/B11, 0)", "µL", "Pipette this volume of stock"),
        ("Buffer Volume to Add", "=IF(B11>0, B7-B20, B7)", "µL", "Add buffer up to target volume"),
    ]
    for idx, (m, f_val, u, interp) in enumerate(sol_results, 15):
        c1 = ws_sol.cell(row=idx, column=1, value=m)
        c2 = ws_sol.cell(row=idx, column=2, value=f_val)
        c3 = ws_sol.cell(row=idx, column=3, value=u)
        c4 = ws_sol.cell(row=idx, column=4, value=interp)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    ws_sol.cell(row=23, column=1, value="3. What You Should Get at the NanoDrop").font = SECTION_FONT
    nano_headers = ["NanoDrop Readout", "Expected Value", "Unit", "Standard Bench Range"]
    for c_idx, h in enumerate(nano_headers, 1):
        c = ws_sol.cell(row=24, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    nano_rows = [
        ("Nucleic Acid Concentration", "=B19", "ng/µL", "Should match target concentration within ±5%"),
        ("A260 (10 mm normalized)", "=B19/IF(B8=\"dsDNA\", 50, IF(B8=\"ssDNA\", 33, 40))", "AU", "Normalized absorbance at 260 nm"),
        ("A260 (1 mm physical pedestal)", "=B26*0.1", "AU", "Raw instrument reading on 1 mm pedestal"),
        ("A260 / A280 Ratio", 2.00, "-", "Pure RNA: ~2.00 (Pure dsDNA: ~1.80)"),
        ("A260 / A230 Ratio", 2.10, "-", "Pure sample range: 2.00 to 2.20"),
    ]
    for idx, (r, f_val, u, b_range) in enumerate(nano_rows, 25):
        c1 = ws_sol.cell(row=idx, column=1, value=r)
        c2 = ws_sol.cell(row=idx, column=2, value=f_val)
        c3 = ws_sol.cell(row=idx, column=3, value=u)
        c4 = ws_sol.cell(row=idx, column=4, value=b_range)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        if isinstance(f_val, str) and f_val.startswith("="):
            c2.fill = CALC_FILL
        else:
            c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    _autofit_columns(ws_sol)

    # Sheet 6: Fluorophore Modifications & DOL
    ws_fl = wb.create_sheet(title="Fluorophore_Modifications")
    ws_fl.views.sheetView[0].showGridLines = True
    ws_fl.cell(row=1, column=1, value="Fluorophore Modifications & Degree of Labeling (DOL)").font = TITLE_FONT
    ws_fl.cell(row=2, column=1, value="Spectral properties, mass additions, and DOL efficiency calculator.").font = NOTE_FONT

    fl_headers = ["Dye ID", "Common Name", "Added MW (Da)", "Ex (nm)", "Em (nm)", "ε_max (M^-1 cm^-1)", "CF260", "CF280", "Color / Channel"]
    for c_idx, h in enumerate(fl_headers, 1):
        c = ws_fl.cell(row=4, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    fl_catalog = [
        ("FAM", "6-FAM", 537.5, 495, 520, 75000, 0.30, 0.17, "Green (FITC channel)"),
        ("Cy3", "Cyanine 3", 767.0, 550, 570, 150000, 0.08, 0.05, "Orange-Red (TRITC channel)"),
        ("Cy5", "Cyanine 5", 793.0, 650, 670, 250000, 0.05, 0.05, "Far-Red (Cy5 channel)"),
        ("AF488", "Alexa Fluor 488", 643.4, 495, 519, 73000, 0.30, 0.11, "Bright Green"),
        ("AF647", "Alexa Fluor 647", 1250.0, 650, 665, 270000, 0.03, 0.03, "Far-Red"),
        ("TexasRed", "Texas Red-X", 816.9, 596, 620, 85000, 0.23, 0.18, "Deep Red"),
        ("TAMRA", "TAMRA", 527.5, 557, 583, 65000, 0.32, 0.36, "Rose"),
        ("BHQ-1", "Black Hole Quencher 1", 518.5, 534, 0, 34000, 0.35, 0.25, "Dark Quencher (FAM/TET)"),
    ]
    for idx, row_v in enumerate(fl_catalog, 5):
        for c_idx, v in enumerate(row_v, 1):
            cell = ws_fl.cell(row=idx, column=c_idx, value=v)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
            if c_idx in (3, 4, 5, 6, 7, 8):
                cell.alignment = Alignment(horizontal="right")
            else:
                cell.alignment = Alignment(horizontal="center")

    # DOL Calculator section
    ws_fl.cell(row=15, column=1, value="Degree of Labeling (DOL) Calculator").font = SECTION_FONT
    dol_headers = ["Metric / Parameter", "Value", "Unit", "Guidance"]
    for c_idx, h in enumerate(dol_headers, 1):
        c = ws_fl.cell(row=15, column=c_idx, value=h)
        c.fill = BLUE_SUBHEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    dol_inputs = [
        ("Selected Dye", "FAM", "-", "Choose fluorophore from table above"),
        ("Dye Extinction Coeff (ε_dye)", 75000, "M^-1 cm^-1", "Molar extinction coefficient"),
        ("Dye Correction Factor (CF)", 0.30, "-", "CF260 for oligos, CF280 for proteins"),
        ("Biomolecule Extinction Coeff", 360000, "M^-1 cm^-1", "ε260 (oligo) or ε280 (protein)"),
        ("Absorbance at Dye Max (A_max)", 0.650, "AU", "Peak absorbance of attached dye"),
        ("Absorbance at 260 or 280 nm", 1.250, "AU", "Total absorbance of labeled conjugate"),
        ("Corrected Biomolecule Abs", "=B21-(B20*B18)", "AU", "A_corrected = A_total - (A_max * CF)"),
        ("Biomolecule Conc (µM)", "=(B22/B19)*1000000", "µM", "A_corr / ε_biomol"),
        ("Dye Conc (µM)", "=(B20/B17)*1000000", "µM", "A_max / ε_dye"),
        ("Degree of Labeling (DOL)", "=B24/B23", "moles dye / mol", "Target: ~0.8 to 1.2 for single 5'/3' label"),
    ]
    for idx, (p, v, u, d) in enumerate(dol_inputs, 16):
        c1 = ws_fl.cell(row=idx, column=1, value=p)
        c2 = ws_fl.cell(row=idx, column=2, value=v)
        c3 = ws_fl.cell(row=idx, column=3, value=u)
        c4 = ws_fl.cell(row=idx, column=4, value=d)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        if isinstance(v, str) and v.startswith("="):
            c2.fill = CALC_FILL
        else:
            c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    _autofit_columns(ws_fl)

    # Sheet 7: E. coli Growth & Expression Optimization
    ws_ec = wb.create_sheet(title="Ecoli_Growth_Optimization")
    ws_ec.views.sheetView[0].showGridLines = True
    ws_ec.cell(row=1, column=1, value="E. coli Culture Growth & Expression Optimization").font = TITLE_FONT
    ws_ec.cell(row=2, column=1, value="Inoculation scheduling, doubling times, plasmid yields, and recombinant protein production.").font = NOTE_FONT

    ws_ec.cell(row=4, column=1, value="1. Growth Kinetics & Induction Schedule").font = SECTION_FONT
    ec_inputs = [
        ("Initial Inoculation OD600", 0.05, "AU", "Starting density after dilution"),
        ("Target Induction OD600", 0.65, "AU", "Mid-log phase target (0.6 - 0.8)"),
        ("Culture Medium", "LB", "-", "LB (20 min), 2xYT (18 min), TB (22 min), M9 (50 min)"),
        ("Growth Temperature", 37.0, "°C", "37°C standard, 30°C slow, 18°C cold"),
        ("Doubling Time (td)", 20.0, "min", "Generation time under aeration"),
        ("Culture Volume", 1000.0, "mL", "Total shake flask or bioreactor volume"),
    ]
    for idx, (p, v, u, d) in enumerate(ec_inputs, 5):
        c1 = ws_ec.cell(row=idx, column=1, value=p)
        c2 = ws_ec.cell(row=idx, column=2, value=v)
        c3 = ws_ec.cell(row=idx, column=3, value=u)
        c4 = ws_ec.cell(row=idx, column=4, value=d)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    ws_ec.cell(row=12, column=1, value="2. Growth Outputs (Calculated)").font = SECTION_FONT
    ec_results = [
        ("Required Doublings", "=LOG(B6/B5, 2)", "generations", "Number of cell divisions"),
        ("Time to Induction (Minutes)", "=B13*B9", "minutes", "doublings * doubling time"),
        ("Time to Induction (Hours)", "=B14/60", "hours", "Plan your lab schedule"),
        ("Cell Count at Induction", "=B6*800000000", "cells/mL", "~8.0e8 cells/mL per 1.0 OD600"),
        ("Total Cells in Culture", "=B16*B10", "total cells", "Total biomass in vessel"),
    ]
    for idx, (m, f_val, u, interp) in enumerate(ec_results, 13):
        c1 = ws_ec.cell(row=idx, column=1, value=m)
        c2 = ws_ec.cell(row=idx, column=2, value=f_val)
        c3 = ws_ec.cell(row=idx, column=3, value=u)
        c4 = ws_ec.cell(row=idx, column=4, value=interp)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    ws_ec.cell(row=19, column=1, value="3. Plasmid & Protein Yield Projections").font = SECTION_FONT
    ec_proj = [
        ("Plasmid Copy Number (pUC)", 600, "copies/cell", "High-copy pUC vector (~500-700)"),
        ("Plasmid Size", 3000, "bp", "Double-stranded plasmid length"),
        ("Theoretical Plasmid Yield", "=(B17*B20*(B21*617.96+36.04))/(6.02214e23)*1e6", "µg", "Max theoretical DNA yield"),
        ("Typical Column Kit Recovery", "=B22*0.55", "µg", "~50-60% typical silica recovery"),
        ("Target Protein MW", 45000, "Da", "Recombinant protein molecular weight"),
        ("Expression Level (% of total)", 15.0, "%", "Typical T7 / BL21(DE3) expression (10-25%)"),
        ("Recombinant Protein Yield", "=(B10*B6*0.150)*(B25/100)", "mg", "Estimated total expressed protein"),
        ("Recombinant Protein (nmol)", "=(B26*1000/B24)*1000", "nmol", "Molar quantity of protein"),
    ]
    for idx, (p, v, u, d) in enumerate(ec_proj, 20):
        c1 = ws_ec.cell(row=idx, column=1, value=p)
        c2 = ws_ec.cell(row=idx, column=2, value=v)
        c3 = ws_ec.cell(row=idx, column=3, value=u)
        c4 = ws_ec.cell(row=idx, column=4, value=d)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        if isinstance(v, str) and v.startswith("="):
            c2.fill = CALC_FILL
        else:
            c2.fill = INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4): cell.border = THIN_BORDER

    _autofit_columns(ws_ec)

    # Sheet 8: Dose-Response 4PL Calculator
    ws_dr = wb.create_sheet(title="Dose_Response_4PL")
    ws_dr.views.sheetView[0].showGridLines = True
    ws_dr.cell(row=1, column=1, value="4PL Dose-Response & ELISA Interpolation").font = TITLE_FONT
    ws_dr.cell(row=2, column=1, value="Four-parameter logistic curve parameters and inverse concentration estimation.").font = NOTE_FONT
    dr_rows = [
        ("Bottom Asymptote (A)", 0.05, "Signal/OD", "Min plateau response"),
        ("Top Asymptote (D)", 2.80, "Signal/OD", "Max plateau response"),
        ("IC50 / EC50 (C)", 25.0, "ng/mL or nM", "Half-maximal midpoint concentration"),
        ("Hill Slope (B)", 1.15, "-", "Slope steepness factor"),
        ("Observed Signal (Y)", 1.425, "Signal/OD", "Unknown sample measurement"),
        ("Sample Dilution Factor", 5.0, "X", "Pre-assay dilution multiplier"),
        ("Raw Interpolated Conc", "=B6*POWER(MAX(0.0001,((B5-B4)/MAX(0.0001,B8-B4))-1),1/B7)", "ng/mL", "4PL inverse solve"),
        ("Corrected Sample Conc", "=B10*B9", "ng/mL", "Adjusted for dilution factor"),
    ]
    for idx, (m, v, u, n_txt) in enumerate(dr_rows, 4):
        c1, c2, c3, c4 = ws_dr.cell(row=idx, column=1, value=m), ws_dr.cell(row=idx, column=2, value=v), ws_dr.cell(row=idx, column=3, value=u), ws_dr.cell(row=idx, column=4, value=n_txt)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL if (isinstance(v, str) and v.startswith("=")) else INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER
    _configure_print_setup(ws_dr)
    _autofit_columns(ws_dr)

    # Sheet 9: Enzyme Kinetics (Michaelis-Menten & Cheng-Prusoff)
    ws_ek = wb.create_sheet(title="Enzyme_Kinetics")
    ws_ek.views.sheetView[0].showGridLines = True
    ws_ek.cell(row=1, column=1, value="Enzyme Kinetics & Cheng-Prusoff Ki Worksheet").font = TITLE_FONT
    ek_rows = [
        ("Vmax", 120.0, "uM/min", "Maximum enzymatic velocity"),
        ("Km", 15.0, "uM", "Michaelis constant"),
        ("Substrate [S]", 30.0, "uM", "Assay substrate concentration"),
        ("Enzyme [E]", 0.05, "uM", "Total active enzyme concentration"),
        ("Observed IC50", 0.30, "uM", "Inhibitor IC50 at [S]"),
        ("Predicted Rate v([S])", "=(B4*B6)/(B5+B6)", "uM/min", "Michaelis-Menten rate"),
        ("kcat", "=B4/B7", "min^-1", "Turnover number (Vmax / [E])"),
        ("Cheng-Prusoff Ki", "=B8/(1+(B6/B5))", "uM", "Competitive inhibitor constant Ki"),
        ("[E] / Ki Tight-Binding Ratio", "=B7/B11", "-", "Flag Morrison tight-binding if > 0.1"),
    ]
    for idx, (m, v, u, n_txt) in enumerate(ek_rows, 4):
        c1, c2, c3, c4 = ws_ek.cell(row=idx, column=1, value=m), ws_ek.cell(row=idx, column=2, value=v), ws_ek.cell(row=idx, column=3, value=u), ws_ek.cell(row=idx, column=4, value=n_txt)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL if (isinstance(v, str) and v.startswith("=")) else INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER
    _configure_print_setup(ws_ek)
    _autofit_columns(ws_ek)

    # Sheet 10: qPCR Livak ddCt Quantification
    ws_qp = wb.create_sheet(title="qPCR_ddCt")
    ws_qp.views.sheetView[0].showGridLines = True
    ws_qp.cell(row=1, column=1, value="MIQE qPCR Relative Expression (2^-ddCt)").font = TITLE_FONT
    qp_rows = [
        ("Control Target Mean Ct", 24.5, "cycles", "Untreated target gene Ct"),
        ("Control Reference Mean Ct", 18.2, "cycles", "Untreated housekeeping gene Ct"),
        ("Treatment Target Mean Ct", 21.1, "cycles", "Treated target gene Ct"),
        ("Treatment Reference Mean Ct", 18.3, "cycles", "Treated housekeeping gene Ct"),
        ("Control Delta Ct", "=B4-B5", "cycles", "Target Ct - Ref Ct"),
        ("Treatment Delta Ct", "=B6-B7", "cycles", "Target Ct - Ref Ct"),
        ("Delta-Delta Ct (ddCt)", "=B9-B8", "cycles", "Treatment dCt - Control dCt"),
        ("Relative Fold Change (2^-ddCt)", "=POWER(2, -B10)", "fold", "Fold change vs control"),
        ("Log2 Fold Change", "=-B10", "log2", "Positive indicates upregulation"),
    ]
    for idx, (m, v, u, n_txt) in enumerate(qp_rows, 4):
        c1, c2, c3, c4 = ws_qp.cell(row=idx, column=1, value=m), ws_qp.cell(row=idx, column=2, value=v), ws_qp.cell(row=idx, column=3, value=u), ws_qp.cell(row=idx, column=4, value=n_txt)
        c1.font = BOLD_FONT
        c2.font = BOLD_FONT
        c2.fill = CALC_FILL if (isinstance(v, str) and v.startswith("=")) else INPUT_FILL
        c2.alignment = Alignment(horizontal="right")
        c3.font = REGULAR_FONT
        c4.font = NOTE_FONT
        for cell in (c1, c2, c3, c4):
            cell.border = THIN_BORDER
    _configure_print_setup(ws_qp)
    _autofit_columns(ws_qp)

    # Sheet 11: NGS Library Molarity & Pooling
    ws_ngs = wb.create_sheet(title="NGS_Pooling")
    ws_ngs.views.sheetView[0].showGridLines = True
    ws_ngs.cell(row=1, column=1, value="NGS Library Molarity & Multiplex Pooling Calculator").font = TITLE_FONT
    ngs_headers = ["Library ID", "Qubit (ng/uL)", "Avg Size (bp)", "Molarity (nM)", "Target Pool (nM)", "Pool Vol (uL)", "Library Vol (uL)"]
    for c_idx, h in enumerate(ngs_headers, 1):
        c = ws_ngs.cell(row=3, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER
    ngs_samples = [
        ("Sample_01", 12.5, 420, 4.0, 20.0),
        ("Sample_02", 8.4, 380, 4.0, 20.0),
        ("Sample_03", 19.2, 460, 4.0, 20.0),
    ]
    for idx, (sid, ng_ul, bp, t_nm, p_vol) in enumerate(ngs_samples, 4):
        row_vals = [
            sid, ng_ul, bp,
            f"=(B{idx}*1000000)/(660*C{idx})",
            t_nm, p_vol,
            f"=(E{idx}*F{idx})/D{idx}",
        ]
        for c_idx, val in enumerate(row_vals, 1):
            c = ws_ngs.cell(row=idx, column=c_idx, value=val)
            c.font = BOLD_FONT if c_idx in (4, 7) else REGULAR_FONT
            if c_idx in (4, 7):
                c.fill = CALC_FILL
            elif c_idx in (2, 3, 5, 6):
                c.fill = INPUT_FILL
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="right" if c_idx >= 2 else "left")
    _configure_print_setup(ws_ngs)
    _autofit_columns(ws_ngs)

    # Sheet 12: Tube & Freezer Box Inventory Quick Log
    ws_inv = wb.create_sheet(title="Tube_Freezer_Inventory")
    ws_inv.views.sheetView[0].showGridLines = True
    ws_inv.cell(row=1, column=1, value="Tube, Freezer Box & General Reagent Quick Inventory").font = TITLE_FONT
    ws_inv.cell(row=2, column=1, value="Log tubes, plasmids, aptamers, or reagents (e.g. '10% APS', '6X DNA Loading Dye'). Add extra columns to the right as needed.").font = NOTE_FONT
    inv_headers = [
        "Slot / Bottle", "Tube ID", "Status", "Sample Type", "Sample / Reagent Name",
        "Alt Names (| separated)", "Cycle / Round #", "Volume", "Vol Unit", "Conc",
        "Conc Unit", "Optional Inline Sequence", "Buffer / Composition", "pH",
        "Box Label", "Box Color", "Freezer / Location", "Custom Field 1 (Rename Me)",
    ]
    for c_idx, h in enumerate(inv_headers, 1):
        c = ws_inv.cell(row=4, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER
    sample_inv_rows = [
        ("A1", "T-001", "Active", "Plasmid", "pUC19", "pUC19_wt", "", 50.0, "uL", 500.0, "ng/uL", "", "TE pH 8.0", 8.0, "Plasmid Box", "pink", "Freezer 2", ""),
        ("A2", "T-002", "Active", "Reagent", "10% APS", "Ammonium Persulfate", "", 10.0, "mL", 10.0, "% w/v", "", "H2O", "", "Gel Reagents", "blue", "4C Fridge", ""),
    ]
    for r_idx, row_vals in enumerate(sample_inv_rows, 5):
        for c_idx, val in enumerate(row_vals, 1):
            cell = ws_inv.cell(row=r_idx, column=c_idx)
            if isinstance(val, (int, float)):
                cell.value = val
            else:
                _set_safe_text(cell, val)
            cell.font = REGULAR_FONT
            cell.border = THIN_BORDER
    _configure_print_setup(ws_inv)
    _autofit_columns(ws_inv)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)
    return output_path


def export_analysis_to_excel(
    output_path: str,
    ivt_results: Optional[List[IVTResult]] = None,
    pcr_results: Optional[List[PCRResult]] = None,
    protein_results: Optional[List[ProteinYieldResult]] = None,
    primer_pairs: Optional[List[PrimerPair]] = None,
) -> str:
    """Export live calculation results from Python objects directly into a styled multi-tab Excel workbook."""
    wb = openpyxl.Workbook()
    try:
        return _build_analysis_excel(wb, output_path, ivt_results, pcr_results, protein_results, primer_pairs)
    finally:
        wb.close()


def _build_analysis_excel(
    wb: Any,
    output_path: str,
    ivt_results: Optional[List[IVTResult]] = None,
    pcr_results: Optional[List[PCRResult]] = None,
    protein_results: Optional[List[ProteinYieldResult]] = None,
    primer_pairs: Optional[List[PrimerPair]] = None,
) -> str:
    # Remove default sheet
    default_sheet = wb.active

    if ivt_results:
        ws = wb.create_sheet(title="IVT_Results")
        ws.views.sheetView[0].showGridLines = True
        ws.cell(row=1, column=1, value="In Vitro Transcription Analysis Results").font = TITLE_FONT
        headers = ["Length (nt)", "MW (g/mol)", "Rxn Vol (µL)", "Yield (µg)", "Yield (pmol)", "Theo. Max (µg)", "Limiting NTP", "Efficiency (%)", "PPi Released (µg)", "Turnover"]
        for c_idx, h in enumerate(headers, 1):
            c = ws.cell(row=3, column=c_idx, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT
            c.alignment = Alignment(horizontal="center")
            c.border = HEADER_BORDER
        for r_idx, res in enumerate(ivt_results, 4):
            vals = [
                res.rna_length, res.rna_mw, res.reaction_volume_ul, res.rna_yield_ug,
                res.rna_yield_pmol, res.theoretical_max_yield_ug, res.limiting_ntp,
                res.overall_efficiency_percent, res.pyrophosphate_released_ug,
                res.transcript_turnover_ratio or "-"
            ]
            for c_idx, val in enumerate(vals, 1):
                c = ws.cell(row=r_idx, column=c_idx, value=val)
                c.font = REGULAR_FONT
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "center")
        _autofit_columns(ws)

    if pcr_results:
        ws = wb.create_sheet(title="PCR_Results")
        ws.views.sheetView[0].showGridLines = True
        ws.cell(row=1, column=1, value="PCR Amplification & Stoichiometry Results").font = TITLE_FONT
        headers = ["Amplicon (bp)", "Amplicon MW", "Template (ng)", "Cycles", "Yield (ng)", "Yield (pmol)", "Efficiency (%)", "Limiting dNTP", "Exhaustion Cycle", "Theo. Max (µg)"]
        for c_idx, h in enumerate(headers, 1):
            c = ws.cell(row=3, column=c_idx, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT
            c.alignment = Alignment(horizontal="center")
            c.border = HEADER_BORDER
        for r_idx, res in enumerate(pcr_results, 4):
            vals = [
                res.amplicon_length_bp, res.amplicon_mw, res.template_initial_ng, res.cycles_run,
                res.amplicon_yield_ng, res.amplicon_yield_pmol, res.efficiency_percent,
                res.limiting_dntp, res.dntp_exhaustion_cycle or "No plateau", res.theoretical_max_amplicon_ug
            ]
            for c_idx, val in enumerate(vals, 1):
                c = ws.cell(row=r_idx, column=c_idx, value=val)
                c.font = REGULAR_FONT
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "center")
        _autofit_columns(ws)

    if protein_results:
        ws = wb.create_sheet(title="Protein_Results")
        ws.views.sheetView[0].showGridLines = True
        ws.cell(row=1, column=1, value="Protein Quantification Results").font = TITLE_FONT
        headers = ["Sample Name", "Conc (mg/mL)", "Conc (µg/mL)", "Molarity (µM)", "Volume (mL)", "Total Yield (mg)", "Total Yield (µg)", "Total Yield (ng)"]
        for c_idx, h in enumerate(headers, 1):
            c = ws.cell(row=3, column=c_idx, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT
            c.alignment = Alignment(horizontal="center")
            c.border = HEADER_BORDER
        for r_idx, res in enumerate(protein_results, 4):
            vals = [
                res.sample_name, res.concentration_mg_ml, res.concentration_ug_ml,
                res.molarity_um, res.volume_ml, res.total_yield_mg, res.total_yield_ug, res.total_yield_ng
            ]
            for c_idx, val in enumerate(vals, 1):
                c = ws.cell(row=r_idx, column=c_idx, value=val)
                c.font = REGULAR_FONT
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "left")
        _autofit_columns(ws)

    if primer_pairs:
        ws = wb.create_sheet(title="Designed_Primers")
        ws.views.sheetView[0].showGridLines = True
        ws.cell(row=1, column=1, value="Automated Primer Design Results").font = TITLE_FONT
        headers = ["Rank", "Amplicon (bp)", "ΔTm (°C)", "Fwd Primer (5'->3')", "Fwd Tm (°C)", "Fwd GC%", "Fwd Clamp", "Rev Primer (5'->3')", "Rev Tm (°C)", "Rev GC%", "Rev Clamp", "Score"]
        for c_idx, h in enumerate(headers, 1):
            c = ws.cell(row=3, column=c_idx, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT
            c.alignment = Alignment(horizontal="center")
            c.border = HEADER_BORDER
        for r_idx, p in enumerate(primer_pairs, 4):
            vals = [
                r_idx - 3, p.amplicon_length_bp, p.tm_difference,
                p.forward_primer.sequence, p.forward_primer.tm_celsius, p.forward_primer.gc_percent, "Yes" if p.forward_primer.has_gc_clamp else "No",
                p.reverse_primer.sequence, p.reverse_primer.tm_celsius, p.reverse_primer.gc_percent, "Yes" if p.reverse_primer.has_gc_clamp else "No",
                p.pair_quality_score
            ]
            for c_idx, val in enumerate(vals, 1):
                c = ws.cell(row=r_idx, column=c_idx, value=val)
                c.font = REGULAR_FONT
                c.border = THIN_BORDER
                c.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "center")
        _autofit_columns(ws)

    # Remove the initial blank sheet if other sheets were created
    if len(wb.sheetnames) > 1 and default_sheet in wb.worksheets:
        wb.remove(default_sheet)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)
    return output_path


def batch_process_excel(input_path: str, output_path: str) -> str:
    """Read a batch table of sequences from an input Excel file, calculate properties, and write an annotated output workbook."""
    in_wb = openpyxl.load_workbook(input_path)
    out_wb = None
    try:
        out_wb = openpyxl.Workbook()
        return _run_batch_process_excel(in_wb, out_wb, output_path)
    finally:
        in_wb.close()
        if out_wb is not None:
            out_wb.close()


def _run_batch_process_excel(in_wb: Any, out_wb: Any, output_path: str) -> str:
    in_ws = in_wb.active
    out_ws = out_wb.active
    out_ws.title = "Batch_Analysis_Results"
    out_ws.views.sheetView[0].showGridLines = True

    out_ws.cell(row=1, column=1, value="BioLabCalc Batch Sequence Analysis").font = TITLE_FONT
    headers = ["Row", "Identifier", "Type", "Sequence", "Length", "MW (Da)", "GC (%)", "Extinction Coeff", "100 ng Moles (pmol)"]
    for c_idx, h in enumerate(headers, 1):
        c = out_ws.cell(row=3, column=c_idx, value=h)
        c.fill = NAVY_HEADER
        c.font = WHITE_BOLD_FONT
        c.alignment = Alignment(horizontal="center")
        c.border = HEADER_BORDER

    # Scan rows starting from row 2
    row_count = 0
    for r_idx in range(2, in_ws.max_row + 1):
        row_cells = [in_ws.cell(row=r_idx, column=c).value for c in range(1, min(6, in_ws.max_column + 1))]
        if not any(row_cells):
            continue

        seq_id = str(row_cells[0] or f"Seq_{r_idx-1}").strip()
        raw_seq = str(row_cells[1] or "").strip()
        seq_type = str(row_cells[2] or "DNA").strip().lower() if len(row_cells) > 2 else "dna"

        if not raw_seq:
            continue

        row_count += 1
        out_r = 3 + row_count

        try:
            if "rna" in seq_type:
                mw_obj = calculate_rna_mw(raw_seq)
                e_val = calculate_nucleic_acid_e260(raw_seq, seq_type="rna")
                e_coeff = f"{e_val} M^-1 cm^-1"
                st = "RNA"
            elif "prot" in seq_type or "aa" in seq_type:
                mw_obj = calculate_protein_mw(raw_seq)
                c_obj = calculate_extinction_coefficient(raw_seq)
                e_coeff = f"{c_obj.extinction_coeff_m_cm} M^-1 cm^-1"
                st = "Protein"
            elif "dsdna" in seq_type or "plasmid" in seq_type:
                is_plasmid = "plasmid" in seq_type
                mw_obj = calculate_dna_mw(raw_seq, double_stranded=True, circular=is_plasmid)
                e_sense = calculate_nucleic_acid_e260(raw_seq, seq_type="dna")
                comp_seq = reverse_complement(raw_seq, seq_type="dna")
                e_comp = calculate_nucleic_acid_e260(comp_seq, seq_type="dna")
                e_val = int(round(0.80 * (e_sense + e_comp)))
                e_coeff = f"{e_val} M^-1 cm^-1"
                st = "Plasmid" if is_plasmid else "dsDNA"
            else:
                mw_obj = calculate_dna_mw(raw_seq, double_stranded=False)
                e_val = calculate_nucleic_acid_e260(raw_seq, seq_type="dna")
                e_coeff = f"{e_val} M^-1 cm^-1"
                st = "ssDNA"

            pmol_100ng = round((100.0 * 1e-9 / mw_obj.average_mw) * 1e12, 2) if mw_obj.average_mw > 0 else 0.0

            vals = [
                row_count, seq_id, st, mw_obj.sequence, mw_obj.length,
                mw_obj.average_mw, mw_obj.gc_content, e_coeff, pmol_100ng
            ]
        except Exception as e:
            vals = [row_count, seq_id, seq_type, raw_seq, 0, 0, 0, f"Error: {e}", 0]

        for c_idx, val in enumerate(vals, 1):
            c = out_ws.cell(row=out_r, column=c_idx, value=val)
            c.font = REGULAR_FONT
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "left")

    _autofit_columns(out_ws)
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    out_wb.save(output_path)
    return output_path


# ===========================================================================
# Sprint 2: Tube, Freezer Box & General Reagents Excel Engine
# ===========================================================================

def _require_openpyxl() -> None:
    if openpyxl is None:
        raise ImportError(
            "Excel tube/box logging requires 'openpyxl'. Install with: pip install 'biolabcalc[excel]'"
        )


def _set_safe_text(cell: Any, value: Any) -> None:
    """Write text safely as explicit string type so '-80C', '+Kan50', or '=...' never trigger formulas."""
    if value is None:
        cell.value = ""
        return
    txt = str(value)
    if txt == "":
        cell.value = ""
        return
    cell.value = txt
    cell.data_type = "s"


def _safe_sheet_name(raw: str, used: Optional[set] = None) -> str:
    cleaned = re.sub(r"[\\/*?:\[\]]+", "_", str(raw or "Sheet")).strip() or "Sheet"
    base = cleaned[:31]
    if used is None:
        return base
    cand = base
    idx = 2
    while cand in used:
        suffix = f"_{idx}"
        cand = base[: 31 - len(suffix)] + suffix
        idx += 1
    used.add(cand)
    return cand


def _build_hidden_dropdown_sheet(wb: Any) -> Dict[str, str]:
    """Create hidden _Dropdown_Lists sheet avoiding Excel's 255-char inline DataValidation limit."""
    from openpyxl.styles import Alignment, Font

    ws = wb.create_sheet(title="_Dropdown_Lists")
    ws.sheet_state = "hidden"
    lists: Dict[str, Tuple[str, Sequence[str]]] = {
        "Sample_Types": ("Sample_Types", VALID_SAMPLE_TYPES),
        "Conc_Units": ("Conc_Units", VALID_CONCENTRATION_UNITS),
        "Volume_Units": ("Volume_Units", VALID_VOLUME_UNITS),
        "Tube_Types": ("Tube_Types", tuple(t for t in VALID_TUBE_TYPES if t)),
        "Prep_Scales": ("Prep_Scales", tuple(p for p in VALID_PREP_SCALES if p)),
        "Statuses": ("Statuses", ("Active", "Low Vol", "Depleted", "Expired", "Empty")),
        "Yes_No": ("Yes_No", ("Yes", "No")),
        "Storage_Locations": (
            "Storage_Locations",
            (
                "Freezer -80C",
                "Freezer -20C",
                "4C Fridge",
                "Bench / RT",
                "Chemical Cabinet",
                "Flammables Cabinet",
            ),
        ),
    }
    ranges: Dict[str, str] = {}
    for col_idx, (key, (header, items)) in enumerate(lists.items(), start=1):
        col_letter = get_column_letter(col_idx)
        hdr = ws.cell(row=1, column=col_idx, value=header)
        hdr.font = Font(name="Calibri", size=11, bold=True)
        hdr.alignment = Alignment(horizontal="center")
        for r_offset, item in enumerate(items, start=2):
            c = ws.cell(row=r_offset, column=col_idx)
            _set_safe_text(c, item)
        end_row = max(2, 1 + len(items))
        ranges[key] = f"'_Dropdown_Lists'!${col_letter}$2:${col_letter}${end_row}"
    return ranges


def _build_hidden_meta_sheet(wb: Any, meta: Dict[str, Any]) -> None:
    """Create hidden _BioLabCalc_Meta sheet storing round-trip box and schema metadata."""
    ws = wb.create_sheet(title="_BioLabCalc_Meta")
    ws.sheet_state = "hidden"
    ws.cell(row=1, column=1, value="Key")
    ws.cell(row=1, column=2, value="Value")
    for r_idx, (k, v) in enumerate(meta.items(), start=2):
        _set_safe_text(ws.cell(row=r_idx, column=1), str(k))
        if isinstance(v, bool):
            _set_safe_text(ws.cell(row=r_idx, column=2), "true" if v else "false")
        elif isinstance(v, (int, float)):
            ws.cell(row=r_idx, column=2, value=v)
        else:
            _set_safe_text(ws.cell(row=r_idx, column=2), "" if v is None else str(v))


def _resolve_registry_db_path(registry_db_path: Optional[str] = None) -> Optional[str]:
    """Return explicit registry DB path, or the default local SQLite path when it exists."""
    if registry_db_path:
        return registry_db_path
    try:
        default_path = get_default_registry_db_path()
        if "\n" not in default_path and len(default_path) < 255 and Path(default_path).is_file():
            return default_path
    except OSError:
        pass
    return None


def _build_catalog_lookup_formula(
    cat_sheet: str,
    cat_end: int,
    c_name: str,
    row_idx: int,
    target_col: str = "$I",
) -> str:
    """Build an Excel INDEX/MATCH lookup across catalog name, symbol, acronym, and aliases."""
    trimmed_name = f"TRIM({c_name}{row_idx})"
    target_range = f"{cat_sheet}!{target_col}$5:{target_col}${cat_end}"
    return (
        f"IFERROR(INDEX({target_range},MATCH({trimmed_name},{cat_sheet}!$A$5:$A${cat_end},0)),"
        f"IFERROR(INDEX({target_range},MATCH({trimmed_name},{cat_sheet}!$B$5:$B${cat_end},0)),"
        f"IFERROR(INDEX({target_range},MATCH({trimmed_name},{cat_sheet}!$C$5:$C${cat_end},0)),"
        f"INDEX({target_range},MATCH(\"*\"&{trimmed_name}&\"*\",{cat_sheet}!$D$5:$D${cat_end},0)))))"
    )


def _build_catalog_text_lookup_formula(
    cat_sheet: str,
    cat_end: int,
    c_name: str,
    row_idx: int,
    target_col: str,
) -> str:
    """Wrap catalog lookup so non-text / missing cells resolve cleanly to ''."""
    expr = _build_catalog_lookup_formula(cat_sheet, cat_end, c_name, row_idx, target_col=target_col)
    return f"=IF(TRIM({c_name}{row_idx})=\"\",\"\",IF(ISTEXT(IFERROR({expr},0)),{expr},\"\"))"


def _build_auto_status_formula(c_name: str, c_vol: str, c_vunit: str, c_exp: str, row_idx: int) -> str:
    """Dynamic Excel Status formula tracking Empty, Expired, Depleted, Low Vol, and Active."""
    return (
        f"=IF(AND(TRIM({c_name}{row_idx})=\"\",NOT(ISNUMBER({c_vol}{row_idx}))),\"Empty\","
        f"IF(AND(ISNUMBER({c_exp}{row_idx}),{c_exp}{row_idx}<TODAY()),\"Expired\","
        f"IF(AND(ISNUMBER({c_vol}{row_idx}),{c_vol}{row_idx}<=0),\"Depleted\","
        f"IF(OR(AND({c_vunit}{row_idx}=\"uL\",ISNUMBER({c_vol}{row_idx}),{c_vol}{row_idx}<=5),"
        f"AND({c_vunit}{row_idx}=\"mL\",ISNUMBER({c_vol}{row_idx}),{c_vol}{row_idx}<=0.005)),\"Low Vol\",\"Active\"))))"
    )


def _build_auto_sample_type_formula(cat_sheet: str, cat_end: int, c_name: str, row_idx: int) -> str:
    """Infer Sample Type from Sequence_Resource_Catalog category or wet-lab keywords."""
    cell = f"{c_name}{row_idx}"
    cat_expr = _build_catalog_lookup_formula(cat_sheet, cat_end, c_name, row_idx, target_col="$E")
    mapped_cat = (
        f"IF(OR({cat_expr}=\"buffer\",{cat_expr}=\"Buffer\"),\"Buffer\","
        f"IF({cat_expr}=\"loading_buffer\",\"Loading Buffer\","
        f"IF({cat_expr}=\"antibiotic\",\"Antibiotic\","
        f"IF(OR({cat_expr}=\"chelator\",{cat_expr}=\"reagent\",{cat_expr}=\"detergent\",{cat_expr}=\"reducing_agent\",{cat_expr}=\"nucleotide\"),\"Reagent\","
        f"{cat_expr}))))"
    )
    keyword_fallback = (
        f"IF(OR(ISNUMBER(SEARCH(\"plasmid\",{cell})),ISNUMBER(SEARCH(\"puc\",{cell})),ISNUMBER(SEARCH(\"pet\",{cell}))),\"Plasmid\","
        f"IF(OR(ISNUMBER(SEARCH(\"primer\",{cell})),ISNUMBER(SEARCH(\"oligo\",{cell}))),\"Primer / Oligo\","
        f"IF(OR(ISNUMBER(SEARCH(\"polymerase\",{cell})),ISNUMBER(SEARCH(\"rnap\",{cell})),ISNUMBER(SEARCH(\"dnase\",{cell})),ISNUMBER(SEARCH(\"rnase\",{cell})),ISNUMBER(SEARCH(\"kinase\",{cell})),ISNUMBER(SEARCH(\"ligase\",{cell}))),\"Enzyme\","
        f"IF(OR(ISNUMBER(SEARCH(\"loading dye\",{cell})),ISNUMBER(SEARCH(\"laemmli\",{cell}))),\"Loading Dye\","
        f"IF(OR(ISNUMBER(SEARCH(\"tbe\",{cell})),ISNUMBER(SEARCH(\"tae\",{cell})),ISNUMBER(SEARCH(\"pbs\",{cell})),ISNUMBER(SEARCH(\"tbs\",{cell})),ISNUMBER(SEARCH(\"ecb\",{cell})),ISNUMBER(SEARCH(\"tris\",{cell})),ISNUMBER(SEARCH(\"hepes\",{cell}))),\"Buffer\","
        f"IF(OR(ISNUMBER(SEARCH(\"elut\",{cell})),ISNUMBER(SEARCH(\"flow\",{cell})),ISNUMBER(SEARCH(\"wash\",{cell})),ISNUMBER(SEARCH(\"unbound\",{cell})),ISNUMBER(SEARCH(\"aptamer\",{cell})),ISNUMBER(SEARCH(\"round\",{cell}))),"
        f"IF(ISNUMBER(SEARCH(\"dna\",{cell})),\"Aptamer (DNA)\",\"Aptamer (RNA)\"),\"\"))))))"
    )
    return (
        f"=IF(TRIM({cell})=\"\",\"\","
        f"IF(ISTEXT(IFERROR({cat_expr},0)),{mapped_cat},{keyword_fallback}))"
    )


def _build_cycle_fraction_formula(c_name: str, row_idx: int) -> str:
    """Build Excel formula extracting SELEX/purification cycle (e.g. R5) and fraction point (Elution, Flow-Through)."""
    cell = f"{c_name}{row_idx}"
    padded = f"\" \"&{cell}&\" \""
    frac = (
        f"IF(OR(ISNUMBER(SEARCH(\"flow\",{cell})),ISNUMBER(SEARCH(\" ft\",{padded})),"
        f"ISNUMBER(SEARCH(\"-ft\",{cell})),ISNUMBER(SEARCH(\"_ft\",{cell}))),\"Flow-Through\","
        f"IF(ISNUMBER(SEARCH(\"unbound\",{cell})),\"Unbound\","
        f"IF(ISNUMBER(SEARCH(\"elut\",{cell})),\"Elution\","
        f"IF(ISNUMBER(SEARCH(\"wash\",{cell})),\"Wash\","
        f"IF(ISNUMBER(SEARCH(\"bound\",{cell})),\"Bound\","
        f"IF(ISNUMBER(SEARCH(\"input\",{cell})),\"Input\",\"\"))))))"
    )
    cyc = "\"\""
    for n in range(1, 16):
        cond = (
            f"OR(TRIM({cell})=\"R{n}\","
            f"ISNUMBER(SEARCH(\" R{n} \",{padded})),ISNUMBER(SEARCH(\" R{n}-\",{padded})),ISNUMBER(SEARCH(\" R{n}_\",{padded})),"
            f"ISNUMBER(SEARCH(\"Round {n} \",{padded})),ISNUMBER(SEARCH(\"Round{n} \",{padded})),"
            f"ISNUMBER(SEARCH(\"Cycle {n} \",{padded})),ISNUMBER(SEARCH(\" C{n} \",{padded})),"
            f"ISNUMBER(SEARCH(\" C{n}-\",{padded})),ISNUMBER(SEARCH(\" C{n}_\",{padded})))"
        )
        cyc = f"IF({cond},\"R{n}\",{cyc})"
    return f"=IF(TRIM({cell})=\"\",\"\",TRIM(({cyc})&\" \"&({frac})))"


def _load_catalog_rows(registry_db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    resolved_db = _resolve_registry_db_path(registry_db_path)
    if resolved_db:
        reg = LabResourceRegistry(resolved_db)
        return reg.export_unified_catalog_rows(include_sequences=True, include_builtin_acronyms=True)

    rows: List[Dict[str, Any]] = []
    for key, spec in get_effective_reagent_acronyms().items():
        comps = [
            ReagentComponent(
                component_name=c["component_name"],
                component_acronym=c.get("component_acronym"),
                conc_value=c.get("conc_value"),
                conc_unit=c.get("conc_unit"),
                mw_da=c.get("mw_da"),
            )
            for c in spec.get("components", ())
        ]
        aliases = tuple(spec.get("alt_names", ()))
        mw_da = spec.get("mw_da")
        rows.append(
            {
                "Name": spec.get("name") or key,
                "Acronym": spec.get("acronym") or key,
                "Primary Alt Name": aliases[0] if aliases else "",
                "All Aliases": " | ".join(aliases),
                "Category/Type": spec.get("category") or "reagent",
                "Composition": _format_components_summary(comps) or "",
                "Optional Sequence": "",
                "Length": None,
                "MW (Da)": mw_da,
                "MW (kDa)": round(mw_da / 1000.0, 3) if mw_da is not None else None,
                "Default Conc": spec.get("default_conc"),
                "Default Unit": spec.get("default_unit") or "",
                "Commercial?": "No",
                "Vendor": "",
                "Default pH": spec.get("ph"),
                "Ref / Cat #": "",
                "Modifiers": "",
                "Author / Notes": spec.get("notes") or "",
            }
        )
    return rows


def _build_catalog_sheet(wb: Any, catalog_rows: Sequence[Dict[str, Any]]) -> int:
    """Create Sequence_Resource_Catalog worksheet and return dynamic ending row index."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    ws = wb.create_sheet(title="Sequence_Resource_Catalog")
    ws.views.sheetView[0].showGridLines = True
    title_f = Font(name="Calibri", size=14, bold=True, color="1F4E79")
    note_f = Font(name="Calibri", size=9, italic=True, color="595959")
    hdr_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    reg_font = Font(name="Calibri", size=10)
    thin = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    ws.cell(row=1, column=1, value="BioLabCalc Unified Sequence, Protein & Reagent Catalog").font = title_f
    ws.cell(row=2, column=1, value="Auto-synced from offline SQLite registry + built-in wet-lab acronyms (APS, EDTA, SDS, TBE, PBS, Loading Dyes).").font = note_f

    headers = [
        "Name", "Acronym", "Primary Alt Name", "All Aliases", "Category/Type",
        "Composition", "Optional Sequence", "Length", "MW (Da)", "MW (kDa)",
        "Default Conc", "Default Unit", "Commercial?", "Vendor", "Default pH",
        "Ref / Cat #", "Modifiers", "Author / Notes",
    ]
    for c_idx, h in enumerate(headers, start=1):
        c = ws.cell(row=4, column=c_idx, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center")

    for r_idx, item in enumerate(catalog_rows, start=5):
        vals = [item.get(h) for h in headers]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=r_idx, column=c_idx)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.value = val
            else:
                _set_safe_text(cell, "" if val is None else str(val))
            cell.font = reg_font
            cell.border = thin

    _configure_print_setup(ws, orientation="landscape", title_rows="1:4", fit_to_width=1, fit_to_height=0)
    _autofit_columns(ws, min_width=11, padding=2)
    return max(500, 4 + len(catalog_rows) + 250)


def _coerce_tube_obj(item: Any) -> TubeRecord:
    if isinstance(item, TubeRecord):
        return item
    if isinstance(item, dict):
        return TubeRecord.from_dict(item)
    return TubeRecord.from_dict(
        {
            "tube_id": getattr(item, "tube_id", ""),
            "sample_name": getattr(item, "sample_name", ""),
            "sample_type": getattr(item, "sample_type", None),
            "alt_names": getattr(item, "alt_names", ()),
            "sequence": getattr(item, "sequence", None),
            "cycle_number": getattr(item, "cycle_number", None),
            "slot": getattr(item, "slot", None),
            "volume_ul": getattr(item, "volume_ul", None),
            "volume_unit": getattr(item, "volume_unit", "uL"),
            "concentration_value": getattr(item, "concentration_value", None),
            "concentration_unit": getattr(item, "concentration_unit", None),
            "mw_da": getattr(item, "mw_da", None),
            "molecular_weight_kda": getattr(item, "molecular_weight_kda", None),
            "length_bp": getattr(item, "length_bp", None),
            "composition_summary": getattr(item, "composition_summary", None),
            "ph": getattr(item, "ph", None),
            "ph_temp_c": getattr(item, "ph_temp_c", None),
            "tube_type": getattr(item, "tube_type", None),
            "prep_scale": getattr(item, "prep_scale", None),
            "is_large_scale": getattr(item, "is_large_scale", None),
            "is_purified_single_band": getattr(item, "is_purified_single_band", None),
            "is_commercial": getattr(item, "is_commercial", None),
            "vendor": getattr(item, "vendor", None),
            "reference_number": getattr(item, "reference_number", None),
            "date_made": getattr(item, "date_made", None),
            "expiration_date": getattr(item, "expiration_date", None),
            "freeze_thaw_cycles": getattr(item, "freeze_thaw_cycles", 0),
            "notes": getattr(item, "notes", None),
            "custom_fields": getattr(item, "custom_fields", ()),
            "status": getattr(item, "status", None),
        }
    )


def _build_length_mw_formula(
    length_expr: str,
    c_type: str,
    row_idx: int,
    calc_method: str,
) -> str:
    """Build Excel formula estimating MW (Da) from sequence/manual length."""
    prot_cond = f"OR({c_type}{row_idx}=\"Protein\",{c_type}{row_idx}=\"Enzyme\",{c_type}{row_idx}=\"Antibody\")"
    if calc_method == THERMOFISHER_CALC_METHOD:
        return (
            f"IF({prot_cond},({length_expr})*110,"
            f"IF(ISNUMBER(SEARCH(\"dsRNA\",{c_type}{row_idx})),(({length_expr})*641)+318,"
            f"IF(ISNUMBER(SEARCH(\"RNA\",{c_type}{row_idx})),(({length_expr})*320.5)+159,"
            f"IF(OR({c_type}{row_idx}=\"Primer / Oligo\",{c_type}{row_idx}=\"Aptamer (DNA)\",ISNUMBER(SEARCH(\"ssDNA\",{c_type}{row_idx}))),"
            f"(({length_expr})*303.7)+79,(({length_expr})*607.4)+157.9))))"
        )
    return (
        f"({length_expr})*IF({prot_cond},110,"
        f"IF(ISNUMBER(SEARCH(\"RNA\",{c_type}{row_idx})),330,650))"
    )


def _populate_box_log_and_map_tabs(
    wb: Any,
    box_spec: FreezerBoxSpec,
    dropdown_ranges: Dict[str, str],
    cat_end: int,
    existing_tubes: Optional[Sequence[Any]] = None,
    include_sequence_column: bool = True,
    log_title: str = "Box_Log_Sheet",
    map_title: str = "Box_Grid_Map",
    is_active: bool = False,
    colorblind_safe: bool = False,
    calc_method: Optional[str] = None,
) -> Tuple[Any, Any]:
    """Build paired Box_Log_Sheet + live Box_Grid_Map tabs for a FreezerBoxSpec."""
    resolved_calc = resolve_calculation_method(calc_method)
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    palette = OKABE_ITO_BOX_COLORS if colorblind_safe else BOX_COLOR_HEX
    tab_hex = palette.get(box_spec.color_tag.lower(), "0072B2" if colorblind_safe else "3B82F6")
    ws = wb.active if is_active else wb.create_sheet(title=log_title)
    ws.title = log_title
    ws.views.sheetView[0].showGridLines = True
    ws.sheet_properties.tabColor = tab_hex

    title_f = Font(name="Calibri", size=14, bold=True, color="1F4E79")
    note_f = Font(name="Calibri", size=10, italic=True, color="334155")
    hdr_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    calc_hdr_fill = PatternFill(start_color="0072B2" if colorblind_safe else "2E75B6", end_color="0072B2" if colorblind_safe else "2E75B6", fill_type="solid")
    cust_hdr_fill = PatternFill(start_color="0284C7", end_color="0284C7", fill_type="solid")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    reg_font = Font(name="Calibri", size=11)
    bold_f = Font(name="Calibri", size=11, bold=True)
    input_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    calc_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    cust_fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
    thin = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    _set_safe_text(ws.cell(row=1, column=1), f"{box_spec.box_label} — {box_spec.freezer_name} ({box_spec.color_tag.title()} Box, {box_spec.rows}x{box_spec.cols})")
    ws.cell(row=1, column=1).font = title_f
    _set_safe_text(
        ws.cell(row=2, column=1),
        "Type sample name or lab shorthand (e.g. '10% APS', '0.5 M EDTA pH 8.0', '6X DNA Loading Dye'). "
        "Need more fields? Rename Custom Field columns or add ANY new columns to the right—BioLabCalc imports, stores, and searches them automatically!",
    )
    ws.cell(row=2, column=1).font = note_f

    from .lab_users import get_active_user
    active_u = get_active_user()
    eff_default_maker = box_spec.default_maker_id or (active_u.user_id if active_u else "")
    eff_default_owner = box_spec.default_owner_id or eff_default_maker
    eff_default_comm = bool(box_spec.default_communal or (active_u.default_communal if active_u else False))
    _set_safe_text(ws.cell(row=3, column=1), "Default Maker / Owner:")
    ws.cell(row=3, column=1).font = bold_f
    _set_safe_text(ws.cell(row=3, column=2), eff_default_owner)
    _set_safe_text(ws.cell(row=3, column=3), "Default Communal:")
    ws.cell(row=3, column=3).font = bold_f
    _set_safe_text(ws.cell(row=3, column=4), "Yes" if eff_default_comm else "No")

    # Normalize existing tubes & discover any custom_fields keys
    tubes_norm: List[TubeRecord] = [_coerce_tube_obj(t) for t in (existing_tubes or ())]
    custom_keys: List[str] = []
    for t in tubes_norm:
        for k, _ in t.custom_fields:
            if k not in custom_keys:
                custom_keys.append(k)
    custom_headers = custom_keys if custom_keys else ["Custom Field 1 (Rename Me)", "Custom Field 2 (Rename Me)"]

    # Ordered column schema
    headers: List[Tuple[str, str]] = [
        ("slot", "Slot"),
        ("tube_id", "Tube ID"),
        ("status", "Status"),
        ("sample_type", "Sample Type"),
        ("sample_name", "Sample / Reagent Name"),
        ("alt_names", "Alt Names (| separated)"),
        ("cycle_number", "Cycle / Round #"),
        ("volume", "Volume"),
        ("conc", "Conc"),
        ("conc_unit", "Conc Unit"),
        ("vol_unit", "Vol Unit"),
    ]
    if include_sequence_column:
        headers.append(("sequence", "Optional Inline Sequence (DNA/RNA/AA)"))
    headers.extend(
        [
            ("composition", "Buffer / Composition"),
            ("ph", "pH"),
            ("ph_temp_c", "pH Temp (C)"),
            ("tube_type", "Tube Type"),
            ("prep_scale", "Prep Scale"),
            ("is_large_scale", "Large Scale?"),
            ("is_purified_single_band", "Single Band?"),
            ("is_commercial", "Commercial?"),
            ("vendor", "Vendor"),
            ("reference_number", "Ref / Cat #"),
            ("date_made", "Date Made"),
            ("expiration_date", "Expiration Date"),
            ("freeze_thaw_cycles", "Freeze-Thaw #"),
            ("manual_mw", "Manual MW (Da)"),
            ("manual_len", "Manual Length (bp/nt)"),
            ("owner_id", "Owner / Maker"),
            ("is_communal", "Communal?"),
            ("notes", "Notes"),
            # Auto-calculated columns
            ("mw_source", "MW Source"),
            ("eff_mw", "Effective MW (Da)"),
            ("est_ng", "Est. Amount (ng)"),
            ("est_ug", "Est. Amount (ug)"),
            ("est_pmol", "Est. Moles (pmol)"),
            ("est_nmol", "Est. Moles (nmol)"),
            ("est_um", "Est. Molarity (uM)"),
            ("est_ng_ul", "Est. Conc (ng/uL)"),
            ("est_units", "Est. Total Units (U)"),
            ("work_1x_ml", "Est. 1X Working Vol (mL)"),
            ("load_buf_ul", "Loading Buf uL / 10uL Sample"),
            ("eff_ph", "Effective pH"),
        ]
    )
    for ck in custom_headers:
        headers.append((f"custom:{ck}", ck))

    col_letter_by_key: Dict[str, str] = {}
    calc_keys = {
        "mw_source",
        "eff_mw",
        "est_ng",
        "est_ug",
        "est_pmol",
        "est_nmol",
        "est_um",
        "est_ng_ul",
        "est_units",
        "work_1x_ml",
        "load_buf_ul",
        "eff_ph",
    }
    input_keys = {"sample_name", "volume", "conc", "sequence", "composition", "ph"}

    for c_idx, (key, title) in enumerate(headers, start=1):
        col_letter = get_column_letter(c_idx)
        col_letter_by_key[key] = col_letter
        c = ws.cell(row=4, column=c_idx, value=title)
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", wrap_text=True)
        if key in calc_keys:
            c.fill = calc_hdr_fill
        elif key.startswith("custom:"):
            c.fill = cust_hdr_fill
        else:
            c.fill = hdr_fill

    slots = box_spec.iter_slots()
    by_slot: Dict[str, TubeRecord] = {}
    unassigned: List[TubeRecord] = []
    for t in tubes_norm:
        if t.slot and t.slot in slots and t.slot not in by_slot:
            by_slot[t.slot] = t
        else:
            unassigned.append(t)
    for s in slots:
        if s not in by_slot and unassigned:
            by_slot[s] = unassigned.pop(0)

    c_name = col_letter_by_key["sample_name"]
    c_type = col_letter_by_key["sample_type"]
    c_vol = col_letter_by_key["volume"]
    c_conc = col_letter_by_key["conc"]
    c_cunit = col_letter_by_key["conc_unit"]
    c_vunit = col_letter_by_key["vol_unit"]
    c_seq = col_letter_by_key.get("sequence")
    c_ph = col_letter_by_key["ph"]
    c_man_mw = col_letter_by_key["manual_mw"]
    c_man_len = col_letter_by_key["manual_len"]
    c_eff_mw = col_letter_by_key["eff_mw"]
    c_est_ng = col_letter_by_key["est_ng"]
    c_est_pmol = col_letter_by_key["est_pmol"]
    c_est_ng_ul = col_letter_by_key["est_ng_ul"]
    c_exp = col_letter_by_key["expiration_date"]

    cat_sheet = "Sequence_Resource_Catalog"
    last_row = 4 + len(slots)

    for offset, slot_code in enumerate(slots):
        r = 5 + offset
        tube = by_slot.get(slot_code)
        cf_map = tube.custom_fields_dict() if tube else {}

        vol_display: Any = ""
        if tube and tube.volume_ul is not None:
            vol_display = tube.volume_in_unit

        row_values: Dict[str, Any] = {
            "slot": slot_code,
            "tube_id": tube.tube_id if tube else "",
            "status": tube.effective_status if tube else "Empty",
            "sample_type": (tube.sample_type or "") if tube else "",
            "sample_name": tube.sample_name if tube else "",
            "alt_names": " | ".join(tube.alt_names) if tube else "",
            "cycle_number": (tube.cycle_number or "") if tube else "",
            "volume": vol_display,
            "conc": tube.concentration_value if (tube and tube.concentration_value is not None) else "",
            "conc_unit": (tube.concentration_unit or "") if tube else "",
            "vol_unit": tube.volume_unit if tube else "uL",
            "sequence": (tube.sequence or "") if tube else "",
            "composition": (tube.composition_summary or tube.buffer_or_solvent or "") if tube else "",
            "ph": tube.ph if (tube and tube.ph is not None) else "",
            "ph_temp_c": tube.ph_temp_c if (tube and tube.ph_temp_c is not None) else "",
            "tube_type": (tube.tube_type or box_spec.tube_type or "") if tube else (box_spec.tube_type or ""),
            "prep_scale": (tube.prep_scale or "") if tube else "",
            "is_large_scale": ("Yes" if tube.is_large_scale else ("No" if tube.is_large_scale is False else "")) if tube else "",
            "is_purified_single_band": ("Yes" if tube.is_purified_single_band else ("No" if tube.is_purified_single_band is False else "")) if tube else "",
            "is_commercial": ("Yes" if tube.is_commercial else ("No" if tube.is_commercial is False else "")) if tube else "",
            "vendor": (tube.vendor or "") if tube else "",
            "reference_number": (tube.reference_number or "") if tube else "",
            "date_made": (tube.date_made or "") if tube else "",
            "expiration_date": (tube.expiration_date or "") if tube else "",
            "freeze_thaw_cycles": tube.freeze_thaw_cycles if tube else 0,
            "manual_mw": tube.mw_da if (tube and tube.mw_da is not None) else "",
            "manual_len": tube.length_bp if (tube and tube.length_bp is not None) else "",
            "owner_id": (tube.owner_id or "") if (tube and tube.owner_id and tube.owner_id != eff_default_owner) else "",
            "is_communal": ("Yes" if tube.is_communal else "No") if tube else "",
            "notes": (tube.notes or "") if tube else "",
        }

        if not (tube and tube.status in ("Empty", "Depleted", "Expired", "Low Vol")):
            row_values["status"] = _build_auto_status_formula(c_name, c_vol, c_vunit, c_exp, r)
        if not (tube and tube.sample_type):
            row_values["sample_type"] = _build_auto_sample_type_formula(cat_sheet, cat_end, c_name, r)
        if not (tube and tube.cycle_number):
            row_values["cycle_number"] = _build_cycle_fraction_formula(c_name, r)
        if c_seq and not (tube and tube.sequence):
            row_values["sequence"] = _build_catalog_text_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$G")
        if not (tube and (tube.composition_summary or tube.buffer_or_solvent)):
            row_values["composition"] = _build_catalog_text_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$F")
        if not (tube and tube.is_commercial is not None):
            row_values["is_commercial"] = _build_catalog_text_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$M")
        if not (tube and tube.vendor):
            row_values["vendor"] = _build_catalog_text_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$N")
        if not (tube and tube.reference_number):
            row_values["reference_number"] = _build_catalog_text_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$P")

        cat_mw_lookup = _build_catalog_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$I")
        man_len_expr = f"IF(ISNUMBER({c_man_len}{r}),{_build_length_mw_formula(f'{c_man_len}{r}', c_type, r, resolved_calc)},\"\")"
        if c_seq:
            seq_mw_inner = _build_length_mw_formula(f"LEN(TRIM({c_seq}{r}))", c_type, r, resolved_calc)
            seq_est_formula = f"IF(LEN(TRIM({c_seq}{r}))>0,{seq_mw_inner},{man_len_expr})"
        else:
            seq_est_formula = man_len_expr

        vol_ul_expr = f"IF({c_vunit}{r}=\"L\",{c_vol}{r}*1000000,IF({c_vunit}{r}=\"mL\",{c_vol}{r}*1000,{c_vol}{r}))"
        a260_factor_expr = (
            f"IF(OR({c_type}{r}=\"Primer / Oligo\",{c_type}{r}=\"Aptamer (DNA)\",ISNUMBER(SEARCH(\"ssDNA\",{c_type}{r}))),33,"
            f"IF(ISNUMBER(SEARCH(\"RNA\",{c_type}{r})),40,50))"
        )

        # Check >0 so blank catalog MW cells (which Excel INDEX evaluates as 0) fall back properly.
        has_cat_mw = f"N(IFERROR({cat_mw_lookup},0))>0"
        row_values["mw_source"] = (
            f"=IF(TRIM({c_name}{r})=\"\",\"\",IF(ISNUMBER({c_man_mw}{r}),\"Manual\","
            f"IF({has_cat_mw},\"Catalog Exact\","
            + (f"IF(LEN(TRIM({c_seq}{r}))>0,\"Inline Seq Est.\"," if c_seq else "")
            + f"IF(ISNUMBER({c_man_len}{r}),\"Est. Length\",\"Unknown\")"
            + (")" if c_seq else "")
            + ")))"
        )
        row_values["eff_mw"] = (
            f"=IF(TRIM({c_name}{r})=\"\",\"\",IF(ISNUMBER({c_man_mw}{r}),{c_man_mw}{r},"
            f"IF({has_cat_mw},{cat_mw_lookup},{seq_est_formula})))"
        )
        row_values["est_ng"] = (
            f"=IF(OR(NOT(ISNUMBER({c_conc}{r})),{c_cunit}{r}=\"\"),\"\","
            f"IF({c_cunit}{r}=\"ng\",{c_conc}{r},"
            f"IF({c_cunit}{r}=\"ug\",{c_conc}{r}*1000,"
            f"IF({c_cunit}{r}=\"mg\",{c_conc}{r}*1000000,"
            f"IF({c_cunit}{r}=\"g\",{c_conc}{r}*1000000000,"
            f"IF(NOT(ISNUMBER({c_vol}{r})),\"\","
            f"IF({c_cunit}{r}=\"ng/uL\",{vol_ul_expr}*{c_conc}{r},"
            f"IF(OR({c_cunit}{r}=\"ug/uL\",{c_cunit}{r}=\"mg/mL\",{c_cunit}{r}=\"g/L\"),{vol_ul_expr}*{c_conc}{r}*1000,"
            f"IF({c_cunit}{r}=\"ug/mL\",{vol_ul_expr}*{c_conc}{r},"
            f"IF(OR({c_cunit}{r}=\"%\",{c_cunit}{r}=\"% w/v\"),{vol_ul_expr}*{c_conc}{r}*10000,"
            f"IF(OR({c_cunit}{r}=\"A260\",{c_cunit}{r}=\"OD260\"),{vol_ul_expr}*{c_conc}{r}*({a260_factor_expr}),"
            f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0),"
            f"IF({c_cunit}{r}=\"M\",({vol_ul_expr}/1000000)*{c_conc}{r}*{c_eff_mw}{r}*1000000000,"
            f"IF({c_cunit}{r}=\"mM\",({vol_ul_expr}/1000000)*({c_conc}{r}/1000)*{c_eff_mw}{r}*1000000000,"
            f"IF({c_cunit}{r}=\"uM\",({vol_ul_expr}/1000000)*({c_conc}{r}/1000000)*{c_eff_mw}{r}*1000000000,"
            f"IF({c_cunit}{r}=\"nM\",({vol_ul_expr}/1000000)*({c_conc}{r}/1000000000)*{c_eff_mw}{r}*1000000000,"
            f"IF({c_cunit}{r}=\"pM\",({vol_ul_expr}/1000000)*({c_conc}{r}/1000000000000)*{c_eff_mw}{r}*1000000000,\"\"))))),\"\"))))))))"
            f")))))"
        )
        row_values["est_ug"] = f"=IF(ISNUMBER({c_est_ng}{r}),ROUND({c_est_ng}{r}/1000,4),\"\")"
        row_values["est_pmol"] = (
            f"=IF(AND(ISNUMBER({c_est_ng}{r}),ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0),"
            f"ROUND(({c_est_ng}{r}/{c_eff_mw}{r})*1000,4),\"\")"
        )
        row_values["est_nmol"] = f"=IF(ISNUMBER({c_est_pmol}{r}),ROUND({c_est_pmol}{r}/1000,4),\"\")"
        molar_in_um_expr = (
            f"IF({c_cunit}{r}=\"M\",{c_conc}{r}*1000000,"
            f"IF({c_cunit}{r}=\"mM\",{c_conc}{r}*1000,"
            f"IF({c_cunit}{r}=\"uM\",{c_conc}{r},"
            f"IF({c_cunit}{r}=\"nM\",{c_conc}{r}/1000,"
            f"{c_conc}{r}/1000000))))"
        )
        row_values["est_ng_ul"] = (
            f"=IF(NOT(ISNUMBER({c_conc}{r})),\"\","
            f"IF(OR({c_cunit}{r}=\"ng/uL\",{c_cunit}{r}=\"ug/mL\"),{c_conc}{r},"
            f"IF(OR({c_cunit}{r}=\"ug/uL\",{c_cunit}{r}=\"mg/mL\",{c_cunit}{r}=\"g/L\"),{c_conc}{r}*1000,"
            f"IF(OR({c_cunit}{r}=\"%\",{c_cunit}{r}=\"% w/v\"),{c_conc}{r}*10000,"
            f"IF(OR({c_cunit}{r}=\"A260\",{c_cunit}{r}=\"OD260\"),ROUND({c_conc}{r}*({a260_factor_expr}),4),"
            f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,OR({c_cunit}{r}=\"M\",{c_cunit}{r}=\"mM\",{c_cunit}{r}=\"uM\",{c_cunit}{r}=\"nM\",{c_cunit}{r}=\"pM\")),"
            f"ROUND((({molar_in_um_expr})*{c_eff_mw}{r})/1000,4),"
            f"IF(AND(ISNUMBER({c_est_ng}{r}),ISNUMBER({c_vol}{r}),{c_vol}{r}>0,OR({c_cunit}{r}=\"ng\",{c_cunit}{r}=\"ug\",{c_cunit}{r}=\"mg\",{c_cunit}{r}=\"g\")),"
            f"ROUND({c_est_ng}{r}/({vol_ul_expr}),4),\"\")))))))"
        )
        row_values["est_um"] = (
            f"=IF(NOT(ISNUMBER({c_conc}{r})),\"\","
            f"IF({c_cunit}{r}=\"M\",{c_conc}{r}*1000000,"
            f"IF({c_cunit}{r}=\"mM\",{c_conc}{r}*1000,"
            f"IF({c_cunit}{r}=\"uM\",{c_conc}{r},"
            f"IF({c_cunit}{r}=\"nM\",{c_conc}{r}/1000,"
            f"IF({c_cunit}{r}=\"pM\",{c_conc}{r}/1000000,"
            f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,ISNUMBER({c_est_ng_ul}{r})),"
            f"ROUND(({c_est_ng_ul}{r}/{c_eff_mw}{r})*1000,4),\"\")))))))"
        )
        row_values["est_units"] = (
            f"=IF(NOT(ISNUMBER({c_conc}{r})),\"\","
            f"IF({c_cunit}{r}=\"Units\",{c_conc}{r},"
            f"IF(AND({c_cunit}{r}=\"U/uL\",ISNUMBER({c_vol}{r})),ROUND({c_conc}{r}*({vol_ul_expr}),2),"
            f"IF(AND({c_cunit}{r}=\"U/mL\",ISNUMBER({c_vol}{r})),ROUND({c_conc}{r}*({vol_ul_expr}/1000),2),\"\"))))"
        )
        row_values["work_1x_ml"] = (
            f"=IF(AND(ISNUMBER({c_conc}{r}),{c_cunit}{r}=\"X\",ISNUMBER({c_vol}{r})),"
            f"ROUND((({vol_ul_expr})*{c_conc}{r})/1000,4),\"\")"
        )
        row_values["load_buf_ul"] = (
            f"=IF(AND(ISNUMBER({c_conc}{r}),{c_cunit}{r}=\"X\",{c_conc}{r}>1),"
            f"ROUND(10/({c_conc}{r}-1),2),\"\")"
        )
        row_values["eff_ph"] = (
            f"=IF(ISNUMBER({c_ph}{r}),{c_ph}{r},"
            f"IFERROR(INDEX({cat_sheet}!$O$5:$O${cat_end},MATCH(TRIM({c_name}{r}),{cat_sheet}!$A$5:$A${cat_end},0)),\"\"))"
        )

        for ck in custom_headers:
            row_values[f"custom:{ck}"] = cf_map.get(ck, "")

        for c_idx, (key, _) in enumerate(headers, start=1):
            val = row_values.get(key, "")
            cell = ws.cell(row=r, column=c_idx)
            auto_formula_allowed = key in calc_keys or (
                key in {"status", "sample_type", "cycle_number", "sequence", "composition", "is_commercial", "vendor", "reference_number"}
                and (
                    tube is None
                    or (key == "status" and tube.status not in ("Empty", "Depleted", "Expired", "Low Vol"))
                    or (key == "sample_type" and not tube.sample_type)
                    or (key == "cycle_number" and not tube.cycle_number)
                    or (key == "sequence" and not tube.sequence)
                    or (key == "composition" and not (tube.composition_summary or tube.buffer_or_solvent))
                    or (key == "is_commercial" and tube.is_commercial is None)
                    or (key == "vendor" and not tube.vendor)
                    or (key == "reference_number" and not tube.reference_number)
                )
            )
            if isinstance(val, str) and val.startswith("=") and auto_formula_allowed:
                cell.value = val
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.value = val
            else:
                _set_safe_text(cell, val)
            cell.font = bold_f if key == "slot" else reg_font
            cell.border = thin
            if key in calc_keys:
                cell.fill = calc_fill
            elif key.startswith("custom:"):
                cell.fill = cust_fill
            elif key in input_keys:
                cell.fill = input_fill

    # Hidden-sheet DataValidation (avoids 255-char Excel bug)
    dv_map = [
        ("status", "Statuses"),
        ("sample_type", "Sample_Types"),
        ("conc_unit", "Conc_Units"),
        ("vol_unit", "Volume_Units"),
        ("tube_type", "Tube_Types"),
        ("prep_scale", "Prep_Scales"),
        ("is_large_scale", "Yes_No"),
        ("is_purified_single_band", "Yes_No"),
        ("is_commercial", "Yes_No"),
        ("is_communal", "Yes_No"),
    ]
    for key, list_name in dv_map:
        cl = col_letter_by_key.get(key)
        if cl and list_name in dropdown_ranges:
            dv = DataValidation(type="list", formula1=f"={dropdown_ranges[list_name]}", allow_blank=True)
            ws.add_data_validation(dv)
            dv.add(f"{cl}5:{cl}{last_row}")

    # Conditional formatting for Depleted / Low Vol / Expired
    c_status = col_letter_by_key["status"]
    if DEPLETED_FILL is not None:
        ws.conditional_formatting.add(
            f"{c_status}5:{c_status}{last_row}",
            CellIsRule(operator="equal", formula=['"Depleted"'], fill=DEPLETED_FILL),
        )
    if LOW_VOL_FILL is not None:
        ws.conditional_formatting.add(
            f"{c_status}5:{c_status}{last_row}",
            CellIsRule(operator="equal", formula=['"Low Vol"'], fill=LOW_VOL_FILL),
        )
    if EXPIRED_FILL is not None:
        ws.conditional_formatting.add(
            f"{c_status}5:{c_status}{last_row}",
            CellIsRule(operator="equal", formula=['"Expired"'], fill=EXPIRED_FILL),
        )

    ws.freeze_panes = "F5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{last_row}"
    _configure_print_setup(ws, orientation="landscape", title_rows="1:4", fit_to_width=1, fit_to_height=0)
    _autofit_columns(ws, min_width=12, padding=2)

    # Paired 2D Box_Grid_Map
    ws_map = wb.create_sheet(title=map_title)
    ws_map.views.sheetView[0].showGridLines = True
    ws_map.sheet_properties.tabColor = tab_hex
    _set_safe_text(ws_map.cell(row=1, column=1), f"{box_spec.box_label} — 2D Grid Map ({box_spec.freezer_name})")
    ws_map.cell(row=1, column=1).font = title_f
    _set_safe_text(
        ws_map.cell(row=2, column=1),
        f"Color Tag: {box_spec.color_tag.upper()} | Palette: {'Okabe-Ito' if colorblind_safe else 'Standard'} | Rack/Shelf: {box_spec.rack_or_shelf or '-'} | Temp: {box_spec.storage_temp or '-'}",
    )
    ws_map.cell(row=2, column=1).font = note_f

    grid_hdr_fill = PatternFill(start_color=tab_hex, end_color=tab_hex, fill_type="solid")
    map_hdr_fg = _contrast_text_hex(tab_hex)
    map_hdr_font = Font(name="Calibri", size=11, bold=True, color=map_hdr_fg)
    c_slot = col_letter_by_key["slot"]
    c_comm = col_letter_by_key["is_communal"]
    for col_i in range(1, box_spec.cols + 1):
        hc = ws_map.cell(row=4, column=1 + col_i, value=col_i)
        hc.fill = grid_hdr_fill
        hc.font = map_hdr_font
        hc.alignment = Alignment(horizontal="center")

    for row_i in range(box_spec.rows):
        row_letter = chr(ord("A") + row_i)
        excel_r = 5 + row_i
        rc_cell = ws_map.cell(row=excel_r, column=1)
        _set_safe_text(rc_cell, row_letter)
        rc_cell.fill = grid_hdr_fill
        rc_cell.font = map_hdr_font
        rc_cell.alignment = Alignment(horizontal="center")
        for col_i in range(1, box_spec.cols + 1):
            slot_id = f"{row_letter}{col_i}"
            cell = ws_map.cell(row=excel_r, column=1 + col_i)
            idx_name = f"INDEX('{log_title}'!${c_name}$5:${c_name}${last_row},MATCH(\"{slot_id}\",'{log_title}'!${c_slot}$5:${c_slot}${last_row},0))"
            idx_stat = f"INDEX('{log_title}'!${c_status}$5:${c_status}${last_row},MATCH(\"{slot_id}\",'{log_title}'!${c_slot}$5:${c_slot}${last_row},0))"
            idx_comm = f"INDEX('{log_title}'!${c_comm}$5:${c_comm}${last_row},MATCH(\"{slot_id}\",'{log_title}'!${c_slot}$5:${c_slot}${last_row},0))"
            cell.value = (
                f"=IFERROR(IF({idx_name}=\"\",\"[EMPTY]\","
                f"IF({idx_stat}=\"Low Vol\",\"[LOW] \",IF({idx_stat}=\"Expired\",\"[EXP] \",IF({idx_stat}=\"Depleted\",\"[DEP] \",\"\")))"
                f"&IF({idx_comm}=\"Yes\",\"[COM] \",\"\")&{idx_name}),\"[EMPTY]\")"
            )
            cell.font = reg_font
            cell.border = thin
            cell.alignment = Alignment(horizontal="center", wrap_text=True)

    ws_map.freeze_panes = "B5"
    _autofit_columns(ws_map, min_width=14, padding=2)
    _configure_print_setup(ws_map, orientation="landscape", title_rows="1:4", fit_to_width=1, fit_to_height=1)
    return ws, ws_map


def generate_box_logging_sheet(
    output_path: str,
    box_label: str = "Box 1",
    freezer_name: str = "Freezer 1",
    color_tag: str = "blue",
    slots: int = 81,
    storage_temp: Optional[str] = "-80C",
    rack_or_shelf: Optional[str] = None,
    tube_type: Optional[str] = None,
    include_sequence_column: bool = True,
    existing_tubes: Optional[Sequence[Any]] = None,
    registry_db_path: Optional[str] = None,
    box_id: Optional[str] = None,
    box_spec: Optional[FreezerBoxSpec] = None,
    colorblind_safe: bool = False,
    calc_method: Optional[str] = None,
) -> str:
    """Generate a standalone color-coded Excel box logging workbook with live formulas and 2D grid map."""
    _require_openpyxl()
    resolved_calc = resolve_calculation_method(calc_method)
    spec = box_spec or FreezerBoxSpec.from_slot_count(
        box_label=box_label,
        freezer_name=freezer_name,
        slots=slots,
        color_tag=color_tag,
        box_id=box_id,
        rack_or_shelf=rack_or_shelf,
        storage_temp=storage_temp,
        tube_type=tube_type,
    )
    wb = openpyxl.Workbook()
    try:
        dropdowns = _build_hidden_dropdown_sheet(wb)
        from .lab_users import get_active_user
        active_u = get_active_user(db_path=registry_db_path)
        meta_maker = spec.default_maker_id or (active_u.user_id if active_u else "")
        meta_owner = spec.default_owner_id or meta_maker
        meta_comm = bool(spec.default_communal or (active_u.default_communal if active_u else False))
        _build_hidden_meta_sheet(
            wb,
            {
                "schema_version": "1.6.0",
                "sheet_kind": "box_log",
                "box_id": spec.box_id,
                "box_label": spec.box_label,
                "box_type": spec.box_type,
                "box_color": spec.color_tag,
                "freezer_name": spec.freezer_name,
                "rack_or_shelf": spec.rack_or_shelf or "",
                "storage_temp": spec.storage_temp or "",
                "rows": spec.rows,
                "cols": spec.cols,
                "include_sequence_column": include_sequence_column,
                "colorblind_safe": colorblind_safe,
                "default_maker_id": meta_maker,
                "default_owner_id": meta_owner,
                "default_communal": "Yes" if meta_comm else "No",
                "calc_method": resolved_calc,
            },
        )
        cat_rows = _load_catalog_rows(registry_db_path)
        cat_end = _build_catalog_sheet(wb, cat_rows)
        _populate_box_log_and_map_tabs(
            wb,
            box_spec=spec,
            dropdown_ranges=dropdowns,
            cat_end=cat_end,
            existing_tubes=existing_tubes,
            include_sequence_column=include_sequence_column,
            log_title="Box_Log_Sheet",
            map_title="Box_Grid_Map",
            is_active=True,
            colorblind_safe=colorblind_safe,
            calc_method=resolved_calc,
        )
        _build_start_here_tab(wb, colorblind_safe=colorblind_safe)
        target = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        wb.save(target)
        return target
    finally:
        wb.close()


def generate_box_logging_sheet_bytes(**kwargs: Any) -> bytes:
    """In-memory bytes variant of generate_box_logging_sheet()."""
    _require_openpyxl()
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = os.path.join(tmpdir, "box_sheet.xlsx")
        generate_box_logging_sheet(out_path, **kwargs)
        with open(out_path, "rb") as f:
            return f.read()


def _populate_general_reagents_tabs(
    wb: Any,
    dropdown_ranges: Dict[str, str],
    cat_end: int,
    folder_label: str = "General Lab Reagents & Buffers",
    rows: int = 100,
    existing_reagents: Optional[Sequence[Any]] = None,
    registry_db_path: Optional[str] = None,
    is_active: bool = False,
) -> Tuple[Any, Any]:
    """Build General_Reagents_Log + scalable Buffer_Compositions tabs."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    ws = wb.active if is_active else wb.create_sheet(title="General_Reagents_Log")
    ws.title = "General_Reagents_Log"
    ws.views.sheetView[0].showGridLines = True
    ws.sheet_properties.tabColor = "14B8A6"

    title_f = Font(name="Calibri", size=14, bold=True, color="0F766E")
    note_f = Font(name="Calibri", size=10, italic=True, color="334155")
    hdr_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    calc_hdr_fill = PatternFill(start_color="2E75B6", end_color="2E75B6", fill_type="solid")
    cust_hdr_fill = PatternFill(start_color="0284C7", end_color="0284C7", fill_type="solid")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    reg_font = Font(name="Calibri", size=11)
    input_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    calc_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    cust_fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
    thin = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    _set_safe_text(ws.cell(row=1, column=1), f"{folder_label} — Stock Bottles, Buffers & Loading Dyes")
    ws.cell(row=1, column=1).font = title_f
    _set_safe_text(
        ws.cell(row=2, column=1),
        "Log large-scale buffers (10X TBE, 10X PBS), 10% APS, 0.5 M EDTA, or 6X loading dyes. Add extra columns to the right anytime.",
    )
    ws.cell(row=2, column=1).font = note_f

    from .lab_users import get_active_user
    active_u = get_active_user(db_path=registry_db_path)
    _set_safe_text(ws.cell(row=3, column=1), "Default Maker / Owner:")
    ws.cell(row=3, column=1).font = Font(name="Calibri", size=10, bold=True)
    _set_safe_text(ws.cell(row=3, column=2), active_u.user_id if active_u else "")
    _set_safe_text(ws.cell(row=3, column=3), "Default Communal:")
    ws.cell(row=3, column=3).font = Font(name="Calibri", size=10, bold=True)
    _set_safe_text(ws.cell(row=3, column=4), "Yes")

    reagents_norm = [_coerce_tube_obj(r) for r in (existing_reagents or ())]
    custom_keys: List[str] = []
    for item in reagents_norm:
        for k, _ in item.custom_fields:
            if k not in custom_keys:
                custom_keys.append(k)
    custom_headers = custom_keys if custom_keys else ["Custom Field 1 (Rename Me)", "Custom Field 2 (Rename Me)"]

    headers: List[Tuple[str, str]] = [
        ("tube_id", "Reagent ID / Bottle #"),
        ("status", "Status"),
        ("freezer_location", "Storage Location (Bench / 4C Fridge / -20C / Cabinet)"),
        ("rack_or_shelf", "Shelf / Rack"),
        ("sample_type", "Category / Type"),
        ("sample_name", "Reagent Name or Acronym (e.g. APS, EDTA, 10X TBE)"),
        ("alt_names", "Alternate Names (| separated)"),
        ("tube_type", "Container / Bottle Size"),
        ("volume", "Volume"),
        ("vol_unit", "Vol Unit (uL/mL/L)"),
        ("conc", "Concentration"),
        ("conc_unit", "Conc Unit (% w/v, % v/v, X, M, mM, mg/mL, U/uL)"),
        ("ph", "pH"),
        ("ph_temp_c", "pH Temp (C)"),
        ("composition", "Composition / Recipe Summary"),
        ("date_made", "Date Made"),
        ("expiration_date", "Expiration Date"),
        ("vendor", "Commercial / Vendor"),
        ("reference_number", "Catalog / Lot #"),
        ("cycle_number", "Cycle / Batch #"),
        ("manual_mw", "Manual MW (Da)"),
        ("eff_mw", "Effective MW (Da)"),
        ("solute_mass_g", "Solute Mass (g) [% w/v or M]"),
        ("est_molarity_m", "Est. Molarity (M)"),
        ("work_1x_ml", "Est. 1X Working Vol (mL)"),
        ("load_buf_ul", "Loading Buf uL / 10uL Sample"),
        ("owner_id", "Owner / Maker"),
        ("is_communal", "Communal?"),
        ("notes", "Notes"),
    ]
    for ck in custom_headers:
        headers.append((f"custom:{ck}", ck))

    col_map: Dict[str, str] = {}
    calc_keys = {"eff_mw", "solute_mass_g", "est_molarity_m", "work_1x_ml", "load_buf_ul"}
    input_keys = {"sample_name", "volume", "conc", "composition", "ph"}

    for c_idx, (key, title) in enumerate(headers, start=1):
        col_map[key] = get_column_letter(c_idx)
        c = ws.cell(row=4, column=c_idx, value=title)
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", wrap_text=True)
        if key in calc_keys:
            c.fill = calc_hdr_fill
        elif key.startswith("custom:"):
            c.fill = cust_hdr_fill
        else:
            c.fill = hdr_fill

    total_rows = max(rows, len(reagents_norm) + 20)
    last_row = 4 + total_rows
    c_name = col_map["sample_name"]
    c_vol = col_map["volume"]
    c_vunit = col_map["vol_unit"]
    c_conc = col_map["conc"]
    c_cunit = col_map["conc_unit"]
    c_man_mw = col_map["manual_mw"]
    c_eff_mw = col_map["eff_mw"]
    cat_sheet = "Sequence_Resource_Catalog"

    for offset in range(total_rows):
        r = 5 + offset
        item = reagents_norm[offset] if offset < len(reagents_norm) else None
        cf_map = item.custom_fields_dict() if item else {}

        vol_display: Any = ""
        if item and item.volume_ul is not None:
            vol_display = item.volume_in_unit

        cat_mw_lookup = _build_catalog_lookup_formula(cat_sheet, cat_end, c_name, r, target_col="$I")
        has_cat_mw = f"N(IFERROR({cat_mw_lookup},0))>0"
        vol_ml_expr = f"IF({c_vunit}{r}=\"L\",{c_vol}{r}*1000,IF({c_vunit}{r}=\"uL\",{c_vol}{r}/1000,{c_vol}{r}))"

        row_vals: Dict[str, Any] = {
            "tube_id": item.tube_id if item else f"R-{offset + 1:03d}",
            "status": item.effective_status if item else "Active",
            "freezer_location": (item.freezer_location or "") if item else "",
            "rack_or_shelf": (item.rack_or_shelf or "") if item else "",
            "sample_type": (item.sample_type or "") if item else "",
            "sample_name": item.sample_name if item else "",
            "alt_names": " | ".join(item.alt_names) if item else "",
            "tube_type": (item.tube_type or "") if item else "",
            "volume": vol_display,
            "vol_unit": item.volume_unit if item else "mL",
            "conc": item.concentration_value if (item and item.concentration_value is not None) else "",
            "conc_unit": (item.concentration_unit or "") if item else "",
            "ph": item.ph if (item and item.ph is not None) else "",
            "ph_temp_c": item.ph_temp_c if (item and item.ph_temp_c is not None) else "",
            "composition": (item.composition_summary or item.buffer_or_solvent or "") if item else "",
            "date_made": (item.date_made or "") if item else "",
            "expiration_date": (item.expiration_date or "") if item else "",
            "vendor": (item.vendor or "") if item else "",
            "reference_number": (item.reference_number or item.lot_number or "") if item else "",
            "cycle_number": (item.cycle_number or "") if item else "",
            "manual_mw": item.mw_da if (item and item.mw_da is not None) else "",
            "owner_id": (item.owner_id or "") if (item and item.owner_id and (not active_u or item.owner_id != active_u.user_id)) else "",
            "is_communal": ("Yes" if item.is_communal else "No") if item else "",
            "notes": (item.notes or "") if item else "",
            "eff_mw": (
                f"=IF(TRIM({c_name}{r})=\"\",\"\",IF(ISNUMBER({c_man_mw}{r}),{c_man_mw}{r},"
                f"IF({has_cat_mw},{cat_mw_lookup},\"\")))"
            ),
            "solute_mass_g": (
                f"=IF(OR(NOT(ISNUMBER({c_conc}{r})),NOT(ISNUMBER({c_vol}{r}))),\"\","
                f"IF(OR({c_cunit}{r}=\"%\",{c_cunit}{r}=\"% w/v\"),ROUND(({c_conc}{r}/100)*({vol_ml_expr}),4),"
                f"IF(OR({c_cunit}{r}=\"mg/mL\",{c_cunit}{r}=\"g/L\"),ROUND(({c_conc}{r}*({vol_ml_expr}))/1000,4),"
                f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,{c_cunit}{r}=\"M\"),ROUND({c_conc}{r}*({vol_ml_expr}/1000)*{c_eff_mw}{r},4),"
                f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,{c_cunit}{r}=\"mM\"),ROUND(({c_conc}{r}/1000)*({vol_ml_expr}/1000)*{c_eff_mw}{r},4),\"\")))))"
            ),
            "est_molarity_m": (
                f"=IF(NOT(ISNUMBER({c_conc}{r})),\"\","
                f"IF({c_cunit}{r}=\"M\",{c_conc}{r},"
                f"IF({c_cunit}{r}=\"mM\",{c_conc}{r}/1000,"
                f"IF({c_cunit}{r}=\"uM\",{c_conc}{r}/1000000,"
                f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,OR({c_cunit}{r}=\"%\",{c_cunit}{r}=\"% w/v\")),ROUND(({c_conc}{r}*10)/{c_eff_mw}{r},4),"
                f"IF(AND(ISNUMBER({c_eff_mw}{r}),{c_eff_mw}{r}>0,OR({c_cunit}{r}=\"mg/mL\",{c_cunit}{r}=\"g/L\")),ROUND({c_conc}{r}/{c_eff_mw}{r},4),\"\"))))))"
            ),
            "work_1x_ml": (
                f"=IF(AND(ISNUMBER({c_conc}{r}),{c_cunit}{r}=\"X\",ISNUMBER({c_vol}{r})),"
                f"ROUND(({vol_ml_expr})*{c_conc}{r},2),\"\")"
            ),
            "load_buf_ul": (
                f"=IF(AND(ISNUMBER({c_conc}{r}),{c_cunit}{r}=\"X\",{c_conc}{r}>1),"
                f"ROUND(10/({c_conc}{r}-1),2),\"\")"
            ),
        }
        for ck in custom_headers:
            row_vals[f"custom:{ck}"] = cf_map.get(ck, "")

        for c_idx, (key, _) in enumerate(headers, start=1):
            val = row_vals.get(key, "")
            cell = ws.cell(row=r, column=c_idx)
            if key in calc_keys and isinstance(val, str) and val.startswith("="):
                cell.value = val
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.value = val
            else:
                _set_safe_text(cell, val)
            cell.font = reg_font
            cell.border = thin
            if key in calc_keys:
                cell.fill = calc_fill
            elif key.startswith("custom:"):
                cell.fill = cust_fill
            elif key in input_keys:
                cell.fill = input_fill

    for key, list_name in [
        ("status", "Statuses"),
        ("freezer_location", "Storage_Locations"),
        ("sample_type", "Sample_Types"),
        ("tube_type", "Tube_Types"),
        ("vol_unit", "Volume_Units"),
        ("conc_unit", "Conc_Units"),
        ("is_communal", "Yes_No"),
    ]:
        cl = col_map.get(key)
        if cl and list_name in dropdown_ranges:
            dv = DataValidation(type="list", formula1=f"={dropdown_ranges[list_name]}", allow_blank=True)
            ws.add_data_validation(dv)
            dv.add(f"{cl}5:{cl}{last_row}")

    ws.freeze_panes = "G5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{last_row}"
    _configure_print_setup(ws, orientation="landscape", title_rows="1:4", fit_to_width=1, fit_to_height=0)
    _autofit_columns(ws, min_width=12, padding=2)

    # Tab 2: Buffer_Compositions (live scalable multi-component recipe calculator)
    ws_comp = wb.create_sheet(title="Buffer_Compositions")
    ws_comp.views.sheetView[0].showGridLines = True
    ws_comp.sheet_properties.tabColor = "2563EB"
    ws_comp.cell(row=1, column=1, value="Scalable Large-Scale Buffer & Loading Dye Formulations").font = title_f
    ws_comp.cell(row=2, column=1, value="Change Target Prep Volume (mL) in yellow cell B4 (e.g. 1000, 2000, 4000) to scale every recipe automatically.").font = note_f
    ws_comp.cell(row=4, column=1, value="Target Prep Volume (mL):").font = Font(name="Calibri", size=11, bold=True)
    vol_in = ws_comp.cell(row=4, column=2, value=1000.0)
    vol_in.fill = input_fill
    vol_in.font = Font(name="Calibri", size=11, bold=True)

    comp_headers = [
        "Buffer / Stock Name", "Acronym", "Default pH", "Component", "Comp. Acronym",
        "Target Conc", "Unit", "Component MW (Da)", "Required Mass (g)", "Required Liquid Vol (mL)",
    ]
    for c_idx, h in enumerate(comp_headers, start=1):
        c = ws_comp.cell(row=6, column=c_idx, value=h)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center")

    comp_entries: List[Tuple[str, str, Optional[float], ReagentComponent]] = []
    resolved_comp_db = _resolve_registry_db_path(registry_db_path)
    if resolved_comp_db:
        reg = LabResourceRegistry(resolved_comp_db)
        for item in reg.search_catalog(""):
            comps = reg.get_resource_components(item["name"])
            for cp in comps:
                comp_entries.append((item["name"], item.get("acronym") or "", item.get("ph"), cp))
    if not comp_entries:
        for key, spec in get_effective_reagent_acronyms().items():
            for cp_dict in spec.get("components", ()):
                cp = ReagentComponent(**cp_dict)
                comp_entries.append((str(spec.get("name") or key), str(spec.get("acronym") or key), spec.get("ph"), cp))

    for idx, (buf_name, buf_acr, buf_ph, cp) in enumerate(comp_entries, start=7):
        _set_safe_text(ws_comp.cell(row=idx, column=1), buf_name)
        _set_safe_text(ws_comp.cell(row=idx, column=2), buf_acr)
        ws_comp.cell(row=idx, column=3, value=buf_ph if buf_ph is not None else "")
        _set_safe_text(ws_comp.cell(row=idx, column=4), cp.component_name)
        _set_safe_text(ws_comp.cell(row=idx, column=5), cp.component_acronym or "")
        ws_comp.cell(row=idx, column=6, value=cp.conc_value if cp.conc_value is not None else "")
        _set_safe_text(ws_comp.cell(row=idx, column=7), cp.conc_unit or "")
        ws_comp.cell(row=idx, column=8, value=cp.mw_da if cp.mw_da is not None else "")
        mass_cell = ws_comp.cell(
            row=idx,
            column=9,
            value=(
                f"=IF(OR(G{idx}=\"%\",G{idx}=\"% w/v\"),ROUND((F{idx}/100)*$B$4,4),"
                f"IF(OR(G{idx}=\"mg/mL\",G{idx}=\"g/L\"),ROUND((F{idx}*$B$4)/1000,4),"
                f"IF(AND(ISNUMBER(H{idx}),G{idx}=\"M\"),ROUND(F{idx}*($B$4/1000)*H{idx},4),"
                f"IF(AND(ISNUMBER(H{idx}),G{idx}=\"mM\"),ROUND((F{idx}/1000)*($B$4/1000)*H{idx},4),\"\"))))"
            ),
        )
        mass_cell.fill = calc_fill
        vol_cell = ws_comp.cell(
            row=idx,
            column=10,
            value=f"=IF(G{idx}=\"% v/v\",ROUND((F{idx}/100)*$B$4,4),\"\")",
        )
        vol_cell.fill = calc_fill
        for c_i in range(1, 11):
            ws_comp.cell(row=idx, column=c_i).font = reg_font
            ws_comp.cell(row=idx, column=c_i).border = thin

    _configure_print_setup(ws_comp, orientation="landscape", title_rows="1:6", fit_to_width=1, fit_to_height=0)
    _autofit_columns(ws_comp, min_width=11, padding=2)
    return ws, ws_comp


def generate_general_reagents_sheet(
    output_path: str,
    folder_label: str = "General Lab Reagents & Buffers",
    rows: int = 100,
    existing_reagents: Optional[Sequence[Any]] = None,
    registry_db_path: Optional[str] = None,
    colorblind_safe: bool = False,
) -> str:
    """Generate dedicated General Reagents & Large-Scale Buffers Excel workbook."""
    _require_openpyxl()
    wb = openpyxl.Workbook()
    try:
        dropdowns = _build_hidden_dropdown_sheet(wb)
        from .lab_users import get_active_user
        active_u = get_active_user(db_path=registry_db_path)
        _build_hidden_meta_sheet(
            wb,
            {
                "schema_version": "1.6.0",
                "sheet_kind": "general_reagents",
                "box_label": folder_label,
                "freezer_name": "General Reagents",
                "colorblind_safe": colorblind_safe,
                "default_maker_id": active_u.user_id if active_u else "",
                "default_owner_id": active_u.user_id if active_u else "",
                "default_communal": "Yes",
            },
        )
        cat_rows = _load_catalog_rows(registry_db_path)
        cat_end = _build_catalog_sheet(wb, cat_rows)
        _populate_general_reagents_tabs(
            wb,
            dropdown_ranges=dropdowns,
            cat_end=cat_end,
            folder_label=folder_label,
            rows=rows,
            existing_reagents=existing_reagents,
            registry_db_path=registry_db_path,
            is_active=True,
        )
        _build_start_here_tab(wb, colorblind_safe=colorblind_safe)
        target = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        wb.save(target)
        return target
    finally:
        wb.close()


def generate_general_reagents_sheet_bytes(**kwargs: Any) -> bytes:
    """In-memory bytes variant of generate_general_reagents_sheet()."""
    _require_openpyxl()
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = os.path.join(tmpdir, "General_Reagents_and_Buffers.xlsx")
        generate_general_reagents_sheet(out_path, **kwargs)
        with open(out_path, "rb") as f:
            return f.read()


def _coerce_box_spec(item: Union[FreezerBoxSpec, Dict[str, Any]]) -> FreezerBoxSpec:
    if isinstance(item, FreezerBoxSpec):
        return item
    if "slots" in item and ("rows" not in item or "cols" not in item):
        return FreezerBoxSpec.from_slot_count(
            box_label=str(item.get("box_label") or item.get("name") or "Box"),
            freezer_name=str(item.get("freezer_name") or item.get("freezer") or "Freezer 1"),
            slots=int(item.get("slots") or 81),
            color_tag=str(item.get("color_tag") or item.get("color") or "blue"),
            box_id=item.get("box_id"),
            rack_or_shelf=item.get("rack_or_shelf") or item.get("shelf"),
            storage_temp=item.get("storage_temp"),
            tube_type=item.get("tube_type"),
            description=item.get("description"),
            box_type=item.get("box_type"),
        )
    return FreezerBoxSpec.from_dict(item)


def generate_mass_box_logging_sheets(
    box_specs: Sequence[Union[FreezerBoxSpec, Dict[str, Any]]],
    output_dir: str,
    mode: str = "per_box",
    include_sequence_column: bool = True,
    include_general_reagents_folder: bool = True,
    tubes_by_box: Optional[Dict[str, Sequence[Any]]] = None,
    general_reagents: Optional[Sequence[Any]] = None,
    registry_db_path: Optional[str] = None,
    colorblind_safe: bool = False,
    calc_method: Optional[str] = None,
) -> Dict[str, Any]:
    """Mass-generate per-box workbooks + General_Reagents folder + Master_Freezer_Index, or a combined workbook."""
    _require_openpyxl()
    resolved_calc = resolve_calculation_method(calc_method)
    specs = [_coerce_box_spec(b) for b in box_specs]
    mode_norm = (mode or "per_box").strip().lower()
    if mode_norm not in ("per_box", "combined"):
        raise ValueError(f"Unsupported mode {mode!r}; expected 'per_box' or 'combined'")

    tubes_map = tubes_by_box or {}

    if mode_norm == "per_box":
        out_root = os.path.abspath(output_dir)
        os.makedirs(out_root, exist_ok=True)
        generated_files: List[str] = []
        used_names: set = set()

        for spec in specs:
            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{spec.freezer_name}_{spec.box_label}").strip("_")
            cand = safe_stem
            idx = 2
            while cand.lower() in used_names:
                cand = f"{safe_stem}_{idx}"
                idx += 1
            used_names.add(cand.lower())
            fpath = os.path.join(out_root, f"{cand}.xlsx")
            box_tubes = tubes_map.get(spec.box_id) or tubes_map.get(spec.box_label) or ()
            generate_box_logging_sheet(
                output_path=fpath,
                box_spec=spec,
                include_sequence_column=include_sequence_column,
                existing_tubes=box_tubes,
                registry_db_path=registry_db_path,
                colorblind_safe=colorblind_safe,
                calc_method=resolved_calc,
            )
            generated_files.append(fpath)

        reagents_file: Optional[str] = None
        if include_general_reagents_folder:
            reagents_dir = os.path.join(out_root, "General_Reagents")
            os.makedirs(reagents_dir, exist_ok=True)
            reagents_file = os.path.join(reagents_dir, "General_Reagents_and_Buffers.xlsx")
            generate_general_reagents_sheet(
                output_path=reagents_file,
                existing_reagents=general_reagents,
                registry_db_path=registry_db_path,
                colorblind_safe=colorblind_safe,
            )
            generated_files.append(reagents_file)

        # Build Master_Freezer_Index.xlsx with clickable relative hyperlinks
        index_path = os.path.join(out_root, "Master_Freezer_Index.xlsx")
        wb_idx = openpyxl.Workbook()
        try:
            ws = wb_idx.active
            ws.title = "Master_Freezer_Index"
            ws.views.sheetView[0].showGridLines = True
            ws.cell(row=1, column=1, value="BioLabCalc Master Freezer & Reagent Workbook Index").font = TITLE_FONT
            headers = ["Box / Folder", "Freezer / Location", "Color", "Grid / Slots", "Open Workbook"]
            for c_i, h in enumerate(headers, start=1):
                cell = ws.cell(row=3, column=c_i, value=h)
                cell.fill = NAVY_HEADER
                cell.font = WHITE_BOLD_FONT

            row_cursor = 4
            for spec, fpath in zip(specs, generated_files[: len(specs)]):
                rel = os.path.relpath(fpath, out_root).replace("\\", "/")
                _set_safe_text(ws.cell(row=row_cursor, column=1), spec.box_label)
                _set_safe_text(ws.cell(row=row_cursor, column=2), spec.freezer_name)
                _set_safe_text(ws.cell(row=row_cursor, column=3), spec.color_tag)
                _set_safe_text(ws.cell(row=row_cursor, column=4), f"{spec.rows}x{spec.cols} ({spec.rows * spec.cols})")
                ws.cell(row=row_cursor, column=5, value=f'=HYPERLINK("{rel}","Open {spec.box_label}")')
                row_cursor += 1

            if reagents_file:
                rel_r = os.path.relpath(reagents_file, out_root).replace("\\", "/")
                _set_safe_text(ws.cell(row=row_cursor, column=1), "General Lab Reagents & Buffers")
                _set_safe_text(ws.cell(row=row_cursor, column=2), "Bench / 4C / -20C / Cabinet")
                _set_safe_text(ws.cell(row=row_cursor, column=3), "teal")
                _set_safe_text(ws.cell(row=row_cursor, column=4), "Bottles & Carboys")
                ws.cell(row=row_cursor, column=5, value=f'=HYPERLINK("{rel_r}","Open General Reagents")')

            _configure_print_setup(ws, orientation="landscape", title_rows="1:3", fit_to_width=1, fit_to_height=0)
            _autofit_columns(ws, min_width=14, padding=3)
            wb_idx.save(index_path)
        finally:
            wb_idx.close()

        return {
            "mode": "per_box",
            "output_dir": out_root,
            "master_index_path": index_path,
            "general_reagents_path": reagents_file,
            "files": generated_files,
        }

    # mode == "combined"
    if str(output_dir).lower().endswith(".xlsx"):
        combined_path = os.path.abspath(output_dir)
        os.makedirs(os.path.dirname(combined_path), exist_ok=True)
    else:
        out_root = os.path.abspath(output_dir)
        os.makedirs(out_root, exist_ok=True)
        combined_path = os.path.join(out_root, "BioLabCalc_Combined_Freezer_Log.xlsx")

    wb = openpyxl.Workbook()
    try:
        ws_master = wb.active
        ws_master.title = "Master_Search_Index"
        ws_master.views.sheetView[0].showGridLines = True
        ws_master.cell(row=1, column=1, value="BioLabCalc Combined Freezer & Reagent Workbook").font = TITLE_FONT
        m_headers = ["Box Label", "Freezer", "Color", "Grid", "Log Sheet", "Map Sheet"]
        for c_i, h in enumerate(m_headers, start=1):
            c = ws_master.cell(row=3, column=c_i, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT

        dropdowns = _build_hidden_dropdown_sheet(wb)
        _build_hidden_meta_sheet(
            wb,
            {
                "schema_version": "1.6.0",
                "sheet_kind": "combined_boxes",
                "box_count": len(specs),
                "include_sequence_column": include_sequence_column,
            },
        )
        cat_rows = _load_catalog_rows(registry_db_path)
        cat_end = _build_catalog_sheet(wb, cat_rows)

        used_sheets = {
            "Master_Search_Index",
            "_Dropdown_Lists",
            "_BioLabCalc_Meta",
            "Sequence_Resource_Catalog",
            "General_Reagents_Log",
            "Buffer_Compositions",
        }

        for r_idx, spec in enumerate(specs, start=4):
            log_tab = _safe_sheet_name(f"Log_{spec.box_label}", used_sheets)
            map_tab = _safe_sheet_name(f"Map_{spec.box_label}", used_sheets)
            box_tubes = tubes_map.get(spec.box_id) or tubes_map.get(spec.box_label) or ()
            _populate_box_log_and_map_tabs(
                wb,
                box_spec=spec,
                dropdown_ranges=dropdowns,
                cat_end=cat_end,
                existing_tubes=box_tubes,
                include_sequence_column=include_sequence_column,
                log_title=log_tab,
                map_title=map_tab,
                is_active=False,
                colorblind_safe=colorblind_safe,
                calc_method=resolved_calc,
            )
            _set_safe_text(ws_master.cell(row=r_idx, column=1), spec.box_label)
            _set_safe_text(ws_master.cell(row=r_idx, column=2), spec.freezer_name)
            _set_safe_text(ws_master.cell(row=r_idx, column=3), spec.color_tag)
            _set_safe_text(ws_master.cell(row=r_idx, column=4), f"{spec.rows}x{spec.cols}")
            _set_safe_text(ws_master.cell(row=r_idx, column=5), log_tab)
            _set_safe_text(ws_master.cell(row=r_idx, column=6), map_tab)

        if include_general_reagents_folder:
            _populate_general_reagents_tabs(
                wb,
                dropdown_ranges=dropdowns,
                cat_end=cat_end,
                existing_reagents=general_reagents,
                registry_db_path=registry_db_path,
                is_active=False,
            )

        _build_start_here_tab(wb, colorblind_safe=colorblind_safe)
        _configure_print_setup(ws_master, orientation="landscape", title_rows="1:3", fit_to_width=1, fit_to_height=0)
        _autofit_columns(ws_master, min_width=14, padding=2)
        wb.save(combined_path)
    finally:
        wb.close()

    return {
        "mode": "combined",
        "output_path": combined_path,
        "files": [combined_path],
    }


def generate_mass_box_logging_sheets_bytes(
    box_specs: Sequence[Union[FreezerBoxSpec, Dict[str, Any]]],
    **kwargs: Any,
) -> bytes:
    """In-memory combined workbook bytes for REST download."""
    _require_openpyxl()
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        out_xlsx = os.path.join(tmpdir, "combined.xlsx")
        generate_mass_box_logging_sheets(box_specs, out_xlsx, mode="combined", **kwargs)
        with open(out_xlsx, "rb") as f:
            return f.read()


def export_tube_inventory_to_excel(
    inventory_or_tubes: Union[TubeInventory, Sequence[Any]],
    output_path: str,
    registry_db_path: Optional[str] = None,
) -> str:
    """Export an entire TubeInventory (preserving dynamic custom_fields) into a styled Excel workbook."""
    _require_openpyxl()
    if isinstance(inventory_or_tubes, TubeInventory):
        inv = inventory_or_tubes
    else:
        inv = TubeInventory(tubes=tuple(_coerce_tube_obj(t) for t in inventory_or_tubes))

    custom_keys: List[str] = []
    for t in inv.tubes:
        for k, _ in t.custom_fields:
            if k not in custom_keys:
                custom_keys.append(k)

    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.title = "Master_Tube_Log"
        ws.views.sheetView[0].showGridLines = True
        ws.cell(row=1, column=1, value="BioLabCalc Master Tube & Reagent Inventory").font = TITLE_FONT

        base_headers = [
            "Tube ID", "Status", "Sample Type", "Sample / Reagent Name", "Alt Names (| separated)",
            "Cycle / Round #", "Freezer / Location", "Rack / Shelf", "Box Label", "Box Color",
            "Slot", "Tube Type", "Volume", "Vol Unit", "Conc", "Conc Unit", "Effective MW (Da)",
            "pH", "pH Temp (C)", "Prep Scale", "Vendor", "Ref / Cat #", "Date Made",
            "Expiration Date", "Freeze-Thaw #", "Buffer / Composition", "Optional Inline Sequence",
            "Est. Amount (ng)", "Est. Moles (pmol)", "Est. Moles (nmol)", "Est. 1X Working Vol (mL)", "Loading Buf uL / 10uL Sample", "Notes",
        ]
        all_headers = base_headers + custom_keys
        for c_idx, h in enumerate(all_headers, start=1):
            c = ws.cell(row=3, column=c_idx, value=h)
            c.fill = CUSTOM_COL_FILL if c_idx > len(base_headers) else NAVY_HEADER
            c.font = BOLD_FONT if c_idx > len(base_headers) else WHITE_BOLD_FONT

        for r_idx, t in enumerate(inv.tubes, start=4):
            cf = t.custom_fields_dict()
            vals: List[Any] = [
                t.tube_id,
                t.effective_status,
                t.sample_type or "",
                t.sample_name,
                " | ".join(t.alt_names),
                t.cycle_number or "",
                t.freezer_location or "",
                t.rack_or_shelf or "",
                t.box_label or "",
                t.box_color or "",
                t.slot or "",
                t.tube_type or "",
                t.volume_in_unit if t.volume_in_unit is not None else "",
                t.volume_unit,
                t.concentration_value if t.concentration_value is not None else "",
                t.concentration_unit or "",
                t.effective_mw_da if t.effective_mw_da is not None else "",
                t.ph if t.ph is not None else "",
                t.ph_temp_c if t.ph_temp_c is not None else "",
                t.prep_scale or "",
                t.vendor or "",
                t.reference_number or "",
                t.date_made or "",
                t.expiration_date or "",
                t.freeze_thaw_cycles,
                t.composition_summary or t.buffer_or_solvent or "",
                t.sequence or "",
                t.total_amount_ng if t.total_amount_ng is not None else "",
                t.total_amount_pmol if t.total_amount_pmol is not None else "",
                t.total_amount_nmol if t.total_amount_nmol is not None else "",
                t.working_volume_1x_ml if t.working_volume_1x_ml is not None else "",
                t.loading_buffer_add_per_10ul_sample_ul if t.loading_buffer_add_per_10ul_sample_ul is not None else "",
                t.notes or "",
            ] + [cf.get(ck, "") for ck in custom_keys]

            for c_idx, v in enumerate(vals, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    cell.value = v
                else:
                    _set_safe_text(cell, v)
                cell.font = REGULAR_FONT
                cell.border = THIN_BORDER

        _configure_print_setup(ws, orientation="landscape", title_rows="1:3", fit_to_width=1, fit_to_height=0)
        _autofit_columns(ws, min_width=11, padding=2)

        # Summary_By_Box sheet
        ws_sum = wb.create_sheet(title="Summary_By_Box")
        ws_sum.views.sheetView[0].showGridLines = True
        ws_sum.cell(row=1, column=1, value="Inventory Summary by Freezer Box / Container").font = TITLE_FONT
        for c_idx, h in enumerate(["Box Label", "Freezer", "Color", "Tube Count"], start=1):
            c = ws_sum.cell(row=3, column=c_idx, value=h)
            c.fill = NAVY_HEADER
            c.font = WHITE_BOLD_FONT
        grouped: Dict[Tuple[str, str, str], int] = {}
        for t in inv.tubes:
            key = (t.box_label or "Unassigned", t.freezer_location or "Unspecified", t.box_color or "")
            grouped[key] = grouped.get(key, 0) + 1
        for r_idx, ((bl, frz, col), cnt) in enumerate(sorted(grouped.items()), start=4):
            _set_safe_text(ws_sum.cell(row=r_idx, column=1), bl)
            _set_safe_text(ws_sum.cell(row=r_idx, column=2), frz)
            _set_safe_text(ws_sum.cell(row=r_idx, column=3), col)
            ws_sum.cell(row=r_idx, column=4, value=cnt)
        _configure_print_setup(ws_sum, orientation="landscape", title_rows="1:3", fit_to_width=1, fit_to_height=0)
        _autofit_columns(ws_sum, min_width=14, padding=2)

        _build_hidden_dropdown_sheet(wb)
        _build_hidden_meta_sheet(wb, {"schema_version": "1.6.0", "sheet_kind": "master_export"})
        cat_rows = _load_catalog_rows(registry_db_path)
        _build_catalog_sheet(wb, cat_rows)

        target = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        wb.save(target)
        return target
    finally:
        wb.close()


def export_tube_inventory_to_excel_bytes(
    inventory_or_tubes: Union[TubeInventory, Sequence[Any]],
    registry_db_path: Optional[str] = None,
) -> bytes:
    """In-memory bytes variant of export_tube_inventory_to_excel()."""
    _require_openpyxl()
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = os.path.join(tmpdir, "inventory_export.xlsx")
        export_tube_inventory_to_excel(inventory_or_tubes, out_path, registry_db_path=registry_db_path)
        with open(out_path, "rb") as f:
            return f.read()


_HEADER_ALIASES: Dict[str, str] = {
    "slot": "slot",
    "slot / bottle": "slot",
    "tube id": "tube_id",
    "reagent id / bottle #": "tube_id",
    "box id": "box_id",
    "status": "status",
    "sample type": "sample_type",
    "category / type": "sample_type",
    "protein type": "protein_type",
    "sample / reagent name": "sample_name",
    "reagent name or acronym (e.g. aps, edta, 10x tbe)": "sample_name",
    "sample name": "sample_name",
    "alt names": "alt_names",
    "alt names (| separated)": "alt_names",
    "alternate names (| separated)": "alt_names",
    "cycle / round #": "cycle_number",
    "cycle / batch #": "cycle_number",
    "cycle #": "cycle_number",
    "volume": "volume",
    "volume (ul)": "volume_ul",
    "vol unit": "volume_unit",
    "vol unit (ul/ml/l)": "volume_unit",
    "conc": "concentration_value",
    "concentration": "concentration_value",
    "conc unit": "concentration_unit",
    "conc unit (% w/v, % v/v, x, m, mm, mg/ml, u/ul)": "concentration_unit",
    "optional inline sequence": "sequence",
    "optional inline sequence (dna/rna/aa)": "sequence",
    "sequence": "sequence",
    "sequence ref": "sequence_ref",
    "construct id": "construct_id",
    "buffer / solvent": "buffer_or_solvent",
    "buffer / composition": "composition_summary",
    "composition / recipe summary": "composition_summary",
    "composition": "composition_summary",
    "ph": "ph",
    "ph temp (c)": "ph_temp_c",
    "tube type": "tube_type",
    "container / bottle size": "tube_type",
    "prep scale": "prep_scale",
    "large scale?": "is_large_scale",
    "single band?": "is_purified_single_band",
    "commercial?": "is_commercial",
    "vendor": "vendor",
    "commercial / vendor": "vendor",
    "ref / cat #": "reference_number",
    "catalog / lot #": "reference_number",
    "lot #": "lot_number",
    "lot number": "lot_number",
    "date made": "date_made",
    "expiration date": "expiration_date",
    "freeze-thaw #": "freeze_thaw_cycles",
    "manual mw (da)": "mw_da",
    "manual length (bp/nt)": "length_bp",
    "owner / maker": "owner_id",
    "owner": "owner_id",
    "maker": "maker_id",
    "communal?": "is_communal",
    "communal": "is_communal",
    "notes": "notes",
    "box label": "box_label",
    "box color": "box_color",
    "freezer / location": "freezer_location",
    "storage location (bench / 4c fridge / -20c / cabinet)": "freezer_location",
    "rack / shelf": "rack_or_shelf",
    "shelf / rack": "rack_or_shelf",
}

_CALCULATED_IGNORE_HEADERS = {
    "mw source",
    "effective mw (da)",
    "est. amount (ng)",
    "est. amount (ug)",
    "est. moles (pmol)",
    "est. moles (nmol)",
    "est. molarity (um)",
    "est. conc (ng/ul)",
    "est. molarity (m)",
    "est. total units (u)",
    "est. 1x working vol (ml)",
    "loading buf ul / 10ul sample",
    "effective ph",
    "solute mass (g) [% w/v or m]",
}


def _read_excel_meta(wb: Any) -> Dict[str, str]:
    meta: Dict[str, str] = {}
    if "_BioLabCalc_Meta" in wb.sheetnames:
        ws_m = wb["_BioLabCalc_Meta"]
        for r in range(2, ws_m.max_row + 1):
            k = _sanitize_nullable_text(ws_m.cell(row=r, column=1).value)
            v = _sanitize_nullable_text(ws_m.cell(row=r, column=2).value)
            if k:
                meta[k] = v or ""
    return meta


def _parse_bool_cell(val: Any) -> Optional[bool]:
    s = _sanitize_nullable_text(val)
    if s is None:
        return None
    low = s.lower()
    if low in ("yes", "true", "1", "y"):
        return True
    if low in ("no", "false", "0", "n"):
        return False
    return None


def _read_combined_index_rows(wb: Any) -> Dict[str, Dict[str, str]]:
    """Map Log_<Box> sheet names to metadata from Master_Search_Index if present."""
    by_sheet: Dict[str, Dict[str, str]] = {}
    if "Master_Search_Index" not in wb.sheetnames:
        return by_sheet
    ws_idx = wb["Master_Search_Index"]
    for r in range(4, ws_idx.max_row + 1):
        box_label = _sanitize_nullable_text(ws_idx.cell(row=r, column=1).value)
        if not box_label:
            continue
        freezer = _sanitize_nullable_text(ws_idx.cell(row=r, column=2).value) or "Cryo Vault"
        color = _sanitize_nullable_text(ws_idx.cell(row=r, column=3).value) or "blue"
        grid = _sanitize_nullable_text(ws_idx.cell(row=r, column=4).value) or "9x9"
        log_tab = _sanitize_nullable_text(ws_idx.cell(row=r, column=5).value)
        if log_tab:
            by_sheet[log_tab] = {
                "box_label": box_label,
                "freezer_name": freezer,
                "box_color": color,
                "grid": grid,
            }
    return by_sheet


def _extract_box_specs_from_workbook(wb: Any) -> List[FreezerBoxSpec]:
    """Extract all FreezerBoxSpec definitions declared in an Excel workbook."""
    meta = _read_excel_meta(wb)
    specs: List[FreezerBoxSpec] = []
    seen: set = set()

    if meta.get("box_label") and meta.get("freezer_name"):
        if meta.get("sheet_kind") == "general_reagents":
            box_type, rows, cols = "general_reagents", 9, 9
        else:
            raw_rows = int(meta["rows"]) if str(meta.get("rows") or "").isdigit() else None
            raw_cols = int(meta["cols"]) if str(meta.get("cols") or "").isdigit() else None
            box_type, rows, cols = resolve_box_dimensions(
                box_type=meta.get("box_type") or None,
                rows=raw_rows,
                cols=raw_cols,
            )
        spec = FreezerBoxSpec(
            box_id=meta.get("box_id") or "",
            box_label=meta["box_label"],
            freezer_name=meta["freezer_name"],
            box_type=box_type,
            rows=rows,
            cols=cols,
            color_tag=meta.get("box_color") or "blue",
            rack_or_shelf=meta.get("rack_or_shelf") or None,
            storage_temp=meta.get("storage_temp") or None,
            default_maker_id=meta.get("default_maker_id") or None,
            default_owner_id=meta.get("default_owner_id") or meta.get("default_maker_id") or None,
            default_communal=_parse_bool_cell(meta.get("default_communal")) or False,
        )
        specs.append(spec)
        seen.add((spec.box_id, spec.box_label.lower()))

    for log_tab, row_info in _read_combined_index_rows(wb).items():
        _ = log_tab
        b_label = row_info["box_label"]
        if any(s[1] == b_label.lower() for s in seen):
            continue
        box_type, rows, cols = resolve_box_dimensions(box_type=row_info.get("grid") or "9x9")
        spec = FreezerBoxSpec(
            box_id="",
            box_label=b_label,
            freezer_name=row_info["freezer_name"],
            box_type=box_type,
            rows=rows,
            cols=cols,
            color_tag=row_info["box_color"],
        )
        specs.append(spec)
        seen.add((spec.box_id, spec.box_label.lower()))

    return specs


def _import_tubes_from_workbook(
    wb: Any,
    registry: Optional[LabResourceRegistry] = None,
) -> List[TubeRecord]:
    meta = _read_excel_meta(wb)
    combined_map = _read_combined_index_rows(wb)
    imported: List[TubeRecord] = []

    candidate_sheets = [
        name
        for name in wb.sheetnames
        if name == "Box_Log_Sheet"
        or name.startswith("Log_")
        or name in ("Master_Tube_Log", "Tube_Inventory", "Tube_Freezer_Inventory", "General_Reagents_Log")
    ]
    for sname in candidate_sheets:
        ws = wb[sname]
        sheet_info = combined_map.get(sname, {})
        # Locate header row (row 4 in box/reagent sheets, row 3 in Master_Tube_Log)
        header_row = None
        for r_cand in (4, 3, 1, 2):
            row_vals = [str(ws.cell(row=r_cand, column=c).value or "").strip() for c in range(1, ws.max_column + 1)]
            low_vals = {v.lower() for v in row_vals if v}
            if any(k in low_vals for k in ("sample / reagent name", "reagent name or acronym (e.g. aps, edta, 10x tbe)", "sample name")):
                header_row = r_cand
                break
        if header_row is None:
            continue

        sheet_default_maker = meta.get("default_maker_id") or meta.get("default_owner_id") or ""
        sheet_default_comm_raw = meta.get("default_communal")
        if str(ws.cell(row=3, column=1).value or "").strip().lower().startswith("default maker"):
            r3_maker = _sanitize_nullable_text(ws.cell(row=3, column=2).value)
            if r3_maker:
                sheet_default_maker = r3_maker
        if str(ws.cell(row=3, column=3).value or "").strip().lower().startswith("default communal"):
            r3_comm = _sanitize_nullable_text(ws.cell(row=3, column=4).value)
            if r3_comm:
                sheet_default_comm_raw = r3_comm
        sheet_default_comm = _parse_bool_cell(sheet_default_comm_raw)

        col_defs: List[Tuple[int, str, str]] = []
        for c_idx in range(1, ws.max_column + 1):
            raw_hdr = _sanitize_nullable_text(ws.cell(row=header_row, column=c_idx).value)
            if not raw_hdr:
                continue
            low = raw_hdr.lower()
            if low in _CALCULATED_IGNORE_HEADERS:
                continue
            mapped = _HEADER_ALIASES.get(low)
            if mapped:
                col_defs.append((c_idx, mapped, raw_hdr))
            else:
                col_defs.append((c_idx, f"custom:{raw_hdr}", raw_hdr))

        for r_idx in range(header_row + 1, ws.max_row + 1):
            row_data: Dict[str, Any] = {}
            custom_fields: Dict[str, Any] = {}
            for c_idx, key, raw_hdr in col_defs:
                cell_val = ws.cell(row=r_idx, column=c_idx).value
                if isinstance(cell_val, str) and cell_val.startswith("="):
                    continue
                if key.startswith("custom:"):
                    clean_v = _sanitize_nullable_text(cell_val) if isinstance(cell_val, str) else cell_val
                    if clean_v is not None and clean_v != "":
                        ck_name = "Custom Field 1" if raw_hdr == "Custom Field 1 (Rename Me)" else (
                            "Custom Field 2" if raw_hdr == "Custom Field 2 (Rename Me)" else raw_hdr
                        )
                        custom_fields[ck_name] = clean_v
                else:
                    row_data[key] = cell_val

            sname_val = _sanitize_nullable_text(row_data.get("sample_name"))
            if not sname_val:
                continue

            # Auto-parse lab shorthand when concentration is omitted
            shorthand = parse_reagent_shorthand(sname_val)
            conc_val = row_data.get("concentration_value")
            conc_unit = _sanitize_nullable_text(row_data.get("concentration_unit"))
            ph_val = row_data.get("ph")
            if (conc_val is None or str(conc_val).strip() == "") and shorthand.get("conc_value") is not None:
                conc_val = shorthand["conc_value"]
                conc_unit = conc_unit or shorthand["conc_unit"]
            if (ph_val is None or str(ph_val).strip() == "") and shorthand.get("ph") is not None:
                ph_val = shorthand["ph"]
            auto_cycle = shorthand.get("cycle_number")
            auto_frac = shorthand.get("fraction_point")
            if auto_frac:
                custom_fields.setdefault("fraction_point", auto_frac)
            cycle_val = _sanitize_nullable_text(row_data.get("cycle_number"))
            if not cycle_val and (auto_cycle or auto_frac):
                cycle_val = " ".join(part for part in (auto_cycle, auto_frac) if part)

            slot_val = _sanitize_nullable_text(row_data.get("slot"))
            box_id = _sanitize_nullable_text(row_data.get("box_id")) or meta.get("box_id")
            box_label = (
                _sanitize_nullable_text(row_data.get("box_label"))
                or sheet_info.get("box_label")
                or meta.get("box_label")
            )
            if sname == "General_Reagents_Log" and not box_label:
                box_label = "General Reagents"
            elif sname.startswith("Log_") and not box_label:
                box_label = sname[4:]
            tube_id = _sanitize_nullable_text(row_data.get("tube_id")) or (
                f"{box_id or box_label or 'box'}_{slot_val}" if slot_val else ""
            )

            construct_id_val = _sanitize_nullable_text(row_data.get("construct_id"))
            if construct_id_val:
                custom_fields.setdefault("construct_id", construct_id_val)
            seq_ref_val = _sanitize_nullable_text(row_data.get("sequence_ref")) or construct_id_val

            vol_unit = _sanitize_nullable_text(row_data.get("volume_unit")) or "uL"
            payload: Dict[str, Any] = {
                "tube_id": tube_id,
                "sample_name": sname_val,
                "sample_type": row_data.get("sample_type"),
                "protein_type": row_data.get("protein_type"),
                "alt_names": row_data.get("alt_names"),
                "cycle_number": cycle_val,
                "sequence": row_data.get("sequence"),
                "sequence_ref": seq_ref_val,
                "box_id": box_id,
                "box_label": box_label,
                "box_color": _sanitize_nullable_text(row_data.get("box_color")) or sheet_info.get("box_color") or meta.get("box_color"),
                "freezer_location": _sanitize_nullable_text(row_data.get("freezer_location")) or sheet_info.get("freezer_name") or meta.get("freezer_name"),
                "rack_or_shelf": _sanitize_nullable_text(row_data.get("rack_or_shelf")) or meta.get("rack_or_shelf"),
                "slot": slot_val,
                "tube_type": row_data.get("tube_type"),
                "volume": row_data.get("volume"),
                "volume_ul": row_data.get("volume_ul"),
                "volume_unit": vol_unit,
                "concentration_value": conc_val,
                "concentration_unit": conc_unit,
                "mw_da": row_data.get("mw_da"),
                "length_bp": row_data.get("length_bp"),
                "buffer_or_solvent": row_data.get("buffer_or_solvent"),
                "composition_summary": row_data.get("composition_summary"),
                "ph": ph_val,
                "ph_temp_c": row_data.get("ph_temp_c"),
                "prep_scale": row_data.get("prep_scale"),
                "is_large_scale": _parse_bool_cell(row_data.get("is_large_scale")),
                "is_purified_single_band": _parse_bool_cell(row_data.get("is_purified_single_band")),
                "is_commercial": _parse_bool_cell(row_data.get("is_commercial")),
                "vendor": row_data.get("vendor"),
                "reference_number": row_data.get("reference_number"),
                "lot_number": row_data.get("lot_number"),
                "date_made": row_data.get("date_made"),
                "expiration_date": row_data.get("expiration_date"),
                "freeze_thaw_cycles": row_data.get("freeze_thaw_cycles") or 0,
                "maker_id": _sanitize_nullable_text(row_data.get("maker_id")) or _sanitize_nullable_text(row_data.get("owner_id")) or (sheet_default_maker or None),
                "owner_id": _sanitize_nullable_text(row_data.get("owner_id")) or (sheet_default_maker or None),
                "is_communal": (
                    _parse_bool_cell(row_data.get("is_communal"))
                    if _parse_bool_cell(row_data.get("is_communal")) is not None
                    else sheet_default_comm
                ),
                "notes": row_data.get("notes"),
                "status": row_data.get("status"),
                "custom_fields": custom_fields,
            }
            tube = TubeRecord.from_dict(payload)
            tube = enrich_from_registry(tube, registry=registry)
            imported.append(tube)
    return imported


def _auto_register_tube_sequences(reg: LabResourceRegistry, tubes: Sequence[TubeRecord]) -> int:
    """Upsert nucleotide/protein sequences from imported tubes into LabResourceRegistry."""
    registered = 0
    for t in tubes:
        if not t.sequence:
            continue
        stype_low = (t.sample_type or "").lower()
        if any(tok in stype_low for tok in ("protein", "enzyme", "antibody")):
            reg.upsert_protein(
                ProteinEntry(
                    name=t.sample_name,
                    alt_names=t.alt_names,
                    protein_type=t.protein_type or t.sample_type or "Enzyme",
                    sequence=t.sequence,
                    mw_kda=round(t.effective_mw_da / 1000.0, 3) if t.effective_mw_da else None,
                    mw_da=t.effective_mw_da,
                    default_conc_value=t.concentration_value,
                    default_conc_unit=t.concentration_unit,
                    buffer_composition=t.composition_summary or t.buffer_or_solvent,
                    ph=t.ph,
                    is_commercial=bool(t.is_commercial),
                    vendor=t.vendor,
                    reference_number=t.reference_number,
                    custom_fields=t.custom_fields,
                    notes=t.notes,
                )
            )
        else:
            reg.upsert_sequence(
                SequenceEntry(
                    name=t.sample_name,
                    alt_names=t.alt_names,
                    biomolecule_type=t.sample_type or "DNA",
                    cycle_number=t.cycle_number,
                    sequence=t.sequence,
                    vendor=t.vendor,
                    reference_number=t.reference_number,
                    custom_fields=t.custom_fields,
                    notes=t.notes,
                )
            )
        registered += 1
    return registered


def parse_excel_inventory(
    input_path: str,
    registry_db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse both FreezerBoxSpec metadata and TubeRecord rows from an Excel workbook."""
    _require_openpyxl()
    if not input_path or "\n" in input_path or len(input_path) >= 255:
        raise ValueError("Invalid Excel path")
    if not Path(input_path).is_file():
        raise FileNotFoundError(f"Excel file not found: {input_path}")
    resolved_db = _resolve_registry_db_path(registry_db_path)
    reg = LabResourceRegistry(resolved_db) if resolved_db else None
    wb = openpyxl.load_workbook(input_path, data_only=False)
    try:
        return {
            "boxes": _extract_box_specs_from_workbook(wb),
            "tubes": _import_tubes_from_workbook(wb, registry=reg),
        }
    finally:
        wb.close()


def parse_excel_inventory_bytes(
    xlsx_bytes: bytes,
    registry_db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse both FreezerBoxSpec metadata and TubeRecord rows from raw .xlsx bytes."""
    _require_openpyxl()
    resolved_db = _resolve_registry_db_path(registry_db_path)
    reg = LabResourceRegistry(resolved_db) if resolved_db else None
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    try:
        return {
            "boxes": _extract_box_specs_from_workbook(wb),
            "tubes": _import_tubes_from_workbook(wb, registry=reg),
        }
    finally:
        wb.close()


def batch_import_tubes_from_excel(
    input_path: str,
    registry_db_path: Optional[str] = None,
) -> List[TubeRecord]:
    """Import tubes and reagents (including custom columns and shorthand) from an Excel workbook."""
    return parse_excel_inventory(input_path, registry_db_path=registry_db_path)["tubes"]


def batch_import_tubes_from_excel_bytes(
    xlsx_bytes: bytes,
    registry_db_path: Optional[str] = None,
) -> List[TubeRecord]:
    """Import tubes from raw .xlsx bytes."""
    return parse_excel_inventory_bytes(xlsx_bytes, registry_db_path=registry_db_path)["tubes"]


def batch_import_directory_of_excel_sheets(
    directory_path: str,
    existing_inventory: Optional[TubeInventory] = None,
    conflict_policy: str = "upsert",
    auto_register_sequences: bool = False,
    registry_db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Recursively walk a folder (including General_Reagents/) and re-ingest all box/reagent Excel sheets."""
    _require_openpyxl()
    if not directory_path or "\n" in directory_path or len(directory_path) >= 255:
        raise ValueError("Invalid directory_path")
    root = Path(directory_path)
    if not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {directory_path}")

    reg = LabResourceRegistry(registry_db_path) if (registry_db_path or auto_register_sequences) else None
    inv = existing_inventory or TubeInventory()
    files_imported: List[str] = []
    all_tubes: List[TubeRecord] = []

    for dirpath, _, filenames in os.walk(str(root)):
        for fname in sorted(filenames):
            if not fname.lower().endswith(".xlsx"):
                continue
            if fname.startswith("~$") or fname == "Master_Freezer_Index.xlsx":
                continue
            fpath = os.path.join(dirpath, fname)
            parsed = parse_excel_inventory(fpath, registry_db_path=registry_db_path)
            for box_spec in parsed["boxes"]:
                inv = inv.add_box(box_spec)
            all_tubes.extend(parsed["tubes"])
            files_imported.append(fpath)

    inv, merge_stats = inv.merge_tubes(all_tubes, conflict_policy=conflict_policy)

    registered_sequences = 0
    if auto_register_sequences and reg is not None:
        registered_sequences = _auto_register_tube_sequences(reg, all_tubes)

    return {
        "inventory": inv,
        "files_imported": files_imported,
        "tubes_imported": len(all_tubes),
        "stats": merge_stats,
        "registered_sequences": registered_sequences,
    }
