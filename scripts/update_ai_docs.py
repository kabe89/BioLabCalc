#!/usr/bin/env python3
"""update_ai_docs.py — Auto-synchronizer for .ai_docs/CLI_AND_MODULE_MAP.md.

Inspects:
1. `src/biolabcalc/cli.py` for all registered subparsers and their handler functions.
2. `src/biolabcalc/*.py` for all 37 core computational, structural, and workflow modules.

Supports:
- Default mode: Writes the synchronized document to `.ai_docs/CLI_AND_MODULE_MAP.md`.
- `--check` mode: Exits with 0 if `.ai_docs/CLI_AND_MODULE_MAP.md` is strictly in sync,
  or exits with 1 if drift or missing commands/modules are detected.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Known subcommand mapping metadata
SUBCOMMAND_METADATA = {
    "start": ("biolabcalc.cli", "handle_start", "print_quick_start_menu, handle_start"),
    "dilute": ("biolabcalc.easy", "handle_dilute", "dilute(c1, c2, v2)"),
    "wizard": ("biolabcalc.cli", "handle_wizard", "run_wizard()"),
    "interactive": ("biolabcalc.cli", "handle_wizard", "run_wizard() (alias for wizard)"),
    "mw": ("biolabcalc.molecular_weight", "handle_mw", "calculate_dna_mw, calculate_rna_mw, calculate_protein_mw"),
    "ivt": ("biolabcalc.transcription", "handle_ivt", "calculate_ivt_yield"),
    "pcr": ("biolabcalc.pcr", "handle_pcr", "calculate_pcr_kinetics"),
    "pcr-opt": ("biolabcalc.pcr", "handle_pcr_opt", "optimize_pcr_protocol"),
    "protein": ("biolabcalc.protein", "handle_protein", "quantify_protein_a280, calculate_extinction_coefficient"),
    "primers": ("biolabcalc.primers", "handle_primers", "design_primers, analyze_primer"),
    "nanodrop": ("biolabcalc.spectroscopy", "handle_nanodrop", "prepare_standard_solution, assess_nanodrop_purity"),
    "fluo": ("biolabcalc.fluorescence", "handle_fluo", "apply_fluorophore_modification, calculate_degree_of_labeling"),
    "gel": ("biolabcalc.gels", "handle_gel", "simulate_gel"),
    "ecoli": ("biolabcalc.ecoli_growth", "handle_ecoli", "calculate_ecoli_growth, estimate_plasmid_yield"),
    "excel-template": ("biolabcalc.excel_extension", "handle_excel_template", "generate_lab_notebook_template"),
    "annotate-gel": ("biolabcalc.gel_annotator", "handle_annotate_gel", "GelAnnotator.annotate_gel"),
    "interactive-gel": ("biolabcalc.interactive_gel", "handle_interactive_gel", "launch_interactive_annotator, save_interactive_app"),
    "batch-excel": ("biolabcalc.excel_extension", "handle_batch_excel", "batch_process_excel"),
    "digest": ("biolabcalc.cloning / restriction_engine", "handle_digest", "plan_restriction_digest, predict_restriction_digest"),
    "ligate": ("biolabcalc.cloning", "handle_ligate", "calculate_ligation"),
    "gibson": ("biolabcalc.cloning", "handle_gibson", "calculate_gibson_assembly"),
    "buffer": ("biolabcalc.buffers", "handle_buffer", "calculate_buffer_recipe"),
    "precipitate": ("biolabcalc.precipitation", "handle_precipitate", "calculate_precipitation"),
    "ntp-ph": ("biolabcalc.buffers", "handle_ntp_ph", "calculate_ntp_ph_adjustment"),
    "golden-gate": ("biolabcalc.cloning", "handle_golden_gate", "calculate_golden_gate_assembly"),
    "purity": ("biolabcalc.spectroscopy", "handle_purity", "assess_nanodrop_purity"),
    "pci": ("biolabcalc.precipitation", "handle_pci", "calculate_phenol_chloroform_extraction"),
    "ivt-time": ("biolabcalc.transcription", "handle_ivt_time", "optimize_transcription_time"),
    "hepes": ("biolabcalc.buffers", "handle_hepes", "calculate_hepes_ivt_buffer"),
    "western": ("biolabcalc.western_blot", "handle_western", "plan_western_blot, troubleshoot_western_blot"),
    "report": ("biolabcalc.lab_report", "handle_report", "get_active_report, new_lab_report"),
    "eln": ("biolabcalc.eln.server", "handle_eln", "launch_eln_server"),
    "convert": ("biolabcalc.units / easy", "handle_convert", "easy_convert"),
    "batch-csv": ("biolabcalc.batch_csv", "handle_batch_csv", "process_batch_csv"),
    "rc": ("biolabcalc.seq_utils", "handle_rc", "reverse_complement"),
    "translate": ("biolabcalc.seq_utils", "handle_translate", "translate_dna"),
    "diagnostics": ("biolabcalc.diagnostics", "handle_diagnostics", "get_recent_failures, clear_failures"),
    "setup": ("biolabcalc.setup_wizard", "handle_setup", "run_setup_wizard"),
    "portable": ("biolabcalc.eln.config", "handle_portable", "load_config"),
    "seq": ("biolabcalc.sequence_store", "handle_seq", "save_sequence, get_sequence, list_sequences, delete_sequence"),
    "plasmid": ("biolabcalc.plasmid", "handle_plasmid", "load_plasmid, parse_genbank, export_genbank, auto_annotate_plasmid"),
    "clone-gene": ("biolabcalc.plasmid_engineering", "handle_clone_gene", "engineer_plasmid, evaluate_codon_usage"),
    "interactive-plasmid": ("biolabcalc.interactive_plasmid", "handle_interactive_plasmid", "render_plasmid_map_svg, save_plasmid_workbench_html"),
    "aptamer": ("biolabcalc.aptamers", "handle_aptamer", "evaluate_rna_hairpin_thermo, analyze_counter_selex"),
    "plate": ("biolabcalc.automation", "handle_plate", "design_serial_dilution_plate, design_pcr_setup_plate"),
    "scn": ("biolabcalc.eln.parsers.biorad_parser", "handle_scn", "BioRadParser.parse, BioRadParser.extract_lane_profile"),
    "print-protocol": ("biolabcalc.printable_protocol", "handle_print_protocol", "build_bench_master_mix, generate_plate_bench_sheet, render_bench_companion_html"),
    "protein-recommend": ("biolabcalc.protein_recommender", "handle_protein_recommend", "recommend_protein_strategy, analyze_protein_profile"),
    "pcr-protocol": ("biolabcalc.protocols / pcr", "handle_pcr_protocol", "generate_pcr_protocol"),
    "sds-page": ("biolabcalc.gels", "handle_sds_page", "simulate_sds_page"),
    "mouse": ("biolabcalc.in_vivo", "handle_mouse", "calculate_mouse_dose, evaluate_mouse_welfare, export_arrive_report_html"),
    "dose-response": ("biolabcalc.dose_response", "handle_dose_response", "fit_4pl, fit_5pl"),
    "elisa": ("biolabcalc.dose_response", "handle_elisa", "interpolate_elisa"),
    "viability": ("biolabcalc.dose_response", "handle_viability", "analyze_viability_curve"),
    "stats-qc": ("biolabcalc.stats_qc", "handle_stats_qc", "welch_t_test, mann_whitney_u, calculate_assay_qc, grubbs_outlier_test"),
    "kinetics": ("biolabcalc.enzyme_kinetics", "handle_kinetics", "fit_michaelis_menten, fit_substrate_inhibition, cheng_prusoff_ki"),
    "qpcr": ("biolabcalc.qpcr", "handle_qpcr", "analyze_ddct, analyze_pfaffl, evaluate_miqe_qc"),
    "densitometry": ("biolabcalc.densitometry", "handle_densitometry", "quantify_lane_bands, normalize_western_blot"),
    "ngs-molarity": ("biolabcalc.ngs_prep", "handle_ngs_molarity", "calculate_library_molarity"),
    "ngs-pool": ("biolabcalc.ngs_prep", "handle_ngs_pool", "plan_multiplex_pool"),
    "cell-count": ("biolabcalc.cell_culture", "handle_cell_count", "calculate_hemocytometer_count"),
    "cell-seed": ("biolabcalc.cell_culture", "handle_cell_seed", "plan_cell_seeding"),
    "lamp": ("biolabcalc.isothermal", "handle_lamp", "plan_lamp_reaction"),
    "rpa-check": ("biolabcalc.isothermal", "handle_rpa_check", "validate_rpa_primers"),
    "proteomics-digest": ("biolabcalc.proteomics", "handle_proteomics_digest", "digest_protein_sequence"),
    "tube": ("biolabcalc.tube_inventory / excel_extension", "handle_tube", "TubeInventory, TubeRecord, generate_box_logging_sheet, quick-log, alerts"),
    "registry": ("biolabcalc.resource_registry", "handle_registry", "LabResourceRegistry, scale_buffer_recipe, import_from_fasta, import_from_genbank"),
    "user": ("biolabcalc.lab_users", "handle_user", "LabUser, set_active_user, get_active_user, mark_user_left_lab"),
    "search": ("biolabcalc.lab_search", "handle_search", "search_lab_inventory"),
    "pi-summary": ("biolabcalc.cli_inventory", "handle_pi_summary", "detect_alerts, list_users, freezer capacity & alumni summary"),
}

MODULE_DESCRIPTIONS = {
    "allostery": "Graph-based allosteric communication pathway tracing via Kirchhoff Laplacian, GNM, and Yen's algorithm",
    "aptamers": "SELEX counter-selection mathematical modeling, sequence enrichment, and aptamer structure scoring",
    "automation": "Hamilton / Tecan automated liquid handler script generation, worklist formulation, and deck geometry",
    "batch_csv": "High-throughput CSV batch calculator for dilution, PCR, and oligonucleotide preparation pipelines",
    "binding_kinetics": "One-site saturation binding, Scatchard analysis, Morrison (1969) quadratic tight-binding solver, SPR 1:1 Langmuir kinetics, and DeltaG thermodynamics",
    "buffer_txt": "User-editable buffer_recipes.txt loader and exporter for customizable laboratory buffer formulations",
    "buffers": "Physiological buffer formulations (Tris, PBS, HEPES, TAE, TBE), pH titration math, and custom recipe builder",
    "cell_culture": "Hemocytometer counting, vessel seeding (96-well to T-175), doubling-time confluency, PEI/Lipofectamine transfection, and CRISPR RNP planning",
    "cli": "Command-line interface entry point, argument parsing, interactive wizard, and subcommand dispatch",
    "cli_inventory": "Modular CLI subcommands for freezer tube inventory, offline registry, user identity, interop, and smart search",
    "cloning": "Molecular cloning calculations: restriction digestion, ligation, Gibson assembly, and Golden Gate",
    "densitometry": "1D gel band IOD quantification, rolling-min/linear baseline subtraction, Western normalization, and Bio-Rad lane analysis",
    "diagnostics": "Runtime environment diagnostics, system dependency verification, and telemetry audit",
    "dose_response": "Pure-Python Levenberg-Marquardt & Nelder-Mead 4PL/5PL regression, ELISA inverse standard interpolation, and cell viability curves",
    "easy": "High-level pythonic convenience wrapper exposing simplified, zero-friction calculation aliases",
    "ecoli_growth": "Bacterial growth kinetics (Monod model, doubling time, OD600) and plasmid copy-number estimation",
    "enzyme_kinetics": "Michaelis-Menten, Haldane substrate inhibition, global 4-model reversible inhibition ranking, Cheng-Prusoff Ki, and initial velocity",
    "excel_extension": "Excel workbook integration, color-coded box/reagent sheets, Okabe-Ito accessibility, START_HERE onboarding, and 12-tab lab notebook generation",
    "fluorescence": "Fluorophore labeling degree calculation (DOL), extinction correction, and fluorescence recovery",
    "gel_annotator": "Agarose and SDS-PAGE gel image annotation, band detection, and publication figure generation",
    "gels": "Gel electrophoresis migration simulation, molecular weight estimation, and RF curve fitting",
    "in_vivo": "Preclinical mouse model documentation, dose calculations, route volume limits, welfare monitoring, and ARRIVE 2.0 reports",
    "inventory_interop": "Zero-dependency FASTA, GenBank (.gb), Benchling/Quartzy CSV, generic TSV adapters, and Markdown/text Bench Cards",
    "inventory_analytics": "Pure-Python reagent burn-down forecasting, freezer-fossil age buckets, freeze-thaw risk scatter, expiry horizon, and SVG/PNG charts",
    "inventory_visualizer": "Pure-Python visual cold-chain spatial inventory, dynamic vessel SVG meniscus renderer, offline HTML map, and optional [viz] PNG exporter",
    "lab_profiles": "Multi-discipline lab presets (Molecular Biology, Enzymology, Cryo-EM, Cell/Immunology, Electrophysiology, Chemistry) and polymorphic quantity units",
    "interactive_gel": "Browser-based standalone interactive gel visualization, band quantification, and annotation app",
    "interactive_plasmid": "Interactive vector plasmid map generator with circular/linear SVG rendering and annotation editor",
    "isothermal": "Isothermal nucleic acid amplification planners for LAMP (10X primer mix + colorimetric Tris check), Phi29 RCA, and RPA primer QC",
    "lab_report": "Standardized laboratory experiment report builder with owner provenance, tube inventory tab, HTML, and Excel export",
    "lab_search": "Unified relevance-ranked smart search across tubes, reagents, sequences, proteins, communal stocks, and alumni owners",
    "lab_users": "Offline SQLite lab_users registry, set-once user_config.json identity, communal flags, and alumni offboarding",
    "molecular_weight": "High-precision molecular weight computation for single/double-stranded DNA, RNA, and proteins",
    "ngs_prep": "NGS library molarity calculation, adapter ligation stoichiometry, single/double SPRI cleanup, and multiplex Hamming/2-channel QC",
    "pcr": "Polymerase chain reaction master mix formulation, cycling protocol design, and kinetics modeling",
    "plasmid": "Circular plasmid storage, annotation indexing, Modulo-L coordinates, and GenBank I/O engine",
    "plasmid_engineering": "Automated in-silico vector engineering, codon adaptation index (CAI), and gene insertion",
    "plugins": "Zero-dependency plugin discovery and extension registry for custom backbones, enzymes, and themes",
    "precipitation": "Ethanol, isopropanol, and PEG nucleic acid precipitation recipe and yield calculations",
    "primers": "Thermodynamic primer design, SantaLucia nearest-neighbor Tm, secondary structure, and hairpin checks",
    "printable_protocol": "Bench-ready printable SOP protocol generators with high-contrast print layouts",
    "profile": "Unified BioLabCalc home directory and storage profile resolution across env vars and config.yaml",
    "protein": "Protein spectrophotometric quantification (A280, Bradford, BCA) and molar extinction calculation",
    "protein_recommender": "Application-specific protein expression host, tag, protease, and buffer strategy recommendations",
    "proteomics": "7-protease in-silico cleavage (proline-block, 0-3 missed cleavages, PTM shifts, m/z, GRAVY) and C18 StageTip prep",
    "protocols": "Structured laboratory experimental protocol definitions, timer tracking, and HTML print rendering",
    "qpcr": "MIQE-compliant qPCR analysis: Livak ddCt, Pfaffl efficiency-corrected ratios, melt-curve Tm/dimer detection, and QC checks",
    "resource_registry": "Offline SQLite lab registry (network-safe DELETE default, opt-in WAL via BIOLABCALC_SQLITE_WAL=1) with acronyms, scalable buffer recipes, legacy import, and v_catalog_unified / v_users_directory views",
    "restriction_engine": "Restriction endonuclease cleavage prediction, isoschizomers, and fragment size determination",
    "seq_utils": "Core nucleotide sequence utilities: validation, reverse complement, GC content, and 6-frame translation",
    "sequence_store": "Structured sequence catalog, FASTA persistence, metadata indexing, and checksum verification",
    "setup_wizard": "Interactive terminal setup assistant for initial configuration and profile creation",
    "spectroscopy": "NanoDrop UV-Vis purity evaluation (A260/A280, A260/A230) and contaminant deconvolution",
    "stats_qc": "Wet-lab biostatistics: Welch t-test, Mann-Whitney U, one-way ANOVA with Benjamini-Hochberg FDR, Grubbs outlier test, and Z'-factor QC",
    "tea_runtime": "Traceable Experimental Architecture (TEA) runtime invariants and mathematical immutability guards",
    "theme": "Minimalist CSS design tokens, WCAG AAA color presets, and atomic theme configuration persistence",
    "thermal_shift": "Differential Scanning Fluorimetry (DSF) Savitzky-Golay derivative Tm, Boltzmann sigmoid fitting, van't Hoff enthalpy, and Welch Delta-Tm comparison",
    "transcription": "In-vitro transcription (IVT) yield optimization, NTP stoichiometric tuning, and kinetics",
    "tube_inventory": "Immutable TEA 9x9/10x10 freezer box & reagent inventory engine with shorthand parsing, aliquots, alerts, and atomic JSON/CSV",
    "tube_usability": "Benchtop snapshots/rollback undo, JSONL audit trail, C1*V1=C2*V2 dilution bridge, starter manifests, and cryo-label CSV/SVG sheets",
    "units": "Biochemical unit conversions (molar, mass, volume, enzymatic units) with dimensional analysis",
    "western_blot": "Western blot antibody dilution calculation, transfer buffer formulation, and troubleshooting",
    "workflows": "Multi-step orchestrated laboratory workflows: SCN cloning pipelines and microplate liquid handling",
}


def introspect_cli_subparsers() -> list[str]:
    cli_file = REPO_ROOT / "src" / "biolabcalc" / "cli.py"
    inv_cli_file = REPO_ROOT / "src" / "biolabcalc" / "cli_inventory.py"
    parsers: set[str] = set()
    for target in (cli_file, inv_cli_file):
        if target.exists():
            content = target.read_text(encoding="utf-8")
            parsers.update(re.findall(r'subparsers\.add_parser\(\s*["\']([a-zA-Z0-9_\-]+)["\']', content))
    # Include known aliases
    if "wizard" in parsers:
        parsers.add("interactive")
    return sorted(parsers)


def introspect_core_modules() -> list[str]:
    modules_dir = REPO_ROOT / "src" / "biolabcalc"
    modules = []
    for f in sorted(modules_dir.glob("*.py")):
        name = f.stem
        if not name.startswith("__") and name not in ("__init__", "__main__"):
            modules.append(name)
    return modules


def generate_doc() -> str:
    subparsers = introspect_cli_subparsers()
    core_modules = introspect_core_modules()

    lines = []
    lines.append("# CLI Subcommands & Core Module Map")
    lines.append("")
    lines.append(
        f"BioLabCalc provides {len(subparsers)} CLI subcommands and {len(core_modules)} core computational modules. "
        "This document maps each CLI subcommand and core library module to its underlying implementation, handler, and public Python API."
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 🗺️ Subcommand Mapping Table")
    lines.append("")
    lines.append("| CLI Subcommand | Primary Python Module | Handler in `cli.py` | Key Functions / Python API |")
    lines.append("| :--- | :--- | :--- | :--- |")

    for cmd in subparsers:
        if cmd in SUBCOMMAND_METADATA:
            mod, handler, api = SUBCOMMAND_METADATA[cmd]
        else:
            mod = "biolabcalc.cli"
            handler = f"handle_{cmd.replace('-', '_')}"
            api = f"run_{cmd.replace('-', '_')}()"
        lines.append(f"| `{cmd}` | `{mod}` | `{handler}` | `{api}` |")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 📦 Core Python Modules Reference")
    lines.append("")
    lines.append(f"All {len(core_modules)} core Python modules in `src/biolabcalc/` operate with **zero external dependencies** (`dependencies = []`), standard library math, and strict Python 3.8+ AST compatibility:")
    lines.append("")
    lines.append("| Module | Primary Scientific & Architectural Role |")
    lines.append("| :--- | :--- |")

    for mod in core_modules:
        desc = MODULE_DESCRIPTIONS.get(mod, f"Core BioLabCalc {mod} computational service")
        lines.append(f"| `biolabcalc.{mod}` | {desc} |")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 💡 Convenience Shortcuts (`biolabcalc.easy`)")
    lines.append("")
    lines.append("For high-speed scripting and notebook use, `biolabcalc.easy` exports shortened functional aliases:")
    lines.append("")
    lines.append("```python")
    lines.append("import biolabcalc.easy as ez")
    lines.append("")
    lines.append("# Quick translation and reverse complement")
    lines.append('rc_seq = ez.rc("ATGCGTA")')
    lines.append('aa_seq = ez.translate("ATGGCCATTGTA")')
    lines.append("")
    lines.append("# Rapid molecular weight lookups")
    lines.append('mw_dna = ez.dna_mw("ATGCGTA", double_stranded=True)')
    lines.append('mw_prot = ez.protein_mw("MVKVY")')
    lines.append("")
    lines.append("# Cloning & engineering")
    lines.append('res = ez.clone_gene(vector="pET-28a(+)", insert_seq="ATG...", gene_name="GFP")')
    lines.append('svg = ez.plasmid_svg("pUC19")')
    lines.append("")
    lines.append("# Allosteric pathway tracing & SELEX")
    lines.append('paths = ez.trace_allostery(sample_pdb, source_resid=1, sink_resid=6)')
    lines.append('aptamer_score = ez.score_aptamer("GGGAGGACG...")')
    lines.append("```")
    lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Synchronize .ai_docs/CLI_AND_MODULE_MAP.md")
    parser.add_argument("--check", action="store_true", help="Check for drift without modifying files")
    args = parser.parse_args()

    doc_path = REPO_ROOT / ".ai_docs" / "CLI_AND_MODULE_MAP.md"
    expected = generate_doc()

    if not doc_path.exists():
        if args.check:
            print(f"[FAIL] {doc_path} does not exist.")
            sys.exit(1)
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text(expected, encoding="utf-8")
        print(f"[UPDATED] Created {doc_path}")
        sys.exit(0)

    current = doc_path.read_text(encoding="utf-8")

    # Normalize newlines for cross-platform comparison
    norm_current = current.replace("\r\n", "\n").strip()
    norm_expected = expected.replace("\r\n", "\n").strip()

    if norm_current == norm_expected:
        print(f"[OK] {doc_path.relative_to(REPO_ROOT)} is strictly synchronized with codebase.")
        sys.exit(0)

    if args.check:
        print(f"[!] DRIFT DETECTED: {doc_path.relative_to(REPO_ROOT)} is out of sync with codebase:")
        diff = difflib.unified_diff(
            norm_current.splitlines(keepends=True),
            norm_expected.splitlines(keepends=True),
            fromfile=str(doc_path.relative_to(REPO_ROOT)),
            tofile=str(doc_path.relative_to(REPO_ROOT)) + " (expected)",
        )
        sys.stdout.writelines(diff)
        print("\nRun 'python scripts/update_ai_docs.py' to update automatically.")
        sys.exit(1)
    else:
        doc_path.write_text(expected, encoding="utf-8")
        print(f"[UPDATED] {doc_path.relative_to(REPO_ROOT)} synchronized successfully.")
        sys.exit(0)


if __name__ == "__main__":
    main()
