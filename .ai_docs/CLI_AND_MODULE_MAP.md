# CLI Subcommands & Core Module Map

BioLabCalc provides 70 CLI subcommands and 63 core computational modules. This document maps each CLI subcommand and core library module to its underlying implementation, handler, and public Python API.

---

## 🗺️ Subcommand Mapping Table

| CLI Subcommand | Primary Python Module | Handler in `cli.py` | Key Functions / Python API |
| :--- | :--- | :--- | :--- |
| `annotate-gel` | `biolabcalc.gel_annotator` | `handle_annotate_gel` | `GelAnnotator.annotate_gel` |
| `aptamer` | `biolabcalc.aptamers` | `handle_aptamer` | `evaluate_rna_hairpin_thermo, analyze_counter_selex` |
| `batch-csv` | `biolabcalc.batch_csv` | `handle_batch_csv` | `process_batch_csv` |
| `batch-excel` | `biolabcalc.excel_extension` | `handle_batch_excel` | `batch_process_excel` |
| `buffer` | `biolabcalc.buffers` | `handle_buffer` | `calculate_buffer_recipe` |
| `cell-count` | `biolabcalc.cell_culture` | `handle_cell_count` | `calculate_hemocytometer_count` |
| `cell-seed` | `biolabcalc.cell_culture` | `handle_cell_seed` | `plan_cell_seeding` |
| `clone-gene` | `biolabcalc.plasmid_engineering` | `handle_clone_gene` | `engineer_plasmid, evaluate_codon_usage` |
| `convert` | `biolabcalc.units / easy` | `handle_convert` | `easy_convert` |
| `densitometry` | `biolabcalc.densitometry` | `handle_densitometry` | `quantify_lane_bands, normalize_western_blot` |
| `diagnostics` | `biolabcalc.diagnostics` | `handle_diagnostics` | `get_recent_failures, clear_failures` |
| `digest` | `biolabcalc.cloning / restriction_engine` | `handle_digest` | `plan_restriction_digest, predict_restriction_digest` |
| `dilute` | `biolabcalc.easy` | `handle_dilute` | `dilute(c1, c2, v2)` |
| `dose-response` | `biolabcalc.dose_response` | `handle_dose_response` | `fit_4pl, fit_5pl` |
| `ecoli` | `biolabcalc.ecoli_growth` | `handle_ecoli` | `calculate_ecoli_growth, estimate_plasmid_yield` |
| `elisa` | `biolabcalc.dose_response` | `handle_elisa` | `interpolate_elisa` |
| `eln` | `biolabcalc.eln.server` | `handle_eln` | `launch_eln_server` |
| `excel-template` | `biolabcalc.excel_extension` | `handle_excel_template` | `generate_lab_notebook_template` |
| `fluo` | `biolabcalc.fluorescence` | `handle_fluo` | `apply_fluorophore_modification, calculate_degree_of_labeling` |
| `gel` | `biolabcalc.gels` | `handle_gel` | `simulate_gel` |
| `gibson` | `biolabcalc.cloning` | `handle_gibson` | `calculate_gibson_assembly` |
| `golden-gate` | `biolabcalc.cloning` | `handle_golden_gate` | `calculate_golden_gate_assembly` |
| `hepes` | `biolabcalc.buffers` | `handle_hepes` | `calculate_hepes_ivt_buffer` |
| `interactive` | `biolabcalc.cli` | `handle_wizard` | `run_wizard() (alias for wizard)` |
| `interactive-gel` | `biolabcalc.interactive_gel` | `handle_interactive_gel` | `launch_interactive_annotator, save_interactive_app` |
| `interactive-plasmid` | `biolabcalc.interactive_plasmid` | `handle_interactive_plasmid` | `render_plasmid_map_svg, save_plasmid_workbench_html` |
| `ivt` | `biolabcalc.transcription` | `handle_ivt` | `calculate_ivt_yield` |
| `ivt-time` | `biolabcalc.transcription` | `handle_ivt_time` | `optimize_transcription_time` |
| `kinetics` | `biolabcalc.enzyme_kinetics` | `handle_kinetics` | `fit_michaelis_menten, fit_substrate_inhibition, cheng_prusoff_ki` |
| `lamp` | `biolabcalc.isothermal` | `handle_lamp` | `plan_lamp_reaction` |
| `ligate` | `biolabcalc.cloning` | `handle_ligate` | `calculate_ligation` |
| `mouse` | `biolabcalc.in_vivo` | `handle_mouse` | `calculate_mouse_dose, evaluate_mouse_welfare, export_arrive_report_html` |
| `mw` | `biolabcalc.molecular_weight` | `handle_mw` | `calculate_dna_mw, calculate_rna_mw, calculate_protein_mw` |
| `nanodrop` | `biolabcalc.spectroscopy` | `handle_nanodrop` | `prepare_standard_solution, assess_nanodrop_purity` |
| `ngs-molarity` | `biolabcalc.ngs_prep` | `handle_ngs_molarity` | `calculate_library_molarity` |
| `ngs-pool` | `biolabcalc.ngs_prep` | `handle_ngs_pool` | `plan_multiplex_pool` |
| `ntp-ph` | `biolabcalc.buffers` | `handle_ntp_ph` | `calculate_ntp_ph_adjustment` |
| `pci` | `biolabcalc.precipitation` | `handle_pci` | `calculate_phenol_chloroform_extraction` |
| `pcr` | `biolabcalc.pcr` | `handle_pcr` | `calculate_pcr_kinetics` |
| `pcr-opt` | `biolabcalc.pcr` | `handle_pcr_opt` | `optimize_pcr_protocol` |
| `pcr-protocol` | `biolabcalc.protocols / pcr` | `handle_pcr_protocol` | `generate_pcr_protocol` |
| `pi-summary` | `biolabcalc.cli_inventory` | `handle_pi_summary` | `detect_alerts, list_users, freezer capacity & alumni summary` |
| `plasmid` | `biolabcalc.plasmid` | `handle_plasmid` | `load_plasmid, parse_genbank, export_genbank, auto_annotate_plasmid` |
| `plate` | `biolabcalc.automation` | `handle_plate` | `design_serial_dilution_plate, design_pcr_setup_plate` |
| `portable` | `biolabcalc.eln.config` | `handle_portable` | `load_config` |
| `precipitate` | `biolabcalc.precipitation` | `handle_precipitate` | `calculate_precipitation` |
| `primers` | `biolabcalc.primers` | `handle_primers` | `design_primers, analyze_primer` |
| `print-protocol` | `biolabcalc.printable_protocol` | `handle_print_protocol` | `build_bench_master_mix, generate_plate_bench_sheet, render_bench_companion_html` |
| `protein` | `biolabcalc.protein` | `handle_protein` | `quantify_protein_a280, calculate_extinction_coefficient` |
| `protein-recommend` | `biolabcalc.protein_recommender` | `handle_protein_recommend` | `recommend_protein_strategy, analyze_protein_profile` |
| `proteomics-digest` | `biolabcalc.proteomics` | `handle_proteomics_digest` | `digest_protein_sequence` |
| `purity` | `biolabcalc.spectroscopy` | `handle_purity` | `assess_nanodrop_purity` |
| `qpcr` | `biolabcalc.qpcr` | `handle_qpcr` | `analyze_ddct, analyze_pfaffl, evaluate_miqe_qc` |
| `rc` | `biolabcalc.seq_utils` | `handle_rc` | `reverse_complement` |
| `registry` | `biolabcalc.resource_registry` | `handle_registry` | `LabResourceRegistry, scale_buffer_recipe, import_from_fasta, import_from_genbank` |
| `report` | `biolabcalc.lab_report` | `handle_report` | `get_active_report, new_lab_report` |
| `rpa-check` | `biolabcalc.isothermal` | `handle_rpa_check` | `validate_rpa_primers` |
| `scn` | `biolabcalc.eln.parsers.biorad_parser` | `handle_scn` | `BioRadParser.parse, BioRadParser.extract_lane_profile` |
| `sds-page` | `biolabcalc.gels` | `handle_sds_page` | `simulate_sds_page` |
| `search` | `biolabcalc.lab_search` | `handle_search` | `search_lab_inventory` |
| `seq` | `biolabcalc.sequence_store` | `handle_seq` | `save_sequence, get_sequence, list_sequences, delete_sequence` |
| `setup` | `biolabcalc.setup_wizard` | `handle_setup` | `run_setup_wizard` |
| `start` | `biolabcalc.cli` | `handle_start` | `print_quick_start_menu, handle_start` |
| `stats-qc` | `biolabcalc.stats_qc` | `handle_stats_qc` | `welch_t_test, mann_whitney_u, calculate_assay_qc, grubbs_outlier_test` |
| `translate` | `biolabcalc.seq_utils` | `handle_translate` | `translate_dna` |
| `tube` | `biolabcalc.tube_inventory / excel_extension` | `handle_tube` | `TubeInventory, TubeRecord, generate_box_logging_sheet, quick-log, alerts` |
| `user` | `biolabcalc.lab_users` | `handle_user` | `LabUser, set_active_user, get_active_user, mark_user_left_lab` |
| `viability` | `biolabcalc.dose_response` | `handle_viability` | `analyze_viability_curve` |
| `western` | `biolabcalc.western_blot` | `handle_western` | `plan_western_blot, troubleshoot_western_blot` |
| `wizard` | `biolabcalc.cli` | `handle_wizard` | `run_wizard()` |

---

## 📦 Core Python Modules Reference

All 63 core Python modules in `src/biolabcalc/` operate with **zero external dependencies** (`dependencies = []`), standard library math, and strict Python 3.8+ AST compatibility:

| Module | Primary Scientific & Architectural Role |
| :--- | :--- |
| `biolabcalc.allostery` | Graph-based allosteric communication pathway tracing via Kirchhoff Laplacian, GNM, and Yen's algorithm |
| `biolabcalc.aptamers` | SELEX counter-selection mathematical modeling, sequence enrichment, and aptamer structure scoring |
| `biolabcalc.automation` | Hamilton / Tecan automated liquid handler script generation, worklist formulation, and deck geometry |
| `biolabcalc.batch_csv` | High-throughput CSV batch calculator for dilution, PCR, and oligonucleotide preparation pipelines |
| `biolabcalc.binding_kinetics` | One-site saturation binding, Scatchard analysis, Morrison (1969) quadratic tight-binding solver, SPR 1:1 Langmuir kinetics, and DeltaG thermodynamics |
| `biolabcalc.buffer_txt` | User-editable buffer_recipes.txt loader and exporter for customizable laboratory buffer formulations |
| `biolabcalc.buffers` | Physiological buffer formulations (Tris, PBS, HEPES, TAE, TBE), pH titration math, and custom recipe builder |
| `biolabcalc.cell_culture` | Hemocytometer counting, vessel seeding (96-well to T-175), doubling-time confluency, PEI/Lipofectamine transfection, and CRISPR RNP planning |
| `biolabcalc.cli` | Command-line interface entry point, argument parsing, interactive wizard, and subcommand dispatch |
| `biolabcalc.cli_inventory` | Modular CLI subcommands for freezer tube inventory, offline registry, user identity, interop, and smart search |
| `biolabcalc.cloning` | Molecular cloning calculations: restriction digestion, ligation, Gibson assembly, and Golden Gate |
| `biolabcalc.densitometry` | 1D gel band IOD quantification, rolling-min/linear baseline subtraction, Western normalization, and Bio-Rad lane analysis |
| `biolabcalc.diagnostics` | Runtime environment diagnostics, system dependency verification, and telemetry audit |
| `biolabcalc.dose_response` | Pure-Python Levenberg-Marquardt & Nelder-Mead 4PL/5PL regression, ELISA inverse standard interpolation, and cell viability curves |
| `biolabcalc.easy` | High-level pythonic convenience wrapper exposing simplified, zero-friction calculation aliases |
| `biolabcalc.ecoli_growth` | Bacterial growth kinetics (Monod model, doubling time, OD600) and plasmid copy-number estimation |
| `biolabcalc.enzyme_kinetics` | Michaelis-Menten, Haldane substrate inhibition, global 4-model reversible inhibition ranking, Cheng-Prusoff Ki, and initial velocity |
| `biolabcalc.excel_extension` | Excel workbook integration, color-coded box/reagent sheets, Okabe-Ito accessibility, START_HERE onboarding, and 12-tab lab notebook generation |
| `biolabcalc.fluorescence` | Fluorophore labeling degree calculation (DOL), extinction correction, and fluorescence recovery |
| `biolabcalc.gel_annotator` | Agarose and SDS-PAGE gel image annotation, band detection, and publication figure generation |
| `biolabcalc.gels` | Gel electrophoresis migration simulation, molecular weight estimation, and RF curve fitting |
| `biolabcalc.in_vivo` | Preclinical mouse model documentation, dose calculations, route volume limits, welfare monitoring, and ARRIVE 2.0 reports |
| `biolabcalc.interactive_gel` | Browser-based standalone interactive gel visualization, band quantification, and annotation app |
| `biolabcalc.interactive_plasmid` | Interactive vector plasmid map generator with circular/linear SVG rendering and annotation editor |
| `biolabcalc.inventory_analytics` | Pure-Python reagent burn-down forecasting, freezer-fossil age buckets, freeze-thaw risk scatter, expiry horizon, and SVG/PNG charts |
| `biolabcalc.inventory_interop` | Zero-dependency FASTA, GenBank (.gb), Benchling/Quartzy CSV, generic TSV adapters, and Markdown/text Bench Cards |
| `biolabcalc.inventory_visualizer` | Pure-Python visual cold-chain spatial inventory, dynamic vessel SVG meniscus renderer, offline HTML map, and optional [viz] PNG exporter |
| `biolabcalc.isothermal` | Isothermal nucleic acid amplification planners for LAMP (10X primer mix + colorimetric Tris check), Phi29 RCA, and RPA primer QC |
| `biolabcalc.lab_profiles` | Multi-discipline lab presets (Molecular Biology, Enzymology, Cryo-EM, Cell/Immunology, Electrophysiology, Chemistry) and polymorphic quantity units |
| `biolabcalc.lab_report` | Standardized laboratory experiment report builder with owner provenance, tube inventory tab, HTML, and Excel export |
| `biolabcalc.lab_search` | Unified relevance-ranked smart search across tubes, reagents, sequences, proteins, communal stocks, and alumni owners |
| `biolabcalc.lab_users` | Offline SQLite lab_users registry, set-once user_config.json identity, communal flags, and alumni offboarding |
| `biolabcalc.molecular_weight` | High-precision molecular weight computation for single/double-stranded DNA, RNA, and proteins |
| `biolabcalc.ngs_prep` | NGS library molarity calculation, adapter ligation stoichiometry, single/double SPRI cleanup, and multiplex Hamming/2-channel QC |
| `biolabcalc.pcr` | Polymerase chain reaction master mix formulation, cycling protocol design, and kinetics modeling |
| `biolabcalc.plasmid` | Circular plasmid storage, annotation indexing, Modulo-L coordinates, and GenBank I/O engine |
| `biolabcalc.plasmid_engineering` | Automated in-silico vector engineering, codon adaptation index (CAI), and gene insertion |
| `biolabcalc.plugins` | Zero-dependency plugin discovery and extension registry for custom backbones, enzymes, and themes |
| `biolabcalc.precipitation` | Ethanol, isopropanol, and PEG nucleic acid precipitation recipe and yield calculations |
| `biolabcalc.primers` | Thermodynamic primer design, SantaLucia nearest-neighbor Tm, secondary structure, and hairpin checks |
| `biolabcalc.printable_protocol` | Bench-ready printable SOP protocol generators with high-contrast print layouts |
| `biolabcalc.profile` | Unified BioLabCalc home directory and storage profile resolution across env vars and config.yaml |
| `biolabcalc.protein` | Protein spectrophotometric quantification (A280, Bradford, BCA) and molar extinction calculation |
| `biolabcalc.protein_recommender` | Application-specific protein expression host, tag, protease, and buffer strategy recommendations |
| `biolabcalc.proteomics` | 7-protease in-silico cleavage (proline-block, 0-3 missed cleavages, PTM shifts, m/z, GRAVY) and C18 StageTip prep |
| `biolabcalc.protocols` | Structured laboratory experimental protocol definitions, timer tracking, and HTML print rendering |
| `biolabcalc.qpcr` | MIQE-compliant qPCR analysis: Livak ddCt, Pfaffl efficiency-corrected ratios, melt-curve Tm/dimer detection, and QC checks |
| `biolabcalc.resource_registry` | Offline SQLite lab registry (network-safe DELETE default, opt-in WAL via BIOLABCALC_SQLITE_WAL=1) with acronyms, scalable buffer recipes, legacy import, and v_catalog_unified / v_users_directory views |
| `biolabcalc.restriction_engine` | Restriction endonuclease cleavage prediction, isoschizomers, and fragment size determination |
| `biolabcalc.seq_utils` | Core nucleotide sequence utilities: validation, reverse complement, GC content, and 6-frame translation |
| `biolabcalc.sequence_store` | Structured sequence catalog, FASTA persistence, metadata indexing, and checksum verification |
| `biolabcalc.setup_wizard` | Interactive terminal setup assistant for initial configuration and profile creation |
| `biolabcalc.spectroscopy` | NanoDrop UV-Vis purity evaluation (A260/A280, A260/A230) and contaminant deconvolution |
| `biolabcalc.stats_qc` | Wet-lab biostatistics: Welch t-test, Mann-Whitney U, one-way ANOVA with Benjamini-Hochberg FDR, Grubbs outlier test, and Z'-factor QC |
| `biolabcalc.tea_runtime` | Traceable Experimental Architecture (TEA) runtime invariants and mathematical immutability guards |
| `biolabcalc.theme` | Minimalist CSS design tokens, WCAG AAA color presets, and atomic theme configuration persistence |
| `biolabcalc.thermal_shift` | Differential Scanning Fluorimetry (DSF) Savitzky-Golay derivative Tm, Boltzmann sigmoid fitting, van't Hoff enthalpy, and Welch Delta-Tm comparison |
| `biolabcalc.transcription` | In-vitro transcription (IVT) yield optimization, NTP stoichiometric tuning, and kinetics |
| `biolabcalc.tube_inventory` | Immutable TEA 9x9/10x10 freezer box & reagent inventory engine with shorthand parsing, aliquots, alerts, and atomic JSON/CSV |
| `biolabcalc.tube_usability` | Benchtop snapshots/rollback undo, JSONL audit trail, C1*V1=C2*V2 dilution bridge, starter manifests, and cryo-label CSV/SVG sheets |
| `biolabcalc.units` | Biochemical unit conversions (molar, mass, volume, enzymatic units) with dimensional analysis |
| `biolabcalc.western_blot` | Western blot antibody dilution calculation, transfer buffer formulation, and troubleshooting |
| `biolabcalc.workflows` | Multi-step orchestrated laboratory workflows: SCN cloning pipelines and microplate liquid handling |

---

## 💡 Convenience Shortcuts (`biolabcalc.easy`)

For high-speed scripting and notebook use, `biolabcalc.easy` exports shortened functional aliases:

```python
import biolabcalc.easy as ez

# Quick translation and reverse complement
rc_seq = ez.rc("ATGCGTA")
aa_seq = ez.translate("ATGGCCATTGTA")

# Rapid molecular weight lookups
mw_dna = ez.dna_mw("ATGCGTA", double_stranded=True)
mw_prot = ez.protein_mw("MVKVY")

# Cloning & engineering
res = ez.clone_gene(vector="pET-28a(+)", insert_seq="ATG...", gene_name="GFP")
svg = ez.plasmid_svg("pUC19")

# Allosteric pathway tracing & SELEX
paths = ez.trace_allostery(sample_pdb, source_resid=1, sink_resid=6)
aptamer_score = ez.score_aptamer("GGGAGGACG...")
```
