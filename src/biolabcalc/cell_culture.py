"""Mammalian and yeast cell culture: hemocytometer, seeding, confluency, transfection, CRISPR RNP."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Dict, List, Optional, Sequence, Tuple

from .dose_response import _validate_finite_sequence, _validate_positive_scalar


@dataclass(frozen=True)
class VesselFormatSpec:
    """Immutable culture vessel surface area and working media volume specification."""

    name: str
    growth_area_cm2: float
    working_volume_ml: float
    seeding_density_per_cm2: float


@dataclass(frozen=True)
class CellLineSpec:
    """Immutable canonical cell-line doubling time and saturation growth properties."""

    name: str
    species: str
    doubling_time_hr: float
    confluent_density_per_cm2: float


VESSEL_FORMATS: Dict[str, VesselFormatSpec] = {
    "96-well": VesselFormatSpec("96-well", 0.32, 0.1, 30000.0),
    "48-well": VesselFormatSpec("48-well", 1.1, 0.3, 30000.0),
    "24-well": VesselFormatSpec("24-well", 1.9, 0.5, 30000.0),
    "12-well": VesselFormatSpec("12-well", 3.5, 1.0, 30000.0),
    "6-well": VesselFormatSpec("6-well", 9.6, 2.0, 30000.0),
    "T-25": VesselFormatSpec("T-25", 25.0, 5.0, 20000.0),
    "T-75": VesselFormatSpec("T-75", 75.0, 12.0, 20000.0),
    "T-175": VesselFormatSpec("T-175", 175.0, 25.0, 20000.0),
    "10cm-dish": VesselFormatSpec("10cm-dish", 55.0, 10.0, 25000.0),
}

CELL_LINE_CATALOG: Dict[str, CellLineSpec] = {
    "HEK293T": CellLineSpec("HEK293T", "Homo sapiens", 20.0, 2.0e5),
    "HeLa": CellLineSpec("HeLa", "Homo sapiens", 24.0, 1.5e5),
    "CHO-K1": CellLineSpec("CHO-K1", "Cricetulus griseus", 16.0, 2.2e5),
    "U2OS": CellLineSpec("U2OS", "Homo sapiens", 28.0, 1.2e5),
    "K562": CellLineSpec("K562", "Homo sapiens (suspension)", 26.0, 1.5e6),
    "S. cerevisiae": CellLineSpec("S. cerevisiae", "Saccharomyces cerevisiae", 1.5, 1.0e8),
}


@dataclass(frozen=True)
class HemocytometerResult:
    """Immutable Neubauer hemocytometer count, concentration, and viability summary."""

    square_counts: Tuple[float, ...]
    mean_per_square: float
    dilution_factor: float
    cells_per_ml: float
    total_volume_ml: float
    total_cells: float
    viability_pct: Optional[float]
    viable_cells_per_ml: Optional[float]
    cv_pct: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "square_counts", tuple(float(v) for v in self.square_counts))

    def _repr_html_(self) -> str:
        viab_txt = "N/A" if self.viability_pct is None else f"{self.viability_pct:.1f}%"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Hemocytometer Cell Count</h4>"
            f"<p><strong>Concentration:</strong> {html.escape(f'{self.cells_per_ml:.3e}')} cells/mL | "
            f"<strong>Total Cells:</strong> {html.escape(f'{self.total_cells:.3e}')} | "
            f"<strong>Viability:</strong> {html.escape(viab_txt)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class CellSeedingResult:
    """Immutable vessel cell-seeding master mix dilution plan."""

    vessel_format: str
    n_wells: int
    cells_per_well: float
    total_cells_required: float
    cell_stock_volume_ml: float
    media_volume_ml: float
    total_master_mix_ml: float
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Cell Seeding Plan ({html.escape(self.vessel_format)} &times; {self.n_wells})</h4>"
            f"<p><strong>Cell Stock:</strong> {html.escape(f'{self.cell_stock_volume_ml:.3f}')} mL + "
            f"<strong>Media:</strong> {html.escape(f'{self.media_volume_ml:.3f}')} mL</p>"
            "</div>"
        )


@dataclass(frozen=True)
class CellConfluencyResult:
    """Immutable cell-line confluency doubling-time growth projection."""

    cell_line: str
    doubling_time_hr: float
    initial_confluency_pct: float
    elapsed_hours: Optional[float]
    projected_confluency_pct: Optional[float]
    target_confluency_pct: Optional[float]
    hours_to_target: Optional[float]

    def _repr_html_(self) -> str:
        proj_txt = "N/A" if self.projected_confluency_pct is None else f"{self.projected_confluency_pct:.1f}%"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Cell Confluency Projection ({html.escape(self.cell_line)})</h4>"
            f"<p><strong>Doubling Time:</strong> {html.escape(f'{self.doubling_time_hr:.1f}')} h | "
            f"<strong>Projected Confluency:</strong> {html.escape(proj_txt)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class TransfectionPlanResult:
    """Immutable PEI or Lipofectamine transient transfection formulation."""

    vessel_format: str
    reagent: str
    n_wells: int
    total_dna_ug: float
    reagent_volume_ul: float
    p3000_volume_ul: float
    opti_mem_volume_ul: float

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Transfection ({html.escape(self.reagent)} / {html.escape(self.vessel_format)})</h4>"
            f"<p><strong>DNA:</strong> {html.escape(f'{self.total_dna_ug:.2f}')} &mu;g | "
            f"<strong>Reagent:</strong> {html.escape(f'{self.reagent_volume_ul:.2f}')} &mu;L | "
            f"<strong>Opti-MEM:</strong> {html.escape(f'{self.opti_mem_volume_ul:.1f}')} &mu;L</p>"
            "</div>"
        )


@dataclass(frozen=True)
class CRISPRRNPResult:
    """Immutable SpCas9 RNP complex assembly formulation."""

    reactions: int
    cas9_pmol_total: float
    sgrna_pmol_total: float
    cas9_volume_ul: float
    sgrna_volume_ul: float
    buffer_volume_ul: float
    total_volume_ul: float
    incubation_minutes: int

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>CRISPR RNP Assembly (&times;{self.reactions})</h4>"
            f"<p><strong>Cas9:</strong> {html.escape(f'{self.cas9_volume_ul:.2f}')} &mu;L | "
            f"<strong>sgRNA:</strong> {html.escape(f'{self.sgrna_volume_ul:.2f}')} &mu;L | "
            f"<strong>Buffer:</strong> {html.escape(f'{self.buffer_volume_ul:.2f}')} &mu;L</p>"
            "</div>"
        )


def _lookup_vessel(vessel_format: str) -> VesselFormatSpec:
    key = str(vessel_format).strip()
    if key in VESSEL_FORMATS:
        return VESSEL_FORMATS[key]
    for k, spec in VESSEL_FORMATS.items():
        if k.lower() == key.lower():
            return spec
    raise ValueError(f"Unknown vessel_format {vessel_format!r}. Supported: {sorted(VESSEL_FORMATS.keys())}")


def _lookup_cell_line(cell_line: str) -> CellLineSpec:
    key = str(cell_line).strip()
    if key in CELL_LINE_CATALOG:
        return CELL_LINE_CATALOG[key]
    for k, spec in CELL_LINE_CATALOG.items():
        if k.lower() == key.lower():
            return spec
    raise ValueError(f"Unknown cell_line {cell_line!r}. Supported: {sorted(CELL_LINE_CATALOG.keys())}")


def calculate_hemocytometer_count(
    square_counts: Sequence[float],
    dilution_factor: float = 2.0,
    total_volume_ml: float = 1.0,
    viable_counts: Optional[Sequence[float]] = None,
) -> HemocytometerResult:
    """Calculate cell density (cells/mL) and trypan-blue viability from hemocytometer squares."""
    counts = _validate_finite_sequence("square_counts", square_counts, min_len=1)
    for i, c in enumerate(counts):
        if c < 0.0:
            raise ValueError(f"square_counts[{i}] must be >= 0 (got {c}).")
    dil = _validate_positive_scalar("dilution_factor", dilution_factor, allow_zero=False)
    vol = _validate_positive_scalar("total_volume_ml", total_volume_ml, allow_zero=False)

    mean_sq = sum(counts) / len(counts)
    cells_per_ml = mean_sq * 10000.0 * dil
    total_cells = cells_per_ml * vol

    if len(counts) >= 2 and mean_sq > 1e-12:
        sd = math.sqrt(sum((x - mean_sq) ** 2 for x in counts) / (len(counts) - 1))
        cv_pct = (sd / mean_sq) * 100.0
    else:
        cv_pct = 0.0

    viab_pct: Optional[float] = None
    viab_conc: Optional[float] = None
    if viable_counts is not None:
        v_counts = _validate_finite_sequence("viable_counts", viable_counts, min_len=1)
        if len(v_counts) != len(counts):
            raise ValueError("viable_counts must match square_counts length.")
        for i, (vc, tc) in enumerate(zip(v_counts, counts)):
            if vc < 0.0 or vc > tc:
                raise ValueError(f"viable_counts[{i}]={vc} must lie in [0, {tc}].")
        tot_sum = sum(counts)
        if tot_sum <= 0.0:
            raise ValueError("Total cell count sum is zero; cannot compute viability %.")
        viab_pct = (sum(v_counts) / tot_sum) * 100.0
        viab_conc = cells_per_ml * (viab_pct / 100.0)

    return HemocytometerResult(
        square_counts=counts,
        mean_per_square=mean_sq,
        dilution_factor=dil,
        cells_per_ml=cells_per_ml,
        total_volume_ml=vol,
        total_cells=total_cells,
        viability_pct=viab_pct,
        viable_cells_per_ml=viab_conc,
        cv_pct=cv_pct,
    )


def plan_cell_seeding(
    stock_cells_per_ml: float,
    vessel_format: str,
    n_wells: int = 1,
    target_cells_per_well: Optional[float] = None,
    target_density_per_cm2: Optional[float] = None,
    extra_fraction: float = 0.10,
) -> CellSeedingResult:
    """Compute master-mix volumes of cell suspension and growth media for vessel seeding."""
    stock = _validate_positive_scalar("stock_cells_per_ml", stock_cells_per_ml, allow_zero=False)
    spec = _lookup_vessel(vessel_format)
    if isinstance(n_wells, bool) or int(n_wells) < 1:
        raise ValueError("n_wells must be an integer >= 1.")
    wells = int(n_wells)
    extra = _validate_positive_scalar("extra_fraction", extra_fraction, allow_zero=True)

    if target_cells_per_well is not None:
        cpw = _validate_positive_scalar("target_cells_per_well", target_cells_per_well, allow_zero=False)
    elif target_density_per_cm2 is not None:
        dens = _validate_positive_scalar("target_density_per_cm2", target_density_per_cm2, allow_zero=False)
        cpw = dens * spec.growth_area_cm2
    else:
        cpw = spec.seeding_density_per_cm2 * spec.growth_area_cm2

    factor = wells * (1.0 + extra)
    total_cells = cpw * factor
    total_vol_ml = spec.working_volume_ml * factor
    stock_vol_ml = total_cells / stock
    warns: List[str] = []
    if stock_vol_ml > total_vol_ml:
        warns.append(
            f"Stock volume required ({stock_vol_ml:.3f} mL) exceeds working volume ({total_vol_ml:.3f} mL); spin and concentrate cells."
        )
        media_vol_ml = 0.0
    else:
        media_vol_ml = total_vol_ml - stock_vol_ml

    return CellSeedingResult(
        vessel_format=spec.name,
        n_wells=wells,
        cells_per_well=cpw,
        total_cells_required=total_cells,
        cell_stock_volume_ml=stock_vol_ml,
        media_volume_ml=media_vol_ml,
        total_master_mix_ml=max(total_vol_ml, stock_vol_ml),
        warnings=tuple(warns),
    )


def project_cell_confluency(
    cell_line: str,
    initial_confluency_pct: float,
    elapsed_hours: Optional[float] = None,
    target_confluency_pct: Optional[float] = None,
) -> CellConfluencyResult:
    """Project confluency over time or solve hours-to-target using logistic-capped doubling kinetics."""
    spec = _lookup_cell_line(cell_line)
    c0 = _validate_positive_scalar("initial_confluency_pct", initial_confluency_pct, allow_zero=False)
    if c0 >= 100.0:
        raise ValueError("initial_confluency_pct must be strictly < 100.0.")

    td = spec.doubling_time_hr
    k = math.log(2.0) / td
    proj_pct: Optional[float] = None
    if elapsed_hours is not None:
        t = _validate_positive_scalar("elapsed_hours", elapsed_hours, allow_zero=True)
        # Logistic saturation at 100% confluency: C(t) = 100 / (1 + ((100 - C0)/C0) * exp(-k*t))
        odds0 = (100.0 - c0) / c0
        proj_pct = 100.0 / (1.0 + odds0 * math.exp(-k * t))

    t_target: Optional[float] = None
    tgt_pct: Optional[float] = None
    if target_confluency_pct is not None:
        tgt_pct = _validate_positive_scalar("target_confluency_pct", target_confluency_pct, allow_zero=False)
        if tgt_pct <= c0 or tgt_pct >= 100.0:
            raise ValueError("target_confluency_pct must satisfy initial_confluency_pct < target < 100.")
        odds0 = (100.0 - c0) / c0
        odds_t = (100.0 - tgt_pct) / tgt_pct
        t_target = math.log(odds0 / odds_t) / k

    return CellConfluencyResult(
        cell_line=spec.name,
        doubling_time_hr=td,
        initial_confluency_pct=c0,
        elapsed_hours=elapsed_hours,
        projected_confluency_pct=proj_pct,
        target_confluency_pct=tgt_pct,
        hours_to_target=t_target,
    )


def plan_transfection(
    vessel_format: str,
    reagent: str = "PEI",
    n_wells: int = 1,
    dna_ug_per_well: Optional[float] = None,
    extra_fraction: float = 0.10,
) -> TransfectionPlanResult:
    """Formulate PEI (3:1, 1 mg/mL) or Lipofectamine 3000 transfection mixes scaled to vessel area."""
    spec = _lookup_vessel(vessel_format)
    if isinstance(n_wells, bool) or int(n_wells) < 1:
        raise ValueError("n_wells must be >= 1.")
    wells = int(n_wells)
    extra = _validate_positive_scalar("extra_fraction", extra_fraction, allow_zero=True)
    reg_norm = str(reagent).strip().lower()
    if reg_norm not in ("pei", "lipofectamine", "lipofectamine_3000"):
        raise ValueError(f"Unsupported reagent {reagent!r}; expected 'PEI' or 'Lipofectamine'.")

    area_scale = spec.growth_area_cm2 / 9.6  # Normalized to 6-well (~2.5 ug DNA/well)
    base_dna = _validate_positive_scalar("dna_ug_per_well", dna_ug_per_well) if dna_ug_per_well is not None else (2.5 * area_scale)
    factor = wells * (1.0 + extra)
    total_dna = base_dna * factor
    opti_mem = 125.0 * area_scale * factor * 2.0  # DNA tube + reagent tube

    if reg_norm == "pei":
        reagent_ul = total_dna * 3.0  # 3 ug PEI per 1 ug DNA at 1 ug/uL
        p3000_ul = 0.0
    else:
        reagent_ul = total_dna * 1.5
        p3000_ul = total_dna * 2.0

    return TransfectionPlanResult(
        vessel_format=spec.name,
        reagent="PEI" if reg_norm == "pei" else "Lipofectamine 3000",
        n_wells=wells,
        total_dna_ug=total_dna,
        reagent_volume_ul=reagent_ul,
        p3000_volume_ul=p3000_ul,
        opti_mem_volume_ul=opti_mem,
    )


def plan_crispr_rnp(
    cas9_stock_um: float = 62.0,
    sgrna_stock_um: float = 100.0,
    reactions: int = 1,
    cas9_pmol_per_rxn: float = 20.0,
    sgrna_to_cas9_ratio: float = 1.2,
    reaction_volume_ul: float = 10.0,
) -> CRISPRRNPResult:
    """Compute Cas9/sgRNA Ribonucleoprotein complex stoichiometry for cell delivery."""
    cas9_um = _validate_positive_scalar("cas9_stock_um", cas9_stock_um, allow_zero=False)
    sgrna_um = _validate_positive_scalar("sgrna_stock_um", sgrna_stock_um, allow_zero=False)
    if isinstance(reactions, bool) or int(reactions) < 1:
        raise ValueError("reactions must be >= 1.")
    rxns = int(reactions)
    cas9_pmol = _validate_positive_scalar("cas9_pmol_per_rxn", cas9_pmol_per_rxn, allow_zero=False)
    ratio = _validate_positive_scalar("sgrna_to_cas9_ratio", sgrna_to_cas9_ratio, allow_zero=False)
    rxn_vol = _validate_positive_scalar("reaction_volume_ul", reaction_volume_ul, allow_zero=False)

    tot_cas9_pmol = cas9_pmol * rxns
    tot_sgrna_pmol = tot_cas9_pmol * ratio
    cas9_ul = tot_cas9_pmol / cas9_um
    sgrna_ul = tot_sgrna_pmol / sgrna_um
    total_ul = rxn_vol * rxns
    if cas9_ul + sgrna_ul > total_ul:
        raise ValueError("Protein/RNA stock volumes exceed total reaction volume; use higher stock or larger reaction_volume_ul.")
    buf_ul = total_ul - cas9_ul - sgrna_ul

    return CRISPRRNPResult(
        reactions=rxns,
        cas9_pmol_total=tot_cas9_pmol,
        sgrna_pmol_total=tot_sgrna_pmol,
        cas9_volume_ul=cas9_ul,
        sgrna_volume_ul=sgrna_ul,
        buffer_volume_ul=buf_ul,
        total_volume_ul=total_ul,
        incubation_minutes=15,
    )


__all__ = [
    "VesselFormatSpec",
    "CellLineSpec",
    "VESSEL_FORMATS",
    "CELL_LINE_CATALOG",
    "HemocytometerResult",
    "CellSeedingResult",
    "CellConfluencyResult",
    "TransfectionPlanResult",
    "CRISPRRNPResult",
    "calculate_hemocytometer_count",
    "plan_cell_seeding",
    "project_cell_confluency",
    "plan_transfection",
    "plan_crispr_rnp",
]
