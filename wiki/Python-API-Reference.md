# Python API Reference

BioLabCalc provides a modular Python API for computational molecular biology, stoichiometry, reaction kinetics, and laboratory reporting.

```python
# Primary top-level module
import biolabcalc as blc

# High-level convenience module with flexible unit parsing
import biolabcalc.easy as easy
```

---

## 1. Convenience Module (`biolabcalc.easy`)

The `biolabcalc.easy` module provides single-function entry points designed for interactive terminal sessions, Jupyter notebooks, and quick scripts. It supports both raw floats and human-readable strings with unit suffixes (e.g., `'500 uL'`, `'25 mM'`, `'1.5 ug'`).

### `easy.dilute`

Solves $C_1 V_1 = C_2 V_2$ for any single missing parameter. Exactly one argument must be omitted or passed as `None`.

```python
def dilute(
    c1: Optional[Union[str, float]] = None,
    v1: Optional[Union[str, float]] = None,
    c2: Optional[Union[str, float]] = None,
    v2: Optional[Union[str, float]] = None,
) -> Dict[str, float]
```

- **Returns**: Dictionary containing resolved `c1`, `v1`, `c2`, `v2`, and `diluent_needed` (in consistent units: concentration in $\text{mM}$ or $\text{mg/mL}$, volumes in $\mu\text{L}$).
- **Example**:
  ```python
  from biolabcalc.easy import dilute
  res = dilute(c1="100 mM", c2="25 mM", v2="16 mL")
  print(f"Pipette {res['v1']/1000} mL stock and {res['diluent_needed']/1000} mL buffer.")
  ```

### `easy.ntp_mix`

Prepares and neutralizes equimolar or individual NTP working solutions from disodium or free acid stocks.

```python
def ntp_mix(
    initial_volume: Union[str, float] = "4.0 mL",
    initial_conc: Union[str, float] = "100.0 mM",
    target_volume: Union[str, float] = "16.0 mL",
    target_conc: Optional[Union[str, float]] = "25.0 mM",
    target_ph: float = 7.5,
    starting_form: str = "disodium_salt",
    species: str = "equimolar_mix",
    naoh_stock: Union[str, float] = "5.0 M",
) -> NTPNeutralizationResult
```

### `easy.primer`

Performs thermodynamic analysis on a single oligonucleotide primer, including melting temperature ($T_m$), GC content, $3'$ GC clamp count, hairpin formation, and self-dimerization risks.

```python
def primer(
    sequence: str,
    primer_conc: Union[str, float] = "400 nM",
    mg_conc: Union[str, float] = "1.5 mM"
) -> PrimerAnalysis
```

### `easy.ivt`

Calculates *in vitro* transcription stoichiometry, limiting reagents, transcript turnover ratios, and pyrophosphate release.

```python
def ivt(
    rna_sequence: str,
    reaction_volume: Union[str, float] = "20 uL",
    measured_yield: Optional[Union[str, float]] = None,
    target_yield: Optional[Union[str, float]] = "50 ug",
) -> IVTResult
```

### `easy.buffer`

Generates volume-scaled chemical formulation recipes for standard laboratory buffers (e.g., `'10X_PBS'`, `'50X_TAE'`, `'10X_TBE'`).

```python
def buffer(
    name: str,
    volume: Union[str, float] = "1000 mL"
) -> BufferRecipeResult
```

### `easy.golden_gate`

Plans Type IIS restriction-ligation assembly reactions (Golden Gate), generating stoichiometric mass ratios and thermocycling schedules.

```python
def golden_gate(
    vector_bp: int,
    insert_bps: List[int],
    target_fmol: float = 20.0,
    enzyme: str = "BsaI-HFv2",
    ratio: float = 2.0,
) -> GoldenGateResult
```

### `easy.phenol_chloroform`

Formulates Phenol:Chloroform:Isoamyl alcohol extraction protocols and identifies phase partitioning behavior based on target nucleic acid type.

```python
def phenol_chloroform(
    sample_volume: Union[str, float],
    nucleic_acid: str = "rna",
    phenol_ph: Optional[float] = None,
) -> PhenolChloroformProtocol
```

### `easy.nanodrop_purity`

Evaluates $A_{260}$, $A_{280}$, and $A_{230}$ absorbance readings for chemical contaminants (phenol, chaotropic salts, proteins, ethanol) and computes turbidity-corrected concentrations.

```python
def nanodrop_purity(
    a260: float,
    a280: float,
    a230: float,
    sample_type: str = "rna",
) -> NanoDropPurityResult
```

### `easy.hepes_buffer`

Calculates chemical formulation for concentrated (10X or 5X) HEPES-KOH IVT buffers, automatically applying temperature compensation for $\Delta\text{p}K_a/\Delta T$.

```python
def hepes_buffer(
    volume: Union[str, float] = "50 mL",
    stock: int = 10,
    target_ph: float = 7.50,
) -> HepesIVTBufferResult
```

### `easy.ivt_time`

Calculates the kinetic synthesis trajectory and optimal incubation window for *in vitro* transcription reactions.

```python
def ivt_time(
    length_nt: int,
    temp_c: float = 37.0,
    ipp: bool = True,
) -> TranscriptionTimeOptimizationResult
```

### `easy.rna_mw`

Computes molecular weight for synthetic or modified RNA with customized $5'$, $3'$, and backbone linkages.

```python
def rna_mw(
    sequence: str,
    end_5: str = "triphosphate",
    end_3: str = "hydroxyl",
    backbone: str = "monophosphate",
) -> MolecularWeightResult
```

### `easy.western`

Generates an experimental plan for Western blot analysis (gel percentage, transfer parameters, lysate loading recipes, and primary/secondary antibody dilutions).

```python
def western(
    protein_name: str,
    mw_kda: float,
    is_phospho: bool = False,
    is_membrane: bool = False,
    transfer: str = "wet_tank",
    membrane: str = "pvdf",
) -> WesternBlotPlanResult
```

### `easy.wb_transfer`

Calculates electrotransfer voltage/current, membrane pore size, and duration based on target molecular weight.

```python
def wb_transfer(
    mw_kda: float,
    system: str = "wet_tank",
    membrane: str = "pvdf",
) -> TransferConditionsResult
```

### `easy.wb_loading`

Calculates lysate volume, $4\text{X}$ sample loading buffer, and reducing agent requirements per well.

```python
def wb_loading(
    lysate_conc: Union[str, float] = "2.5 mg/mL",
    target_ug: float = 20.0,
    num_lanes: int = 10,
    is_membrane: bool = False,
) -> LysateLoadingResult
```

### `easy.wb_troubleshoot`

Diagnoses Western blot artifacts (e.g., `'ghost_bands'`, `'high_background'`, `'no_signal'`) and recommends corrective actions.

```python
def wb_troubleshoot(symptom: str) -> WesternTroubleshootingResult
```

### `easy.new_report`, `easy.record`, and `easy.export_report`

Session-based laboratory notebook and QC measurement logging with universal result mapping:

```python
def new_report(
    title: str = "Laboratory Experiment Report",
    experimenter: str = "Researcher",
    project: str = "General",
    objective: str = "",
) -> LabReport

def record(
    result: Any,
    report: Optional[LabReport] = None,
    sample_id: str = "Sample-1",
    notes: str = "",
) -> List[MeasurementRecord]

def export_report(filepath: str, title: Optional[str] = None) -> str
```

- **`easy.record`**: Universal auto-recording helper that wraps `auto_record`. When passed any BioLabCalc calculation result (such as `PCRResult`, `IVTYieldResult`, `DigestSetupResult`, etc.), it inspects the object, extracts key quantitative parameters, targets, and tolerances, and logs them into the active `LabReport`. For backwards compatibility or scalar entries, manual measurements can also be logged via `record_measurement(sample_id, parameter, value, unit, target, tolerance_pct, notes)`.

### `easy.cloning_workflow`

Executes an end-to-end molecular cloning workflow pipeline combining primer analysis, PCR kinetics, gel migration, restriction digestion, molecular assembly, and bacterial growth modeling into a consolidated outcome.

```python
def cloning_workflow(
    primer_fwd: Optional[str] = None,
    primer_rev: Optional[str] = None,
    amplicon_len_bp: int = 1000,
    template_ng: float = 10.0,
    vector_length_bp: int = 3000,
    insert_length_bp: Optional[int] = None,
    enzyme_1: str = "EcoRI",
    enzyme_2: Optional[str] = "BamHI",
    dna_mass_ug: float = 1.0,
    assembly_method: str = "ligation",
    molar_ratio: float = 3.0,
    target_od600: float = 0.6,
    report: Optional[LabReport] = None,
    sample_id: str = "Clone-1",
    notes: str = "Molecular cloning workflow",
) -> CloningWorkflowResult
```

- **Returns**: `CloningWorkflowResult` containing all intermediate dataclass results, populated `LabReport`, and human-readable `.summary()`.

### `easy.ivt_workflow`

Executes an end-to-end *in vitro* transcription mRNA synthesis workflow chaining transcript biophysical assessment, yield kinetics, incubation duration optimization, HEPES reaction buffer formulation, and alcohol precipitation clean-up.

```python
def ivt_workflow(
    rna_seq: str,
    reaction_volume_ul: float = 20.0,
    target_yield_ug: Optional[float] = None,
    template_dna_ng: Optional[float] = 1000.0,
    buffer_type: str = "hepes",
    target_buffer_volume_ml: float = 50.0,
    precipitation_alcohol: str = "ethanol",
    precipitation_salt: str = "naoac",
    report: Optional[LabReport] = None,
    sample_id: str = "IVT-Batch-1",
    notes: str = "IVT synthesis workflow",
) -> IVTWorkflowResult
```

- **Returns**: `IVTWorkflowResult` containing all intermediate dataclass results, populated `LabReport`, and human-readable `.summary()`.

### `easy.rc`

Returns the $5' \rightarrow 3'$ reverse complement of a DNA or RNA sequence. Automatically handles IUPAC degenerate nucleotide codes.

```python
def rc(seq: str, seq_type: str = "dna") -> str
```

### `easy.translate`

Translates a nucleotide sequence into amino acids in the specified reading frame.

```python
def translate(seq: str, frame: int = 1, to_stop: bool = False) -> str
```

- **Parameters**:
  - `seq`: Nucleotide sequence (DNA or RNA).
  - `frame`: Reading frame (`1, 2, 3` for forward; `-1, -2, -3` for reverse complement).
  - `to_stop`: If `True`, terminates translation at the first stop codon (`*`).

### `easy.gc`

Calculates the GC content percentage of a DNA or RNA sequence.

```python
def gc(seq: str) -> float
```

- **Returns**: GC percentage rounded to 2 decimal places ($0.0 - 100.0\%$).

### `easy.transcribe` & `easy.reverse_transcribe`

Converts between DNA coding sequences and RNA transcripts.

```python
def transcribe(seq: str) -> str
def reverse_transcribe(seq: str) -> str
```

- `transcribe`: Substitutes thymine ($\text{T}$) with uracil ($\text{U}$).
- `reverse_transcribe`: Substitutes uracil ($\text{U}$) with thymine ($\text{T}$).

### `easy.find_orfs`

Scans all six reading frames for open reading frames starting at $\text{ATG}$ and ending at an in-frame stop codon.

```python
def find_orfs(seq: str, min_aa: int = 30) -> List[ORF]
```

- **Parameters**:
  - `seq`: Nucleotide sequence.
  - `min_aa`: Minimum peptide length in amino acids (excluding stop codon) to report. Default: `30`.
- **Returns**: List of `ORF` records containing `frame`, `start_nt`, `end_nt`, `length_nt`, `length_aa`, `dna_sequence`, and `protein_sequence`.

### `easy.convert`

Universal converter across laboratory mass, volume, molarity, and substance amount.

```python
def convert(val: Union[str, float], to_unit: str, mw: Optional[float] = None) -> float
```

### `easy.batch_csv`

High-throughput batch processing of sequence tables from CSV or TSV files.

```python
def batch_csv(input_path: str, output_path: str, delimiter: Optional[str] = None) -> Dict[str, Any]
```

---

## 2. Top-Level Core Functions (`biolabcalc`)

### Sequence Utilities (`biolabcalc.seq_utils` & `biolabcalc`)

```python
clean_sequence(seq: str) -> str
validate_sequence(seq: str, seq_type: str = "dna") -> bool
reverse_complement(seq: str, seq_type: str = "dna") -> str
calculate_gc_content(seq: str) -> float
count_bases(seq: str) -> Dict[str, int]
translate_dna(seq: str, frame: int = 1, to_stop: bool = False) -> str
six_frame_translation(seq: str, to_stop: bool = False) -> Dict[int, str]
transcribe(dna_seq: str) -> str
reverse_transcribe(rna_seq: str) -> str
find_orfs(seq: str, min_length_aa: int = 30) -> List[ORF]
parse_fasta(text_or_path: str) -> List[Tuple[str, str]]
format_fasta(header: str, seq: str, line_length: int = 60) -> str
```

#### `parse_fasta`

Parses a FASTA-formatted string or file into a list of `(header, sequence)` tuples.

```python
def parse_fasta(text_or_path: str) -> List[Tuple[str, str]]
```

#### `format_fasta`

Formats a sequence and header into standard multi-line FASTA format with wrapped lines.

```python
def format_fasta(header: str, seq: str, line_length: int = 60) -> str
```

### Molecular Weight & Conversions (`biolabcalc.molecular_weight`)

```python
calculate_dna_mw(
    seq: str,
    double_stranded: bool = False,
    end_5: Literal["hydroxyl", "monophosphate", "triphosphate"] = "hydroxyl",
    circular: bool = False
) -> MolecularWeightResult

calculate_rna_mw(
    seq: str,
    end_5: Literal["triphosphate", "monophosphate", "hydroxyl", "cap0", "cap1"] = "triphosphate",
    end_3: Literal["hydroxyl", "monophosphate", "diphosphate", "triphosphate", "cyclic_phosphate"] = "hydroxyl",
    backbone: Literal["monophosphate", "phosphorothioate"] = "monophosphate",
    circular: bool = False
) -> MolecularWeightResult

calculate_protein_mw(seq: str) -> MolecularWeightResult

mass_to_moles(mass_g: float, mw_da: float) -> float
moles_to_mass(moles: float, mw_da: float) -> float
mass_to_copy_number(mass_g: float, mw_da: float) -> float
copy_number_to_mass(copies: float, mw_da: float) -> float
concentration_to_molarity(conc_g_l: float, mw_da: float) -> float
```

### *In Vitro* Transcription (`biolabcalc.transcription`)

```python
calculate_ivt_yield(
    rna_seq: str,
    reaction_volume_ul: float = 20.0,
    measured_yield_ug: Optional[float] = None,
    target_yield_ug: Optional[float] = None,
    atp_mm: float = 5.0,
    ctp_mm: float = 5.0,
    gtp_mm: float = 5.0,
    utp_mm: float = 5.0,
    mg_conc_mm: float = 20.0,
    use_pyrophosphatase: bool = True,
    template_dna_ng: Optional[float] = None,
    template_dna_length_bp: Optional[int] = None,
    auto_trim_promoter: bool = True,
    add_5prime_gg: int = 0,
    cap_analog: Optional[str] = None,
    modified_ntp: Optional[str] = None,
    end_5: Literal["triphosphate", "monophosphate", "hydroxyl", "cap0", "cap1"] = "triphosphate",
    end_3: Literal["hydroxyl", "monophosphate", "diphosphate", "triphosphate", "cyclic_phosphate"] = "hydroxyl",
    backbone: Literal["monophosphate", "phosphorothioate"] = "monophosphate",
    temperature_celsius: float = 37.0,
    buffer_type: str = "hepes"
) -> IVTResult

optimize_transcription_time(
    transcript_length_nt: int,
    temperature_celsius: float = 37.0,
    use_pyrophosphatase: bool = True
) -> TranscriptionTimeOptimizationResult

detect_and_trim_promoter(seq: str) -> Tuple[str, Optional[str], int]
evaluate_initiation_efficiency(initial_bases: str) -> InitiationAnalysis
```

### Polymerase Chain Reaction (`biolabcalc.pcr`)

```python
calculate_pcr_kinetics(
    amplicon_len_bp: int,
    template_ng: float,
    cycles: int = 30,
    reaction_volume_ul: float = 50.0,
    efficiency: float = 0.95,
    initial_dntp_mm: float = 0.2
) -> PCRResult

calculate_qpcr_efficiency(slope: float) -> Tuple[float, float]

build_master_mix(
    num_reactions: int,
    reaction_volume_ul: float = 50.0,
    buffer_conc: str = "5X",
    dntp_stock_mm: float = 10.0,
    dntp_final_mm: float = 0.2,
    fwd_primer_stock_um: float = 10.0,
    fwd_primer_final_um: float = 0.4,
    rev_primer_stock_um: float = 10.0,
    rev_primer_final_um: float = 0.4,
    poly_units_per_rxn: float = 1.0,
    poly_stock_units_per_ul: float = 2.0,
    template_volume_ul: float = 2.0,
    excess_percent: float = 10.0
) -> List[MasterMixItem]

optimize_pcr_protocol(
    primer_fwd_tm: float,
    primer_rev_tm: float,
    amplicon_len_bp: int,
    polymerase: str = "taq",
    gc_percent: float = 50.0
) -> PCROptimizationResult
```

### Protein Spectroscopy & Assays (`biolabcalc.protein`)

```python
calculate_extinction_coefficient(seq: str, oxidized_cysteines: int = 0) -> ExtinctionCoefficientResult

quantify_protein_a280(
    seq: str,
    a280_absorbance: float,
    volume_ml: float = 1.0,
    pathlength_cm: float = 1.0,
    dilution_factor: float = 1.0,
    oxidized_cysteines: int = 0,
    sample_name: str = "Sample"
) -> ProteinYieldResult

fit_standard_curve(
    standards: List[Tuple[float, float]],
    assay_type: str = "BCA"
) -> StandardCurveResult
```

### Primer Design & Thermodynamics (`biolabcalc.primers`)

```python
calculate_tm_santalucia(
    seq: str,
    primer_conc_nm: float = 400.0,
    na_conc_mm: float = 50.0,
    mg_conc_mm: float = 1.5,
    dntp_conc_mm: float = 0.8,
    is_excess_primer: bool = False
) -> Tuple[float, float, float, float]  # Tm, dH, dS, dG_37 (alias: calculate_tm_santaluicia)

analyze_primer(
    seq: str,
    primer_conc_nm: float = 400.0,
    na_conc_mm: float = 50.0,
    mg_conc_mm: float = 1.5,
    dntp_conc_mm: float = 0.8
) -> PrimerAnalysis

design_primers(
    template_seq: str,
    target_tm: float = 60.0,
    min_tm: float = 57.0,
    max_tm: float = 64.0,
    min_length: int = 18,
    max_length: int = 25,
    min_amplicon_bp: int = 100,
    max_amplicon_bp: int = 1000,
    max_pairs: int = 5,
    primer_conc_nm: float = 400.0
) -> List[PrimerPair]

check_heterodimer(primer1_seq: str, primer2_seq: str) -> Tuple[int, int, bool]
```

### Fluorophore Labeling & Spectroscopy (`biolabcalc.fluorescence`, `biolabcalc.spectroscopy`)

```python
get_fluorophore(name: str) -> Fluorophore
apply_fluorophore_modification(base_result: MolecularWeightResult, modifications: List[str]) -> LabeledMoleculeResult

calculate_degree_of_labeling(
    absorbance_max_dye: float,
    absorbance_280: Optional[float] = None,
    absorbance_260: Optional[float] = None,
    fluorophore_name: str = "FAM",
    protein_extinction_coeff: Optional[float] = None,
    oligo_extinction_coeff: Optional[float] = None,
    pathlength_cm: float = 1.0
) -> DegreeOfLabelingResult

prepare_standard_solution(
    target_molarity_um: float,
    target_volume_ul: float,
    sequence: Optional[str] = None,
    seq_type: str = "rna",
    rna_length_nt: Optional[int] = None,
    stock_conc_ng_ul: Optional[float] = None,
    end_5: str = "hydroxyl"
) -> SolutionRecipeResult

assess_nanodrop_purity(
    a260: float,
    a280: float,
    a230: float,
    sample_type: str = "rna"
) -> NanoDropPurityResult
```

### Gel Electrophoresis (`biolabcalc.gels`, `biolabcalc.interactive_gel`, `biolabcalc.gel_annotator`)

```python
simulate_gel(sample_sizes: List[float], ladder_key: str = "1kb_dna") -> GelLaneSimulation
calculate_rf(size: float, min_size: float, max_size: float) -> float
get_interactive_html() -> str
save_interactive_app(output_html_path: str = "gel_annotator.html") -> str
calculate_ladder_standard_curve(ladder_bands_with_rf: List[Tuple[float, float]]) -> Tuple[float, float, float]
estimate_band_mw(rf: float, slope: float, intercept: float) -> float
launch_interactive_annotator(port: int = 8501, open_browser: bool = True, blocking: bool = False) -> str

# Class: GelAnnotator
GelAnnotator.synthetic(num_lanes: int = 6, title: str = "Simulated Gel Electrophoresis", gel_info: str = "1.0% Agarose in 1X TAE", invert_colors: bool = True) -> GelAnnotator
GelAnnotator.from_image(image_path: str, title: str = "Gel Electrophoresis Analysis", gel_info: str = "1.0% Agarose", invert_colors: bool = False) -> GelAnnotator
```

### Microbiology & Culture Growth (`biolabcalc.ecoli_growth`)

```python
calculate_ecoli_growth(initial_od600: float = 0.05, target_od600: float = 0.6, temperature_celsius: float = 37.0, media: str = "LB") -> EcoliGrowthResult
calculate_inoculation_volume(starter_od600: float, target_volume_ml: float, target_od600: float = 0.05) -> Dict[str, float]
estimate_plasmid_yield(culture_volume_ml: float = 5.0, final_od600: float = 3.0, plasmid_type: str = "pUC", plasmid_length_bp: int = 3000) -> PlasmidYieldResult
optimize_protein_induction(protein_mw_da: float, culture_volume_ml: float = 1000.0, final_od600: float = 4.0, expression_percent_of_total: float = 15.0, temperature_celsius: float = 37.0) -> ProteinInductionResult
```

### Molecular Cloning (`biolabcalc.cloning`)

```python
get_restriction_enzyme(name: str) -> RestrictionEnzyme
are_overhangs_compatible(enzyme_1: str, enzyme_2: str) -> Tuple[bool, str]

plan_restriction_digest(
    dna_mass_ug: float,
    reaction_volume_ul: float = 50.0,
    enzyme_1: str = "EcoRI",
    enzyme_2: Optional[str] = None,
    dna_conc_ng_ul: Optional[float] = None,
    units_per_ug: float = 5.0
) -> DigestSetupResult

calculate_ligation(
    vector_length_bp: int,
    insert_length_bp: int,
    vector_mass_ng: float = 50.0,
    molar_ratio: float = 3.0,
    vector_conc_ng_ul: Optional[float] = None,
    insert_conc_ng_ul: Optional[float] = None,
    reaction_volume_ul: float = 20.0
) -> LigationSetupResult

calculate_gibson_assembly(
    vector_length_bp: int,
    insert_lengths_bp: List[int],
    vector_mass_ng: float = 100.0,
    molar_ratio: float = 2.0,
    vector_conc_ng_ul: Optional[float] = None,
    insert_concs_ng_ul: Optional[List[float]] = None,
    reaction_volume_ul: float = 20.0
) -> GibsonAssemblyResult

calculate_golden_gate_assembly(
    vector_length_bp: int,
    insert_lengths_bp: List[int],
    vector_mass_ng: Optional[float] = None,
    target_vector_fmol: float = 20.0,
    insert_to_vector_ratio: float = 2.0,
    type_iis_enzyme: str = "BsaI-HFv2",
    reaction_volume_ul: float = 20.0,
    vector_conc_ng_ul: Optional[float] = None,
    insert_concs_ng_ul: Optional[List[float]] = None
) -> GoldenGateResult
```

### Buffers & Chemistry (`biolabcalc.buffers`)

```python
calculate_buffer_recipe(buffer_key: str, target_volume_ml: float = 1000.0) -> BufferRecipeResult
calculate_hepes_ivt_buffer(target_volume_ml: float = 50.0, stock_multiplier: int = 10, target_ph_37c: float = 7.5, koh_stock_m: float = 5.0) -> HepesIVTBufferResult
calculate_tris_temperature_shift(ph_at_25c: float, target_temp_celsius: float) -> float
calculate_ntp_ph_adjustment(initial_volume_ml: float = 4.0, initial_conc_mm: float = 100.0, target_volume_ml: float = 16.0, target_conc_mm: Optional[float] = 25.0, target_ph: float = 7.5, starting_form: str = "disodium_salt", ntp_species: str = "equimolar_mix", naoh_stock_m: float = 5.0) -> NTPNeutralizationResult
create_custom_buffer(name: str, components: List[Dict[str, Any]], ph: str = "7.5", target_volume_ml: float = 1000.0, storage: str = "Room temperature", safety: Optional[str] = None, save_to_disk: bool = False) -> BufferRecipeResult
```

### Precipitation & Clean-up (`biolabcalc.precipitation`)

```python
calculate_precipitation(
    sample_volume_ul: float,
    nucleic_acid: str = "dna",
    alcohol: str = "ethanol",
    salt: str = "naoac",
    low_concentration_carrier: bool = True,
    target_resuspension_conc_ng_ul: Optional[float] = None,
    estimated_total_ng: Optional[float] = None
) -> PrecipitationProtocol

calculate_phenol_chloroform_extraction(
    sample_volume_ul: float,
    nucleic_acid: str = "rna",
    phenol_ph: Optional[float] = None
) -> PhenolChloroformProtocol
```

### Laboratory Reporting & Dynamic QC Mapping (`biolabcalc.lab_report`)

The `biolabcalc.lab_report` module manages structured laboratory notebook sessions, automated measurement extraction, compliance audits, and multi-format exports (Markdown, Excel `.xlsx`, CSV, and JSON).

```python
auto_record(
    result: Any,
    report: Optional[LabReport] = None,
    sample_id: str = "Sample-1",
    notes: str = "",
) -> List[MeasurementRecord]
```

- **Dynamic Parameter Extraction**: Automatically inspects dataclass fields or dictionary keys and maps quantitative parameters into structured `MeasurementRecord` entries:
  1. **`PCRResult` & `PCROptimizationResult`**: Amplicon Length (`bp`), Template Input (`ng`), Amplicon Yield (`ng` and `pmol`), PCR Efficiency (`%`, target 100%, tolerance 20%), dNTP Initial / Consumed (`nmol`), Annealing Temp (`°C`), Extension Time (`s`), GC Content (`%`).
  2. **`IVTYieldResult` & `IVTResult`**: RNA Length (`nt`), RNA Molecular Weight (`Da`), RNA Yield (`µg` and `pmol`), Transcript Turnover Ratio (`x`), NTP Incorporation (`%`, target 100%, tolerance 30%), Overall Efficiency (`%`), Pyrophosphate Released (`µg`), Optimal Incubation Time (`h`).
  3. **`DigestSetupResult`**: DNA Mass (`µg`), Reaction Volume (`µL`), Incubation Temperature (`°C`), Incubation Time (`min`).
  4. **`ProteinYieldResult` & `ProteinAnalysis`**: Protein Concentration (`mg/mL`), Total Protein Yield (`mg`), Molarity (`µM`), Molecular Weight (`Da`), Extinction Coefficient (reduced, `M⁻¹cm⁻¹`).
  5. **`NanoDropPurityResult`**: $A_{260}$, $A_{280}$, $A_{230}$ (`AU`), $A_{260}/A_{280}$ ratio (target 1.8 for DNA or 2.0 for RNA, tolerance 15%), $A_{260}/A_{230}$ ratio (target 2.0, tolerance 20%), Corrected Concentration (`ng/µL`).
  6. **`SolutionRecipeResult`**: Target Molarity (`µM`), Required Mass (`µg`), Actual Concentration (`ng/µL`), Sequence-Specific Expected $A_{260}$ (`AU`).
  7. **`LigationSetupResult`**: Vector Mass (`ng`), Insert Mass (`ng`), Insert:Vector Molar Ratio, Vector pmol, Insert pmol.
  8. **`GibsonAssemblyResult`**: Vector Mass (`ng`), Total DNA pmol, Individual Insert Masses (`ng`).
  9. **`GoldenGateResult`**: Vector Mass (`ng`), Total DNA Mass (`ng`), Insert:Vector Molar Ratio.
  10. **`BufferRecipeResult` & `HepesIVTBufferResult`**: Buffer Volume (`mL`), Target pH.
  11. **`EcoliGrowthResult` & `PlasmidYieldResult`**: Doubling Time (`min`), Time to Target $OD_{600}$ (`h`), Target Cells/mL, Culture Volume (`mL`), Plasmid Yield (`µg`).
  12. **`MolecularWeightResult`**: Sequence Length (`nt` or `aa`), Average MW (`Da`), GC Content (`%`).

#### `LabReport` Session Management & Serialization

```python
class LabReport:
    @classmethod
    def load_or_create(cls, filepath: str, title: str = "Laboratory Experiment Report") -> LabReport:
        """Load an existing report from file if present, or create a new empty report session."""

    @classmethod
    def from_json(cls, json_str_or_path: str) -> LabReport:
        """Load a LabReport and its records from a JSON string or file path."""

    def add_record(self, sample_id: str, parameter: str, value: float, unit: str, target: Optional[float] = None, tolerance_pct: Optional[float] = None, notes: str = "") -> MeasurementRecord: ...
    def to_markdown(self, filepath: Optional[str] = None) -> str: ...
    def to_excel(self, filepath: str) -> str: ...
    def to_csv(self, filepath: str) -> str: ...
    def to_json(self, filepath: Optional[str] = None) -> str: ...
```

- **`LabReport.load_or_create(filepath, title=...)`**: Reads an existing `.json` report file if present on disk, deserializing its full history and measurements via `from_json`. If the file does not exist, instantiates a fresh `LabReport` session with the specified title. This facilitates multi-step CLI executions and iterative workflows where measurements accumulate into a continuous audit ledger.
- **`LabReport.from_json(json_str_or_path)`**: Reconstructs an identical `LabReport` instance from a JSON string or filesystem path, restoring title, experimenter, project metadata, conclusion statements, and all `MeasurementRecord` entries including timestamps, evaluated tolerance bounds, and `PASS`/`WARN` compliance statuses.

---

### End-to-End Orchestrated Workflows (`biolabcalc.workflows`)

The `biolabcalc.workflows` module provides high-level automated execution pipelines for complex multi-step laboratory protocols. Each workflow automatically links consecutive calculators and logs all intermediate metrics into a `LabReport`.

#### `cloning_workflow`

```python
def cloning_workflow(
    primer_fwd: Optional[str] = None,
    primer_rev: Optional[str] = None,
    amplicon_len_bp: int = 1000,
    template_ng: float = 10.0,
    vector_length_bp: int = 3000,
    insert_length_bp: Optional[int] = None,
    enzyme_1: str = "EcoRI",
    enzyme_2: Optional[str] = "BamHI",
    dna_mass_ug: float = 1.0,
    assembly_method: str = "ligation",
    molar_ratio: float = 3.0,
    target_od600: float = 0.6,
    report: Optional[LabReport] = None,
    sample_id: str = "Clone-1",
    notes: str = "Molecular cloning workflow",
) -> CloningWorkflowResult
```

Chains 6 discrete molecular biology operations into a unified pipeline:
1. **Primer Thermodynamics & Cycling Optimization**: Computes $T_m$, GC%, and dimer/hairpin risks for forward and reverse primers; determines optimal annealing temperature ($T_a$) and extension time.
2. **PCR Kinetics Simulation**: Simulates exponential amplification, amplicon yield ($\text{ng}$ and $\text{pmol}$), and dNTP exhaustion across 30 cycles.
3. **Agarose Gel Electrophoresis Simulation**: Predicts band migration distances against a 1 kb DNA ladder for both amplicon and vector fragments.
4. **Restriction Enzyme Digestion**: Formulates single or double digest setups with buffer compatibility recommendations and incubation parameters.
5. **Molecular Assembly Stoichiometry**: Calculates component masses and molar excess for standard T4 DNA ligation, isothermal Gibson Assembly, or Type IIS Golden Gate assembly.
6. **Bacterial Transformation & Growth**: Models *E. coli* post-transformation recovery, doubling time, and incubation duration required to achieve target harvest density ($OD_{600}$).
7. **Automated Audit Logging**: Registers all critical parameters into the returned `CloningWorkflowResult.report`.

#### `ivt_workflow`

```python
def ivt_workflow(
    rna_seq: str,
    reaction_volume_ul: float = 20.0,
    target_yield_ug: Optional[float] = None,
    template_dna_ng: Optional[float] = 1000.0,
    buffer_type: str = "hepes",
    target_buffer_volume_ml: float = 50.0,
    precipitation_alcohol: str = "ethanol",
    precipitation_salt: str = "naoac",
    report: Optional[LabReport] = None,
    sample_id: str = "IVT-Batch-1",
    notes: str = "IVT synthesis workflow",
) -> IVTWorkflowResult
```

Chains 5 discrete *in vitro* transcription operations into an mRNA synthesis pipeline:
1. **Transcript Molecular Weight & Sequence Assessment**: Calculates average molecular weight, GC content, and sequence-specific extinction coefficient.
2. **IVT Yield Kinetics & Substrate Turnover**: Predicts microgram RNA yield, transcript turnover ratio per template DNA, NTP consumption, and byproduct pyrophosphate ($\text{PPi}$) release.
3. **Incubation Duration Optimization**: Recommends optimal transcription incubation time based on transcript length and target yield to prevent premature degradation.
4. **Reaction Buffer Formulation**: Generates 10X/5X HEPES-KOH IVT buffer recipe with physiological temperature compensation ($\Delta\text{pH}/\Delta T = -0.014/\text{°C}$).
5. **Nucleic Acid Precipitation Protocol**: Formulates downstream alcohol precipitation (ethanol or isopropanol) and salt conditions for clean transcript recovery.
6. **Automated Audit Logging**: Registers all synthesis metrics into the returned `IVTWorkflowResult.report`.

---

## 3. Dataclass Return Types Specification

### 1. `SolutionRecipeResult`
Returned by `prepare_standard_solution`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `target_molarity_um` | `float` | Target solution concentration in micromolar ($\mu\text{M}$) |
| `target_volume_ul` | `float` | Target preparation volume in microliters ($\mu\text{L}$) |
| `sequence` | `str` | Biomolecule sequence string |
| `seq_type` | `str` | Molecule type (`rna`, `dna`, `ssdna`, `dsdna`, `protein`) |
| `end_5` | `str` | 5' terminal phosphorylation state (`hydroxyl`, `triphosphate`, etc.) |
| `length_nt` | `int` | Sequence length in nucleotides or amino acids |
| `molecular_weight` | `float` | Molecular weight in $\text{g/mol}$ ($\text{Da}$) |
| `base_counts` | `Dict[str, int]` | Frequency count of each individual nucleotide |
| `sequence_extinction_coeff_260` | `int` | Nearest-neighbor molar extinction coefficient at 260 nm ($\text{M}^{-1}\text{cm}^{-1}$) |
| `sequence_specific_conversion_factor` | `float` | Conversion factor ($\mu\text{g/mL per } A_{260}$) derived from sequence |
| `required_moles_nmol` | `float` | Required molar quantity in nanomoles |
| `required_moles_pmol` | `float` | Required molar quantity in picomoles |
| `required_mass_ug` | `float` | Required sample mass in micrograms |
| `required_mass_ng` | `float` | Required sample mass in nanograms |
| `actual_concentration_ng_ul` | `float` | Final physical concentration in $\text{ng/}\mu\text{L}$ |
| `expected_nanodrop_a260_sequence_specific` | `float` | Expected 10 mm normalized $A_{260}$ reading using nearest-neighbor $\varepsilon_{260}$ |
| `expected_nanodrop_a260_generic_factor` | `float` | Expected 10 mm normalized $A_{260}$ using standard conversion factors |
| `expected_nanodrop_display_ng_ul_generic_mode` | `float` | Predicted display reading on a NanoDrop in standard RNA/DNA mode |
| `expected_nanodrop_a260_1mm` | `float` | Predicted raw unscaled absorbance reading across a 1 mm physical pedestal |
| `expected_a260_a280_ratio` | `float` | Benchmark purity ratio expected for an uncontaminated sample |
| `stock_volume_needed_ul` | `Optional[float]` | Volume of stock solution to pipette (if stock concentration provided) |
| `buffer_volume_needed_ul` | `Optional[float]` | Volume of diluent buffer to bring to final volume |
| `preparation_instructions` | `str` | Formatted pipetting instructions for the bench |

---

### 2. `GibsonAssemblyResult`
Returned by `calculate_gibson_assembly`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `vector_length_bp` | `int` | Destination vector length in base pairs |
| `insert_lengths_bp` | `Tuple[int, ...]` | Ordered list of insert fragment lengths in base pairs |
| `vector_mass_ng` | `float` | Recommended vector mass input in nanograms |
| `insert_masses_ng` | `Tuple[float, ...]` | Recommended mass inputs for each insert fragment in nanograms |
| `total_dna_pmol` | `float` | Total DNA input in picomoles (ideal range: $0.02\text{--}0.2\text{ pmol}$) |
| `reagent_volumes` | `Dict[str, float]`| Pipetting recipe mapping reagents to volumes in $\mu\text{L}$ |
| `incubation_protocol` | `str` | Incubation temperature and time guidelines |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `vector_bp` | `int` | `self.vector_length_bp` | Vector size in base pairs |
| `vector_ng` | `float` | `self.vector_mass_ng` | Vector mass in nanograms |
| `insert_bp` | `Tuple[int, ...]` | `self.insert_lengths_bp` | Insert sizes in base pairs |
| `insert_ng` | `Tuple[float, ...]` | `self.insert_masses_ng` | Insert masses in nanograms |
| `total_pmol` | `float` | `self.total_dna_pmol` | Total DNA amount in picomoles |

---

### 3. `GoldenGateResult`
Returned by `calculate_golden_gate_assembly`. Also accessible via class alias `GoldenGatePlan`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `enzyme` | `str` | Type IIS restriction enzyme (e.g., `'BsaI-HFv2'`) |
| `vector_length_bp` | `int` | Vector length in base pairs |
| `insert_lengths_bp` | `Tuple[int, ...]` | Lengths of all insert fragments in base pairs |
| `vector_mass_ng` | `float` | Vector mass input in nanograms |
| `vector_fmol` | `float` | Vector molar quantity in femtomoles |
| `insert_masses_ng` | `Tuple[float, ...]` | Insert mass inputs in nanograms |
| `insert_fmols` | `Tuple[float, ...]` | Insert molar quantities in femtomoles |
| `insert_to_vector_ratio` | `float` | Configured molar ratio (typically $2:1$) |
| `total_dna_mass_ng` | `float` | Cumulative DNA mass in reaction |
| `reaction_volume_ul` | `float` | Total assembly reaction volume in $\mu\text{L}$ |
| `reagent_volumes` | `Dict[str, float]`| Pipetting recipe mapping reagents to volumes |
| `thermocycling_protocol` | `Tuple[str, ...]` | Digestion-ligation temperature cycling program |
| `notes` | `Tuple[str, ...]` | Enzyme handling and reaction assembly guidance |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `vector_ng` | `float` | `self.vector_mass_ng` | Vector mass in nanograms |
| `insert_ng` | `Tuple[float, ...]` | `self.insert_masses_ng` | Insert masses in nanograms |
| `total_ng` | `float` | `self.total_dna_mass_ng` | Cumulative DNA mass in nanograms |
| `vector_bp` | `int` | `self.vector_length_bp` | Vector size in base pairs |
| `insert_bp` | `Tuple[int, ...]` | `self.insert_lengths_bp` | Insert sizes in base pairs |
| `volume_ul` | `float` | `self.reaction_volume_ul` | Total reaction volume in $\mu\text{L}$ |
| `ratio` | `float` | `self.insert_to_vector_ratio` | Insert-to-vector molar ratio |

---

### 4. `DigestSetupResult`
Returned by `plan_restriction_digest`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `enzyme_1` | `RestrictionEnzyme`| First restriction enzyme object |
| `enzyme_2` | `Optional[RestrictionEnzyme]`| Second restriction enzyme object (if double digest) |
| `dna_mass_ug` | `float` | Substrate DNA input in micrograms |
| `reaction_volume_ul` | `float` | Total digestion volume in microliters |
| `recommended_buffer` | `str` | Buffer providing $\ge 100\%$ relative activity for all enzymes |
| `incubation_temp_celsius` | `int` | Optimal incubation temperature (°C) |
| `incubation_time_min` | `int` | Recommended incubation time in minutes |
| `heat_inactivation` | `str` | Heat inactivation temperature and time (or column clean-up) |
| `reagent_volumes` | `Dict[str, float]`| Complete pipetting recipe |
| `star_activity_warning` | `bool` | True if enzyme volume exceeds 10% of total reaction |
| `notes` | `Tuple[str, ...]` | Star activity and methylation compatibility warnings |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `volume_ul` | `float` | `self.reaction_volume_ul` | Total digestion volume in $\mu\text{L}$ |
| `mass_ug` | `float` | `self.dna_mass_ug` | Substrate DNA mass in $\mu\text{g}$ |
| `buffer` | `str` | `self.recommended_buffer` | Recommended digestion buffer name |
| `temp_celsius` | `int` | `self.incubation_temp_celsius` | Incubation temperature (°C) |
| `time_min` | `int` | `self.incubation_time_min` | Incubation duration (minutes) |

---

### 5. `LigationSetupResult`
Returned by `calculate_ligation`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `vector_length_bp` | `int` | Vector length in base pairs |
| `insert_length_bp` | `int` | Insert length in base pairs |
| `vector_mass_ng` | `float` | Vector mass in nanograms |
| `insert_mass_ng` | `float` | Insert mass in nanograms |
| `molar_ratio_insert_to_vector` | `float`| Configured molar ratio (typically $3:1$) |
| `vector_pmol` | `float` | Vector molar quantity in picomoles |
| `insert_pmol` | `float` | Insert molar quantity in picomoles |
| `reagent_volumes` | `Dict[str, float]`| Pipetting volumes for ligation reaction |
| `incubation_guidelines` | `str` | Incubation protocol (16°C overnight or 22°C for 2h) |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `vector_bp` | `int` | `self.vector_length_bp` | Vector size in base pairs |
| `insert_bp` | `int` | `self.insert_length_bp` | Insert size in base pairs |
| `vector_ng` | `float` | `self.vector_mass_ng` | Vector mass in nanograms |
| `insert_ng` | `float` | `self.insert_mass_ng` | Insert mass in nanograms |
| `ratio` | `float` | `self.molar_ratio_insert_to_vector` | Insert-to-vector molar ratio |

---

### 6. `TransferConditionsResult`
Returned by `calculate_transfer_conditions`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `target_mw_kda` | `float` | Target protein molecular mass in kDa |
| `transfer_system` | `str` | Method: `wet_tank`, `semi_dry`, or `fast_semi_dry` |
| `membrane_type` | `str` | Membrane material: `pvdf` or `nitrocellulose` |
| `pore_size_um` | `float` | Membrane pore size ($0.2\text{ }\mu\text{m}$ for $<20\text{ kDa}$; $0.45\text{ }\mu\text{m}$ for $\ge 20\text{ kDa}$) |
| `activation_required` | `bool` | True if membrane requires methanol pre-wetting |
| `activation_instructions` | `str` | Step-by-step pre-wetting and equilibration protocol |
| `transfer_buffer_name` | `str` | Recommended transfer buffer formulation |
| `transfer_buffer_recipe` | `Dict[str, str]` | Chemical recipe components for transfer buffer |
| `voltage_or_current` | `str` | Electrical parameters (e.g., `'100V constant'` or `'2.5A'`) |
| `duration_minutes` | `int` | Recommended transfer duration in minutes |
| `temperature_conditions` | `str` | Cooling conditions (e.g., `'4°C with ice pack'`) |
| `expert_tips` | `List[str]` | SDS/methanol tuning advice for high/low MW proteins |

---

### 7. `LysateLoadingResult`
Returned by `calculate_lysate_loading`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `lysate_conc_mg_ml` | `float` | Stock cell lysate total protein concentration ($\text{mg/mL}$) |
| `target_protein_ug_per_lane` | `float` | Target total protein loaded per lane ($\mu\text{g}$) |
| `num_lanes` | `int` | Number of planned gel lanes |
| `lysate_volume_per_lane_ul` | `float` | Volume of lysate required per lane ($\mu\text{L}$) |
| `sample_buffer_volume_per_lane_ul` | `float` | Volume of 4X loading buffer per lane ($\mu\text{L}$) |
| `reducing_agent_volume_ul` | `float` | Volume of 1M DTT or $\beta$-ME required |
| `diluent_volume_ul` | `float` | Volume of buffer or water for volume normalization |
| `total_volume_per_lane_ul` | `float` | Total loading volume per well |
| `master_mix_recipe` | `Dict[str, float]`| Pooled sample preparation master mix |
| `denaturation_temperature_celsius` | `int` | Denaturation temperature (95°C standard; 70°C for membrane proteins) |
| `denaturation_time_minutes` | `int` | Denaturation heating duration |
| `normalization_recommendation` | `str` | Guidance on equalizing lane loading volumes |
| `notes` | `List[str]` | Protocol precautions (e.g., transmembrane precipitation warnings) |

---

### 8. `WesternTroubleshootingResult`
Returned by `troubleshoot_western_blot`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `symptom` | `str` | Reported blot defect (e.g., `'ghost_bands'`, `'high_background'`) |
| `likely_causes` | `List[str]` | Prioritized biochemical and technical root causes |
| `corrective_actions` | `List[str]` | Actionable bench remedies for subsequent runs |
| `preventative_protocol` | `str` | Best practice guidelines to permanently resolve artifact |

---

### 9. `DegreeOfLabelingResult`
Returned by `calculate_degree_of_labeling`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `molecule_type` | `str` | Macromolecule class (`protein` or `oligonucleotide`) |
| `fluorophore_name` | `str` | Attached dye identifier |
| `absorbance_max_dye` | `float` | Peak absorbance of attached fluorophore ($A_{\text{max}}$) |
| `absorbance_corrected_biomolecule`| `float` | Absorbance at 280/260 nm corrected for dye spectral crossover |
| `biomolecule_concentration_um` | `float` | Concentration of target macromolecule in $\mu\text{M}$ |
| `dye_concentration_um` | `float` | Concentration of attached dye in $\mu\text{M}$ |
| `degree_of_labeling` | `float` | Moles of dye per mole of biomolecule |
| `labeling_efficiency_percent` | `float` | Conjugation efficiency relative to stoichiometric target |
| `interpretation` | `str` | Clinical/biochemical assessment of conjugation quality |

---

### 10. `GelLaneSimulation` & `GelBand`
Returned by `simulate_gel`.

#### `GelLaneSimulation` Fields:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `ladder_name` | `str` | Reference ladder name |
| `sample_sizes` | `Tuple[float, ...]` | Input sample fragment sizes |
| `ladder_bands` | `Tuple[GelBand, ...]`| Calibrated ladder bands with calculated $R_f$ |
| `sample_bands` | `Tuple[GelBand, ...]`| Sample bands with calculated $R_f$ |
| `recommended_gel_percentage` | `str` | Recommended matrix percentage (e.g., `'1.0%'` or `'10-12% SDS-PAGE'`) |
| `ascii_visualization` | `str` | Multi-line formatted terminal ASCII graphic |

**Ergonomic Property Aliases (`GelLaneSimulation`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `bands` | `Tuple[GelBand, ...]` | `self.sample_bands` | Sample bands on the simulated gel |
| `ladder` | `Tuple[GelBand, ...]` | `self.ladder_bands` | Reference ladder bands |
| `ladder_key` | `str` | `self.ladder_name` | Ladder catalog key |
| `ascii` | `str` | `self.ascii_visualization` | ASCII gel migration graphic |
| `gel_percentage` | `str` | `self.recommended_gel_percentage` | Recommended agarose/acrylamide matrix % |

#### `GelBand` Fields & Aliases:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `size` | `float` | DNA fragment or protein molecular weight |
| `unit` | `str` | Unit string (`'bp'` or `'kDa'`) |
| `relative_migration_rf` | `float` | Relative electrophoretic migration coefficient ($0.0\text{--}1.0$) |
| `is_reference` | `bool` | True if this band serves as prominent ladder reference marker |
| `label` | `str` | Formatted size label |

**Ergonomic Property Aliases (`GelBand`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `rf` | `float` | `self.relative_migration_rf` | Relative migration distance $R_f$ |
| `size_bp` | `float` | `self.size` | Band size in base pairs |
| `length_bp` | `float` | `self.size` | Band size in base pairs |

---

### 11. `EcoliGrowthResult`
Returned by `calculate_ecoli_growth`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `initial_od600` | `float` | Starting culture optical density |
| `target_od600` | `float` | Target harvest/induction optical density |
| `temperature_celsius` | `float` | Culture incubation temperature (°C) |
| `media` | `str` | Broth type (`LB`, `2xYT`, `TB`, `M9`) |
| `doubling_time_min` | `float` | Generation doubling time in minutes |
| `growth_rate_per_hour` | `float` | Exponential specific growth rate $\mu$ ($\text{h}^{-1}$) |
| `num_doublings` | `float` | Total cell division generations required |
| `hours_to_target_od` | `float` | Duration in decimal hours |
| `formatted_time` | `str` | Human-readable schedule string (e.g., `'2h 15m'`) |
| `target_cells_per_ml` | `float` | Estimated cell concentration at target OD |
| `warnings` | `List[str]` | Aeration and stationary phase warnings |

---

### 12. `PlasmidYieldResult`
Returned by `estimate_plasmid_yield`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `plasmid_type` | `str` | Replicon origin (e.g., `'pUC'`, `'pET'`, `'pBR322'`) |
| `plasmid_length_bp` | `int` | Vector length in base pairs |
| `culture_volume_ml` | `float` | Bacterial culture volume in mL |
| `final_od600` | `float` | Culture density at harvest |
| `total_bacterial_cells` | `float` | Estimated total biomass cell count |
| `plasmid_copies_per_cell` | `int` | Vector copy number per bacterium |
| `total_plasmid_copies` | `float` | Cumulative plasmid molecules |
| `theoretical_yield_ug` | `float` | 100% stoichiometric yield in micrograms |
| `typical_miniprep_yield_ug` | `float` | Expected silica column kit recovery (~55%) |

---

### 13. `ProteinInductionResult`
Returned by `optimize_protein_induction`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `protein_mw_da` | `float` | Target recombinant protein molecular mass in Da |
| `culture_volume_ml` | `float` | Culture harvest volume in mL |
| `final_od600` | `float` | Culture density at harvest |
| `total_cellular_protein_mg` | `float` | Total host cellular protein biomass in mg |
| `expression_percent_of_total`| `float` | Target protein expression percentage of total protein |
| `recombinant_protein_yield_mg`| `float` | Expected recombinant protein mass in mg |
| `recombinant_protein_nmol` | `float` | Expected recombinant protein molar quantity in nmol |
| `recombinant_protein_yield_ng`| `float` | Expected yield in nanograms |
| `recommended_conditions` | `str` | IPTG inducer concentration and temperature advice |

---

### 14. `PCROptimizationResult`
Returned by `optimize_pcr_protocol`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `annealing_temp_celsius` | `float` | Calculated optimal annealing temperature ($T_a$) |
| `denaturation_temp_celsius`| `float` | Initial/cycling denaturation temperature (°C) |
| `extension_time_seconds` | `int` | Polymerase extension duration in seconds |
| `extension_temp_celsius` | `float` | Extension temperature (°C) |
| `polymerase` | `str` | Polymerase brand/fidelity class |
| `amplicon_len_bp` | `int` | Target amplicon length in bp |
| `gc_percent` | `float` | Amplicon GC content |
| `touchdown_initial_ta` | `float` | Initial annealing temperature for touchdown PCR |
| `touchdown_cycles` | `int` | Number of touchdown cycles |
| `recommended_additives` | `List[str]` | Additive recommendations (DMSO, betaine, $\text{Mg}^{2+}$) |
| `cycling_protocol_summary`| `str` | Complete thermal cycling profile string |

---

### 15. `PCRResult` & `MasterMixItem`
Returned by `calculate_pcr_kinetics` and `build_master_mix`. Also accessible via class aliases `PCRReaction = PCRResult` and `PCRMasterMix = MasterMixItem`.

#### `PCRResult` Fields:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `amplicon_length_bp` | `int` | Amplicon length in base pairs |
| `amplicon_mw` | `float` | Amplicon molecular weight in Da |
| `template_initial_copies` | `float` | Input template copy count |
| `template_initial_ng` | `float` | Input template mass in nanograms |
| `amplicon_yield_ng` | `float` | Synthesized amplicon mass in nanograms |
| `amplicon_yield_pmol` | `float` | Synthesized amplicon molar yield in picomoles |
| `amplicon_final_copies` | `float` | Final amplicon copy count |
| `cycles_run` | `int` | Number of completed cycles |
| `efficiency` | `float` | Cycle efficiency decimal ($0.0\text{--}1.0$) |
| `efficiency_percent` | `float` | Cycle efficiency percentage |
| `dntp_initial_nmol` | `Dict[str, float]`| Starting nanomoles of each dNTP |
| `dntp_consumed_nmol` | `Dict[str, float]`| Nanomoles of each dNTP incorporated into DNA |
| `dntp_remaining_um` | `Dict[str, float]`| Residual micromolar concentration of each dNTP |
| `limiting_dntp` | `str` | First dNTP exhausted based on sequence |
| `dntp_exhaustion_cycle` | `Optional[int]` | Cycle number at which dNTP exhaustion triggers plateau |
| `theoretical_max_amplicon_ug`| `float` | Maximum attainable yield under dNTP supply |
| `limiting_reagent` | `str` | Identity of limiting reaction component |

**Ergonomic Property Aliases (`PCRResult`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `length_bp` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `size_bp` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `length` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `size` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `mw` | `float` | `self.amplicon_mw` | Amplicon molecular weight in Da |
| `molecular_weight` | `float` | `self.amplicon_mw` | Amplicon molecular weight in Da |
| `yield_ng` | `float` | `self.amplicon_yield_ng` | Amplicon mass yield in ng |
| `yield_pmol` | `float` | `self.amplicon_yield_pmol` | Amplicon molar yield in pmol |
| `cycles` | `int` | `self.cycles_run` | Total cycles completed |

#### `MasterMixItem` Fields & Aliases:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `component` | `str` | Reaction component name (buffer, primers, dNTPs, enzyme, water) |
| `volume_per_reaction_ul`| `float` | Volume required for a single reaction ($\mu\text{L}$) |
| `total_volume_ul` | `float` | Scaled master mix volume including overage ($\mu\text{L}$) |
| `final_concentration` | `str` | Target final reaction concentration string |

**Ergonomic Property Aliases (`MasterMixItem`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `name` | `str` | `self.component` | Reagent name |
| `volume_ul` | `float` | `self.volume_per_reaction_ul` | Volume per single reaction in $\mu\text{L}$ |
| `per_rxn_ul` | `float` | `self.volume_per_reaction_ul` | Volume per single reaction in $\mu\text{L}$ |
| `total_ul` | `float` | `self.total_volume_ul` | Total bulk master mix volume in $\mu\text{L}$ |
| `conc` | `str` | `self.final_concentration` | Working concentration string |

---

### 16. `IVTResult`
Returned by `calculate_ivt_yield`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `rna_length` | `int` | Final synthesized transcript length in nt |
| `rna_sequence` | `str` | Cleaned transcript sequence |
| `rna_mw` | `float` | Transcript molecular weight in Da |
| `reaction_volume_ul` | `float` | Total reaction volume in $\mu\text{L}$ |
| `rna_yield_ug` | `float` | Synthesized RNA mass in micrograms |
| `rna_yield_pmol` | `float` | Synthesized RNA molar yield in picomoles |
| `theoretical_max_yield_ug` | `float` | Upper-bound yield limited by stoichiometric NTP supply |
| `limiting_ntp` | `str` | First NTP species exhausted |
| `ntp_initial_mm` | `Dict[str, float]`| Initial millimolar concentration per NTP |
| `ntp_consumed_nmol` | `Dict[str, float]`| Nanomoles incorporated into RNA per NTP |
| `ntp_remaining_mm` | `Dict[str, float]`| Residual concentration per NTP |
| `ntp_incorporation_percent`| `Dict[str, float]`| Percent substrate converted per NTP |
| `overall_efficiency_percent`| `float` | Overall conversion efficiency |
| `pyrophosphate_released_nmol`| `float` | Molar quantity of byproduct $\text{PPi}$ released |
| `pyrophosphate_released_ug` | `float` | Mass of byproduct $\text{PPi}$ released |
| `transcript_turnover_ratio`| `Optional[float]` | RNA transcript copies produced per template DNA |
| `free_mg_initial_mm` | `float` | Free unchelated magnesium remaining |
| `promoter_detected` | `Optional[str]` | Trimmed promoter name (`T7`, `T3`, `SP6`) |
| `promoter_trimmed_nt` | `int` | Number of upstream promoter nucleotides excised |
| `added_5prime_gs` | `int` | Number of 5' Guanines prepended for initiation |
| `initiation_efficiency_rating`| `str` | Efficiency classification (`OPTIMAL`, `MODERATE`, `POOR`) |
| `initiation_recommendations`| `List[str]` | Sequence recommendations to optimize initiation |
| `warnings` | `List[str]` | $\text{PPi}$ precipitation and pH shift warnings |
| `cap_analog` | `Optional[str]` | Co-transcriptional cap analog used |
| `predicted_capping_efficiency_percent`| `Optional[float]`| Estimated capping percentage |
| `modified_ntp` | `Optional[str]` | Modified nucleotide replacement (e.g., `'m1Psi'`) |
| `modified_mw` | `Optional[float]` | Molecular weight incorporating nucleotide modification |
| `recommended_incubation_hours`| `float` | Recommended reaction incubation time |
| `protons_released_nmol` | `float` | Hydrogen ions released during phosphodiester synthesis |
| `buffer_recommendation` | `str` | Buffer evaluation (HEPES vs. Tris) |
| `hepes_vs_tris_comparison` | `str` | Comparative buffering capacity assessment |
| `end_5` | `str` | 5' terminal phosphorylation state |
| `end_3` | `str` | 3' terminal phosphorylation state |
| `backbone` | `str` | Internucleotide backbone chemistry |

---

### 17. `MolecularWeightResult`
Returned by `calculate_dna_mw`, `calculate_rna_mw`, and `calculate_protein_mw`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sequence` | `str` | Cleaned uppercase sequence |
| `seq_type` | `str` | Molecule type (`dsDNA`, `ssDNA`, `ssRNA`, `Protein`) |
| `length` | `int` | Length in nucleotides or residues |
| `average_mw` | `float` | Average isotopic molecular mass in Daltons ($\text{g/mol}$) |
| `monoisotopic_mw` | `float` | Monoisotopic molecular mass in Daltons |
| `base_counts` | `Dict[str, int]` | Frequency count of each monomer |
| `gc_content` | `float` | GC percentage (nucleic acids) |
| `end_5` | `str` | 5' terminal chemistry |
| `end_3` | `str` | 3' terminal chemistry |
| `backbone` | `str` | Backbone linkage chemistry |
| `formula_delta` | `str` | Mass shift summary relative to default standard |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `molecular_weight` | `float` | `self.average_mw` | Average molecular weight in Daltons |
| `mw` | `float` | `self.average_mw` | Short alias for molecular weight in Daltons |
| `molecular_weight_da`| `float` | `self.average_mw` | Explicit Dalton-unit alias for molecular weight |
| `mw_da` | `float` | `self.average_mw` | Short Dalton-unit alias for molecular weight |
| `avg_mw` | `float` | `self.average_mw` | Average molecular weight in Daltons |
| `mono_mw` | `float` | `self.monoisotopic_mw` | Monoisotopic molecular weight in Daltons |
| `monoisotopic_mw_da`| `float` | `self.monoisotopic_mw` | Monoisotopic molecular weight in Daltons |
| `gc` | `float` | `self.gc_content` | GC content percentage |
| `gc_pct` | `float` | `self.gc_content` | GC content percentage |
| `seq` | `str` | `self.sequence` | Cleaned sequence string |

---

### 18. `PrimerAnalysis`
Returned by `analyze_primer`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sequence` | `str` | 5' to 3' primer sequence |
| `length` | `int` | Oligonucleotide length in nucleotides |
| `tm_celsius` | `float` | SantaLucia nearest-neighbor melting temperature ($T_m$) |
| `gc_percent` | `float` | Guanine-Cytosine content percentage |
| `gc_clamp_count` | `int` | Number of G/C bases within the 5 terminal 3' positions |
| `has_gc_clamp` | `bool` | True if $3'$ end possesses at least one G or C |
| `delta_h_kcal` | `float` | Nearest-neighbor enthalpy $\Delta H^\circ$ ($\text{kcal/mol}$) |
| `delta_s_cal` | `float` | Nearest-neighbor entropy $\Delta S^\circ$ ($\text{cal/(mol}\cdot\text{K)}$) |
| `delta_g_37_kcal` | `float` | Free energy $\Delta G_{37}^\circ$ ($\text{kcal/mol}$) |
| `homopolymer_warning` | `bool` | True if sequence contains $\ge 4$ identical consecutive bases |
| `dimer_score` | `int` | Self-dimerization penalty score |
| `hairpin_score` | `int` | Stem-loop hairpin formation penalty score |
| `quality_score` | `float` | Overall thermodynamic quality score ($0\text{--}100$) |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `length_nt` | `int` | `self.length` | Primer length in nucleotides |
| `tm` | `float` | `self.tm_celsius` | Melting temperature ($T_m$) in °C |
| `gc` | `float` | `self.gc_percent` | GC content percentage |
| `gc_pct` | `float` | `self.gc_percent` | GC content percentage |
| `seq` | `str` | `self.sequence` | 5' to 3' primer sequence string |

---

### 19. `PrimerPair`
Returned by `design_primers`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `forward_primer` | `PrimerAnalysis`| Thermodynamic analysis of forward primer |
| `reverse_primer` | `PrimerAnalysis`| Thermodynamic analysis of reverse primer |
| `amplicon_length_bp` | `int` | Expected PCR product length in base pairs |
| `tm_difference` | `float` | Absolute difference between primer melting temperatures ($\Delta T_m$) |
| `product_start` | `int` | 1-based start coordinate on template |
| `product_end` | `int` | 1-based end coordinate on template |
| `pair_quality_score` | `float` | Composite pair quality metric |
| `heterodimer_score` | `int` | Cross-primer hybridization penalty score |
| `three_prime_heterodimer_score`| `int` | Primer-dimer penalty specifically at $3'$ ends |
| `heterodimer_warning` | `bool` | True if significant cross-dimer risk exists |

**Ergonomic Property Aliases:**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `forward` | `PrimerAnalysis` | `self.forward_primer` | Forward primer analysis object |
| `reverse` | `PrimerAnalysis` | `self.reverse_primer` | Reverse primer analysis object |
| `fwd` | `PrimerAnalysis` | `self.forward_primer` | Forward primer convenience alias |
| `rev` | `PrimerAnalysis` | `self.reverse_primer` | Reverse primer convenience alias |
| `amplicon_bp` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `length_bp` | `int` | `self.amplicon_length_bp` | Amplicon size in base pairs |
| `delta_tm` | `float` | `self.tm_difference` | Difference in primer melting temperatures ($\Delta T_m$) |

---

### 20. `ExtinctionCoefficientResult`
Returned by `calculate_extinction_coefficient`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sequence` | `str` | Polypeptide sequence |
| `length` | `int` | Number of amino acids |
| `molecular_weight` | `float` | Polypeptide molecular weight in Da |
| `extinction_coeff_m_cm` | `int` | Molar extinction coefficient $\varepsilon_{280}$ ($\text{M}^{-1}\text{cm}^{-1}$) |
| `a280_1mg_ml` | `float` | Absorbance at 280 nm for a $1.0\text{ mg/mL}$ solution in a 1 cm cuvette |
| `tryptophan_count` | `int` | Count of Trp (W) residues ($5,500\text{ }\text{M}^{-1}\text{cm}^{-1}$ each) |
| `tyrosine_count` | `int` | Count of Tyr (Y) residues ($1,490\text{ }\text{M}^{-1}\text{cm}^{-1}$ each) |
| `cystine_pairs` | `int` | Count of disulfide bonded cystine pairs ($125\text{ }\text{M}^{-1}\text{cm}^{-1}$ each) |

---

### 21. `StandardCurveResult` & `ProteinYieldResult`
Returned by `fit_standard_curve` and `StandardCurveResult.predict()`.

#### `StandardCurveResult` Fields:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `assay_type` | `str` | Assay name (`BCA`, `Bradford`, `Lowry`) |
| `slope` | `float` | Linear regression slope ($m$) |
| `intercept` | `float` | Linear regression y-intercept ($b$) |
| `r_squared` | `float` | Coefficient of determination ($R^2$) |
| `formula_str` | `str` | Formatted equation string (e.g., `'y = 0.00115x + 0.0450'`) |

**Ergonomic Property Aliases (`StandardCurveResult`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `r2` | `float` | `self.r_squared` | Coefficient of determination $R^2$ |
| `m` | `float` | `self.slope` | Regression slope ($m$) |
| `b` | `float` | `self.intercept` | Regression y-intercept ($b$) |

#### `ProteinYieldResult` Fields & Aliases:
Returned by `StandardCurveResult.predict(absorbance)`:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sample_name` | `str` | Sample identifier |
| `concentration_mg_ml` | `float` | Predicted protein concentration in mg/mL |
| `concentration_ug_ml` | `float` | Predicted protein concentration in $\mu\text{g/mL}$ |
| `molarity_um` | `float` | Calculated molarity in $\mu\text{M}$ (if MW provided) |
| `volume_ml` | `float` | Total sample volume in mL |
| `total_yield_mg` | `float` | Total yield in milligrams |
| `total_yield_ug` | `float` | Total yield in micrograms |
| `total_yield_ng` | `float` | Total yield in nanograms |
| `molecular_weight` | `Optional[float]` | Protein molecular weight in Da |

**Ergonomic Property Aliases (`ProteinYieldResult`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `conc_mg_ml` | `float` | `self.concentration_mg_ml` | Concentration in mg/mL |
| `conc_ug_ml` | `float` | `self.concentration_ug_ml` | Concentration in $\mu\text{g/mL}$ |
| `mw` | `Optional[float]` | `self.molecular_weight` | Molecular weight in Da |
| `yield_mg` | `float` | `self.total_yield_mg` | Total protein yield in mg |
| `yield_ug` | `float` | `self.total_yield_ug` | Total protein yield in $\mu\text{g}$ |
| `yield_ng` | `float` | `self.total_yield_ng` | Total protein yield in ng |

---

### 22. `BufferRecipeResult`
Returned by `calculate_buffer_recipe` and `create_custom_buffer`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `buffer_id` | `str` | Catalog or custom identifier |
| `name` | `str` | Full descriptive buffer name |
| `target_volume_ml` | `float` | Scaled preparation volume in mL |
| `components` | `List[BufferComponent]`| Detailed chemical formulation components |
| `ph_specification` | `str` | Target pH specification at stated temperature |
| `preparation_steps` | `List[str]` | Sequential preparation and dissolution steps |
| `storage_conditions` | `str` | Recommended temperature and shelf-life |
| `safety_notes` | `Optional[str]` | Hazardous handling precautions |

---

### 23. `NTPNeutralizationResult`
Returned by `calculate_ntp_ph_adjustment`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `initial_volume_ml` | `float` | Starting NTP stock volume in mL |
| `initial_conc_mm` | `float` | Starting concentration in mM |
| `target_volume_ml` | `float` | Target diluted volume in mL |
| `target_conc_mm` | `float` | Target working concentration in mM |
| `target_ph` | `float` | Target neutralized pH |
| `ntp_species` | `str` | Identity of nucleotide species or mix |
| `starting_form` | `str` | Starting chemical form (`disodium_salt`, `free_acid`) |
| `total_ntp_mmol` | `float` | Total NTP substance in millimoles |
| `naoh_equivalents` | `float` | Hydroxide equivalents required per mole NTP |
| `naoh_mmol` | `float` | Total $\text{NaOH}$ base substance in millimoles |
| `naoh_volume_ul` | `Dict[str, float]`| Required volumes for standard $\text{NaOH}$ stocks (5M, 10M, 1M) |
| `water_volume_ml` | `float` | Approximate volume of diluent water to add |
| `warnings` | `List[str]` | Exothermic and local over-titration warnings |
| `logic_checks` | `List[str]` | Verification tests confirming mass balance |
| `preparation_steps` | `List[str]` | Step-by-step titration and mixing instructions |

---

### 24. `PrecipitationProtocol`
Returned by `calculate_precipitation`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sample_volume_ul` | `float` | Starting aqueous sample volume in $\mu\text{L}$ |
| `nucleic_acid_type` | `str` | Nucleic acid class (`DNA` or `RNA`) |
| `alcohol_type` | `str` | Alcohol used (`Ethanol` or `Isopropanol`) |
| `salt_type` | `str` | Neutralizing salt used (e.g., `Sodium Acetate 3M pH 5.2`) |
| `salt_volume_ul` | `float` | Volume of salt stock to add |
| `alcohol_volume_ul` | `float` | Volume of 100% cold alcohol to add |
| `carrier_added` | `str` | Co-precipitant added (`Glycogen`, `tRNA`, or `None`) |
| `carrier_volume_ul` | `float` | Volume of carrier stock to add |
| `incubation_temp` | `str` | Incubation temperature and duration |
| `centrifugation_speed` | `str` | Centrifugation g-force (e.g., `'≥ 16,000 x g'`) |
| `centrifugation_time_min` | `int` | Centrifugation duration in minutes |
| `wash_volume_70pct_ethanol_ul`| `float` | Volume of 70% cold ethanol wash to add |
| `drying_instructions` | `str` | Pellet drying guidance to avoid over-drying |
| `resuspension_guidelines` | `str` | Recommended resuspension buffers |
| `reagent_summary` | `Dict[str, float]`| Volume summary of all added components |
| `vessel_warning` | `Optional[str]` | Warning if total volume exceeds standard $1.5\text{ mL}$ microtube |

---

### 25. `PhenolChloroformProtocol`
Returned by `calculate_phenol_chloroform_extraction`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `sample_volume_ul` | `float` | Starting aqueous sample volume in $\mu\text{L}$ |
| `phenol_type` | `str` | Phenol specification (Acid pH 4.5 for RNA; Buffered pH 8.0 for DNA) |
| `target_nucleic_acid` | `str` | Target molecule to recover |
| `pci_volume_ul` | `float` | Volume of Phenol:Chloroform:Isoamyl alcohol to add |
| `chloroform_volume_ul` | `float` | Volume of Chloroform:Isoamyl alcohol for back-extraction |
| `aqueous_phase_layer` | `str` | Spatial position of target aqueous phase (upper vs. lower) |
| `protocol_steps` | `List[str]` | Step-by-step extraction procedure |
| `safety_notes` | `List[str]` | Fume hood, glove, and chemical burn hazard instructions |
| `reagent_volumes` | `Dict[str, float]`| Recipe component volume summary |

---

### 26. `NanoDropPurityResult`
Returned by `assess_nanodrop_purity`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `a260` | `float` | Raw absorbance reading at 260 nm |
| `a280` | `float` | Raw absorbance reading at 280 nm |
| `a230` | `float` | Raw absorbance reading at 230 nm |
| `sample_type` | `str` | Sample class (`RNA` or `DNA`) |
| `a260_a280_ratio` | `float` | Ratio of absorbance at 260 nm to 280 nm |
| `a260_a230_ratio` | `float` | Ratio of absorbance at 260 nm to 230 nm |
| `purity_status` | `str` | Overall assessment (`PURE`, `SUSPECT`, `CONTAMINATED`) |
| `protein_contamination` | `bool` | True if low $A_{260}/A_{280}$ indicates protein/phenol presence |
| `salt_or_solvent_contamination`| `bool` | True if low $A_{260}/A_{230}$ indicates guanidine/EDTA/solvent |
| `phenol_contamination_risk` | `bool` | True if $A_{230}$ and $A_{270}$ shifts indicate residual phenol |
| `corrected_a260` | `float` | Absorbance at 260 nm after subtracting baseline background |
| `corrected_concentration_ng_ul`| `float` | Adjusted concentration in $\text{ng/}\mu\text{L}$ |
| `diagnostic_feedback` | `List[str]` | Prioritized diagnostic notes and clean-up recommendations |

---

### 27. `CloningWorkflowResult`
Returned by `cloning_workflow` and `easy.cloning_workflow`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `primer_analysis` | `Optional[Dict[str, Any]]` | Thermodynamic parameters for forward and reverse primers ($T_m$, GC%, hairpin/dimer risks) |
| `pcr_protocol` | `Optional[PCROptimizationResult]` | Optimal cycling protocol including recommended annealing temperature and extension time |
| `pcr_kinetics` | `PCRResult` | Amplification kinetics, amplicon yield in $\text{ng}$/$\text{pmol}$, and dNTP consumption |
| `gel_simulation` | `GelLaneSimulation` | Simulated migration bands against molecular weight ladder |
| `digest_plan` | `DigestSetupResult` | Restriction enzyme digestion formulation and buffer compatibility |
| `assembly_plan` | `Union[LigationSetupResult, GibsonAssemblyResult, GoldenGateResult]` | Stoichiometric reaction setup for ligation, Gibson, or Golden Gate assembly |
| `inoculation_plan` | `EcoliGrowthResult` | Post-transformation *E. coli* growth kinetics and time to target $OD_{600}$ |
| `report` | `LabReport` | Complete audit report session containing all logged QC measurements |

- **`summary()`**: Returns a formatted multi-line summary string summarizing amplicon yield, simulated bands, digest setup, assembly type, growth time, and total logged records.

---

### 28. `IVTWorkflowResult`
Returned by `ivt_workflow` and `easy.ivt_workflow`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `template_analysis` | `MolecularWeightResult` | Biophysical characterization of the transcript (molecular weight, length, GC content) |
| `ivt_yield` | `IVTResult` | Quantitative transcription yield, transcript turnover ratio, and $\text{PPi}$ release |
| `incubation_time` | `Any` | Optimal reaction incubation duration based on transcript length and kinetics |
| `precipitation_recipe` | `PrecipitationProtocol` | Alcohol and salt volumes for transcript recovery and resuspension instructions |
| `hepes_buffer` | `HepesIVTBufferResult` | 10X/5X HEPES-KOH reaction buffer formulation with temperature compensation |
| `report` | `LabReport` | Complete audit report session containing all logged QC measurements |

- **`summary()`**: Returns a formatted multi-line summary string summarizing transcript length, predicted yield, turnover, optimal incubation hours, precipitation volume, buffer recipe, and logged records.

---

### 29. `SequenceRecord` & `SequenceAnnotation`
Returned by `biolabcalc.sequence_store.get_sequence` and `save_sequence`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `id` | `str` | Unique record identifier (e.g. `'EGFP_CDS'`) |
| `name` | `str` | Display name of the sequence |
| `sequence` | `str` | Cleaned nucleotide or amino acid sequence string |
| `seq_type` | `str` | Sequence type (`dna`, `rna`, `protein`) |
| `topology` | `str` | Molecule topology (`linear`, `circular`, `dsdna`) |
| `sha256_checksum` | `str` | First 16 hexadecimal characters of SHA-256 sequence hash |
| `length` | `int` | Sequence length in bases or amino acids |
| `gc_percent` | `float` | Guanine-cytosine content percentage |
| `molecular_weight_da`| `float` | Exact biophysical molecular weight in Daltons |
| `annotations` | `Tuple[SequenceAnnotation, ...]` | Immutable feature annotations with 1-based coordinates |

---

### 30. `PlasmidRecord` & `PlasmidFeature`
Returned by `biolabcalc.plasmid.get_plasmid`, `parse_genbank`, and `auto_annotate_plasmid`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `id` | `str` | Plasmid identifier (e.g. `'pUC19'`, `'pET-28a(+)'`) |
| `name` | `str` | Plasmid title |
| `sequence` | `str` | Complete circular double-stranded DNA sequence |
| `topology` | `str` | Circular or linear plasmid topology |
| `length` | `int` | Vector length in base pairs |
| `features` | `Tuple[PlasmidFeature, ...]` | Origin-spanning and linear features with 1-based coordinates |
| `molecular_weight_da`| `float` | Double-stranded molecular weight (650 Da/bp standard) |

---

### 31. `RestrictionDigestPrediction`, `DigestedFragment`, & `RestrictionCutSite`
Returned by `biolabcalc.restriction_engine.predict_restriction_digest` and `biolabcalc.easy.digest_map`. Also accessible via class aliases `DigestionPrediction = RestrictionDigestPrediction`, `RestrictionDigestResult = RestrictionDigestPrediction`, and `RestrictionFragment = DigestedFragment`.

#### `RestrictionDigestPrediction` Fields:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `plasmid_name` | `str` | Target plasmid or DNA substrate name |
| `total_length_bp` | `int` | Total construct length in base pairs |
| `topology` | `str` | Construct topology (`'circular'` or `'linear'`) |
| `enzymes` | `Tuple[str, ...]` | Restriction enzymes utilized in digestion |
| `cut_sites` | `Tuple[RestrictionCutSite, ...]`| Cleavage coordinates, top/bottom offsets, and overhangs |
| `fragments` | `Tuple[DigestedFragment, ...]`| Cleaved DNA fragments with lengths and terminal ends |
| `fragment_count` | `int` | Total number of fragments produced |
| `uncut_conformations` | `Dict[str, int]` | Uncut plasmid topological migration sizes (supercoiled, nicked, concatemers) |
| `gel_bands` | `Tuple[Dict[str, Any], ...]` | Virtual gel migration bands |
| `pipetting_plan` | `Optional[Any]` | Pipetting recipe for reaction |

**Ergonomic Property Aliases (`RestrictionDigestPrediction`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `count` | `int` | `self.fragment_count` | Total number of fragments |
| `num_fragments` | `int` | `self.fragment_count` | Total number of fragments |
| `length_bp` | `int` | `self.total_length_bp` | Total construct length in base pairs |
| `size_bp` | `int` | `self.total_length_bp` | Total construct length in base pairs |
| `length` | `int` | `self.total_length_bp` | Total construct length in base pairs |
| `size` | `int` | `self.total_length_bp` | Total construct length in base pairs |
| `is_linearized` | `bool` | computed | True if circular vector cleaved exactly once |
| `is_uncut` | `bool` | computed | True if construct has zero recognition cut sites |

#### `DigestedFragment` Fields & Aliases:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `fragment_id` | `int` | Sequential 1-based fragment index |
| `start_1based` | `int` | 1-based start nucleotide position on template |
| `end_1based` | `int` | 1-based end nucleotide position on template |
| `length_bp` | `int` | Fragment length in base pairs |
| `molecular_weight_da`| `float` | Double-stranded molecular weight in Daltons |
| `mass_ng` | `float` | Mass of this fragment in nanograms |
| `relative_intensity` | `float` | Theoretical relative band intensity on gel ($0.0\text{--}1.0$) |
| `left_enzyme` | `str` | Restriction enzyme generating the 5' cleavage |
| `right_enzyme` | `str` | Restriction enzyme generating the 3' cleavage |
| `left_overhang_type` | `str` | Terminal geometry (`"5' overhang"`, `"3' overhang"`, `"blunt"`) |
| `right_overhang_type`| `str` | Terminal geometry (`"5' overhang"`, `"3' overhang"`, `"blunt"`) |
| `left_overhang_seq` | `str` | Protruding single-stranded sequence on 5' side |
| `right_overhang_seq`| `str` | Protruding single-stranded sequence on 3' side |
| `wraps_origin` | `bool` | True if fragment spans across origin ($L \to 1$) |
| `contained_features`| `Tuple[str, ...]` | List of annotated plasmid features carried by this fragment |

**Ergonomic Property Aliases (`DigestedFragment`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `start_pos` | `int` | `self.start_1based` | 1-based start coordinate |
| `end_pos` | `int` | `self.end_1based` | 1-based end coordinate |
| `start` | `int` | `self.start_1based` | 1-based start coordinate |
| `end` | `int` | `self.end_1based` | 1-based end coordinate |
| `length` | `int` | `self.length_bp` | Fragment size in base pairs |
| `size_bp` | `int` | `self.length_bp` | Fragment size in base pairs |
| `size` | `int` | `self.length_bp` | Fragment size in base pairs |
| `mw_da` | `float` | `self.molecular_weight_da` | Molecular weight in Daltons |
| `mw` | `float` | `self.molecular_weight_da` | Molecular weight in Daltons |
| `molecular_weight` | `float` | `self.molecular_weight_da` | Molecular weight in Daltons |

#### `RestrictionCutSite` Fields & Aliases:
| Field Name | Type | Description |
| :--- | :--- | :--- |
| `enzyme` | `str` | Restriction endonuclease name |
| `cut_pos_top` | `int` | 1-based coordinate of cleavage on top strand |
| `cut_pos_bottom` | `int` | 1-based coordinate of cleavage on bottom strand |
| `recognition_start` | `int` | 1-based start coordinate of recognition sequence |
| `recognition_end` | `int` | 1-based end coordinate of recognition sequence |
| `strand` | `int` | 1 for forward strand, -1 for reverse strand |
| `overhang_type` | `str` | Overhang geometry (`"5' overhang"`, `"3' overhang"`, `"blunt"`) |
| `overhang_seq` | `str` | Protruding overhang nucleotide sequence |

**Ergonomic Property Aliases (`RestrictionCutSite`):**
| Property Alias | Returns | Maps To | Description |
| :--- | :--- | :--- | :--- |
| `start` | `int` | `self.recognition_start` | 1-based start coordinate of recognition motif |
| `end` | `int` | `self.recognition_end` | 1-based end coordinate of recognition motif |
| `pos` | `int` | `self.cut_pos_top` | 1-based cut position on top strand |
| `position` | `int` | `self.cut_pos_top` | 1-based cut position on top strand |

---

### 32. `EngineeredPlasmidResult`
Returned by `biolabcalc.plasmid_engineering.engineer_plasmid`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `plasmid` | `PlasmidRecord` | Complete engineered plasmid record with inserted CDS and tags |
| `target_gene_name` | `str` | Name of cloned gene |
| `mode` | `str` | Assembly mode (`restriction_ligation`, `gibson`, `golden_gate`) |
| `in_frame` | `bool` | True if target CDS is in continuous reading frame with tags |
| `has_start_codon` | `bool` | True if canonical initiator ATG is present |
| `has_stop_codon` | `bool` | True if translation stop codon terminates cassette |
| `premature_stops` | `int` | Count of premature termination codons (must be 0) |
| `forward_primer_full_seq`| `str` | Complete forward amplification primer with cloning overhang |
| `reverse_primer_full_seq`| `str` | Complete reverse amplification primer with cloning overhang |
| `predicted_expression_yield_mg_l`| `float` | Expected recombinant protein yield in mg/L culture |

---

### 33. `BioLabModel` (Elm Architecture)
State container in `biolabcalc.tea_runtime`.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `loaded_plasmid` | `Optional[PlasmidRecord]` | Currently loaded circular plasmid construct |
| `selected_enzymes`| `Tuple[str, ...]` | Active restriction enzymes selected in workbench |
| `digestion_prediction`| `Optional[DigestionPrediction]`| In-silico digestion prediction result |
| `engineered_result`| `Optional[EngineeredPlasmidResult]`| Active cloned vector result |
| `history` | `Tuple[Any, ...]` | Time-travel state history stack for undo operations |
| `future` | `Tuple[Any, ...]` | Time-travel state future stack for redo operations |

---

## 34. Quantitative Assays, Multi-Omics & Biophysics (v1.6.0)

All 11 quantitative assay, multi-omics, and biophysics modules operate purely on the Python 3.8–3.15 standard library (`dependencies = []`) and return immutable `@dataclass(frozen=True)` result objects with Jupyter `_repr_html_()` cards:

| Module | Key Entry Points | Core Capability |
| :--- | :--- | :--- |
| `biolabcalc.dose_response` | `fit_4pl`, `fit_5pl`, `interpolate_elisa`, `analyze_viability_curve` | Levenberg-Marquardt & Nelder-Mead 4PL/5PL regression, ELISA LLOQ/ULOQ flags, MTT/CCK-8 viability |
| `biolabcalc.stats_qc` | `welch_t_test`, `mann_whitney_u`, `one_way_anova`, `benjamini_hochberg`, `grubbs_outlier_test`, `calculate_assay_qc` | Parametric & non-parametric hypothesis tests, FDR correction, Grubbs outliers, $Z'$-factor & SSMD |
| `biolabcalc.enzyme_kinetics` | `fit_michaelis_menten`, `fit_substrate_inhibition`, `fit_enzyme_inhibition`, `cheng_prusoff_ki` | MM & Haldane kinetics, 4-mechanism AICc inhibition ranking, Cheng-Prusoff $K_i$ with tight-binding audit |
| `biolabcalc.qpcr` | `analyze_ddct`, `analyze_pfaffl`, `analyze_melt_curve`, `evaluate_miqe_qc` | Livak $\Delta\Delta C_t$, Pfaffl ratios, $-dF/dT$ melt-curve $T_m$, and MIQE QC checks |
| `biolabcalc.densitometry` | `quantify_lane_bands`, `normalize_western_blot`, `quantify_biorad_image_lanes` | Rolling-min/linear baseline subtraction, IOD, housekeeping normalization, Bio-Rad lane integration |
| `biolabcalc.ngs_prep` | `calculate_library_molarity`, `plan_adapter_ligation`, `plan_spri_cleanup`, `plan_multiplex_pool` | Library nM, Y-adapter stoichiometry, single/double SPRI sizing, Hamming & Illumina 2-channel QC |
| `biolabcalc.cell_culture` | `calculate_hemocytometer_count`, `plan_cell_seeding`, `project_cell_confluency`, `plan_transfection`, `plan_crispr_rnp` | Viability counting, 8+ vessel seeding formats, confluency projection, PEI/Lipofectamine, Cas9 RNP |
| `biolabcalc.isothermal` | `plan_lamp_reaction`, `plan_rca_reaction`, `validate_rpa_primers` | 10X LAMP primer mixes with phenol-red Tris check, Phi29 RCA, RPA primer validation |
| `biolabcalc.proteomics` | `digest_protein_sequence`, `plan_in_solution_digest` | 7 proteases, proline block, 0–3 missed cleavages, PTM shifts, $m/z$ ($z=+1..+4$), GRAVY, C18 StageTip |
| `biolabcalc.binding_kinetics` | `fit_one_site_binding`, `fit_morrison_tight_binding`, `fit_spr_langmuir`, `calculate_binding_thermodynamics` | Saturation + NS binding, Morrison (1969) tight-binding solver, 1:1 Langmuir SPR, $\Delta G^\circ$ |
| `biolabcalc.thermal_shift` | `savitzky_golay_smooth_and_derivative`, `analyze_thermal_shift`, `compare_thermal_shifts` | Savitzky-Golay derivative $T_m$, Boltzmann two-state DSF fit, $\Delta T_m$ Welch significance |
