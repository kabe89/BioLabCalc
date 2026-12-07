"""Isothermal nucleic acid amplification: LAMP, Rolling Circle (RCA), and RPA primers."""

from __future__ import annotations

from dataclasses import dataclass
import html
from typing import List, Optional, Tuple

from .dose_response import _validate_positive_scalar


@dataclass(frozen=True)
class LAMPPrimerMix:
    """Immutable 10X LAMP primer stock formulation volumes (uL)."""

    total_mix_volume_ul: float
    fip_volume_ul: float
    bip_volume_ul: float
    f3_volume_ul: float
    b3_volume_ul: float
    lf_volume_ul: float
    lb_volume_ul: float
    water_volume_ul: float


@dataclass(frozen=True)
class LAMPReactionResult:
    """Immutable Loop-Mediated Isothermal Amplification (LAMP) setup & colorimetric QC."""

    reactions: int
    reaction_volume_ul: float
    temperature_c: float
    primer_mix_10x: LAMPPrimerMix
    master_mix_2x_ul: float
    primer_mix_10x_ul: float
    template_ul_per_rxn: float
    water_ul: float
    colorimetric: bool
    tris_buffer_mm: float
    colorimetric_warning: Optional[str]
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        mode_lbl = "Colorimetric" if self.colorimetric else "Fluorescent/Turbidity"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>LAMP Setup ({html.escape(mode_lbl)} &times;{self.reactions})</h4>"
            f"<p><strong>2X Master Mix:</strong> {html.escape(f'{self.master_mix_2x_ul:.1f}')} &mu;L | "
            f"<strong>10X Primer Mix:</strong> {html.escape(f'{self.primer_mix_10x_ul:.1f}')} &mu;L | "
            f"<strong>Temp:</strong> {self.temperature_c:g} &deg;C</p>"
            "</div>"
        )


@dataclass(frozen=True)
class RCAReactionResult:
    """Immutable Phi29 Rolling Circle Amplification (RCA) setup plan."""

    reactions: int
    reaction_volume_ul: float
    temperature_c: float
    reaction_hours: float
    buffer_10x_ul: float
    dntp_ul: float
    hexamer_ul: float
    phi29_polymerase_ul: float
    water_ul: float
    estimated_dna_yield_ug_per_rxn: float

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Phi29 RCA Reaction (&times;{self.reactions})</h4>"
            f"<p><strong>Phi29:</strong> {html.escape(f'{self.phi29_polymerase_ul:.2f}')} &mu;L | "
            f"<strong>Hexamers:</strong> {html.escape(f'{self.hexamer_ul:.2f}')} &mu;L | "
            f"<strong>Est. Yield:</strong> {html.escape(f'{self.estimated_dna_yield_ug_per_rxn:.1f}')} &mu;g/rxn</p>"
            "</div>"
        )


@dataclass(frozen=True)
class RPAPrimerValidationResult:
    """Immutable Recombinase Polymerase Amplification (RPA) primer pair validation."""

    fwd_length_nt: int
    rev_length_nt: int
    fwd_gc_pct: float
    rev_gc_pct: float
    amplicon_length_bp: Optional[int]
    valid: bool
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        status = "PASS" if self.valid else "WARN"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>RPA Primer QC [{html.escape(status)}]</h4>"
            f"<p><strong>Lengths:</strong> {self.fwd_length_nt} / {self.rev_length_nt} nt | "
            f"<strong>GC:</strong> {self.fwd_gc_pct:.1f}% / {self.rev_gc_pct:.1f}%</p>"
            "</div>"
        )


def plan_lamp_reaction(
    reactions: int = 1,
    reaction_volume_ul: float = 25.0,
    include_loop_primers: bool = True,
    template_ul_per_rxn: float = 2.0,
    tris_buffer_mm: float = 0.0,
    colorimetric: bool = False,
    primer_mix_stock_ul: float = 100.0,
    primer_stock_um: float = 100.0,
    extra_fraction: float = 0.10,
) -> LAMPReactionResult:
    """Plan LAMP 10X primer mix (F3/B3/FIP/BIP/LF/LB) and reaction master mix with Tris check."""
    if isinstance(reactions, bool) or int(reactions) < 1:
        raise ValueError("reactions must be >= 1.")
    rxns = int(reactions)
    rxn_vol = _validate_positive_scalar("reaction_volume_ul", reaction_volume_ul)
    tmpl_ul = _validate_positive_scalar("template_ul_per_rxn", template_ul_per_rxn, allow_zero=True)
    tris_mm = _validate_positive_scalar("tris_buffer_mm", tris_buffer_mm, allow_zero=True)
    mix_tot = _validate_positive_scalar("primer_mix_stock_ul", primer_mix_stock_ul)
    p_stock = _validate_positive_scalar("primer_stock_um", primer_stock_um)
    extra = _validate_positive_scalar("extra_fraction", extra_fraction, allow_zero=True)

    # 10X primer concentrations (final in rxn is 1/10): FIP/BIP 16 uM, F3/B3 2 uM, LF/LB 4 uM
    fip_ul = (16.0 * mix_tot) / p_stock
    bip_ul = (16.0 * mix_tot) / p_stock
    f3_ul = (2.0 * mix_tot) / p_stock
    b3_ul = (2.0 * mix_tot) / p_stock
    lf_ul = (4.0 * mix_tot) / p_stock if include_loop_primers else 0.0
    lb_ul = (4.0 * mix_tot) / p_stock if include_loop_primers else 0.0
    used_mix = fip_ul + bip_ul + f3_ul + b3_ul + lf_ul + lb_ul
    if used_mix > mix_tot:
        raise ValueError("Primer stock concentration too low to formulate 10X LAMP primer mix.")

    pmix = LAMPPrimerMix(
        total_mix_volume_ul=mix_tot,
        fip_volume_ul=fip_ul,
        bip_volume_ul=bip_ul,
        f3_volume_ul=f3_ul,
        b3_volume_ul=b3_ul,
        lf_volume_ul=lf_ul,
        lb_volume_ul=lb_ul,
        water_volume_ul=mix_tot - used_mix,
    )

    factor = rxns * (1.0 + extra)
    mm_2x = 0.5 * rxn_vol * factor
    pmix_10x = 0.1 * rxn_vol * factor
    water_per_rxn = rxn_vol - (0.5 * rxn_vol) - (0.1 * rxn_vol) - tmpl_ul
    if water_per_rxn < -1e-9:
        raise ValueError("Template volume exceeds available reaction capacity.")
    water_ul = max(0.0, water_per_rxn) * factor

    warns: List[str] = []
    col_warn: Optional[str] = None
    if colorimetric and tris_mm > 1.0:
        col_warn = (
            f"Tris concentration ({tris_mm:g} mM > 1.0 mM) buffers pH drop and impairs colorimetric phenol red readout."
        )
        warns.append(col_warn)

    return LAMPReactionResult(
        reactions=rxns,
        reaction_volume_ul=rxn_vol,
        temperature_c=65.0,
        primer_mix_10x=pmix,
        master_mix_2x_ul=mm_2x,
        primer_mix_10x_ul=pmix_10x,
        template_ul_per_rxn=tmpl_ul,
        water_ul=water_ul,
        colorimetric=bool(colorimetric),
        tris_buffer_mm=tris_mm,
        colorimetric_warning=col_warn,
        warnings=tuple(warns),
    )


def plan_rca_reaction(
    reactions: int = 1,
    reaction_volume_ul: float = 20.0,
    phi29_units_per_rxn: float = 10.0,
    phi29_stock_u_ul: float = 10.0,
    dntp_stock_mm: float = 10.0,
    target_dntp_mm: float = 1.0,
    hexamer_stock_um: float = 500.0,
    target_hexamer_um: float = 50.0,
    reaction_hours: float = 4.0,
    extra_fraction: float = 0.10,
) -> RCAReactionResult:
    """Formulate Phi29 DNA polymerase Rolling Circle Amplification at 30 C."""
    if isinstance(reactions, bool) or int(reactions) < 1:
        raise ValueError("reactions must be >= 1.")
    rxns = int(reactions)
    rxn_vol = _validate_positive_scalar("reaction_volume_ul", reaction_volume_ul)
    u_rxn = _validate_positive_scalar("phi29_units_per_rxn", phi29_units_per_rxn)
    u_stock = _validate_positive_scalar("phi29_stock_u_ul", phi29_stock_u_ul)
    d_stock = _validate_positive_scalar("dntp_stock_mm", dntp_stock_mm)
    d_tgt = _validate_positive_scalar("target_dntp_mm", target_dntp_mm)
    h_stock = _validate_positive_scalar("hexamer_stock_um", hexamer_stock_um)
    h_tgt = _validate_positive_scalar("target_hexamer_um", target_hexamer_um)
    hrs = _validate_positive_scalar("reaction_hours", reaction_hours)
    extra = _validate_positive_scalar("extra_fraction", extra_fraction, allow_zero=True)

    factor = rxns * (1.0 + extra)
    buf_10x = 0.1 * rxn_vol * factor
    dntp_ul = (d_tgt * rxn_vol / d_stock) * factor
    hex_ul = (h_tgt * rxn_vol / h_stock) * factor
    phi_ul = (u_rxn / u_stock) * factor
    used_per_rxn = (buf_10x + dntp_ul + hex_ul + phi_ul) / factor
    if used_per_rxn > rxn_vol:
        raise ValueError("RCA reagent volumes exceed reaction_volume_ul.")
    water_ul = (rxn_vol - used_per_rxn) * factor
    est_yield = min(50.0, 2.5 * hrs * (rxn_vol / 20.0))

    return RCAReactionResult(
        reactions=rxns,
        reaction_volume_ul=rxn_vol,
        temperature_c=30.0,
        reaction_hours=hrs,
        buffer_10x_ul=buf_10x,
        dntp_ul=dntp_ul,
        hexamer_ul=hex_ul,
        phi29_polymerase_ul=phi_ul,
        water_ul=water_ul,
        estimated_dna_yield_ug_per_rxn=est_yield,
    )


def _clean_dna(seq: str, label: str) -> str:
    s = str(seq or "").strip().upper()
    if not s or any(ch not in "ACGT" for ch in s):
        raise ValueError(f"{label} must be a non-empty DNA string containing only A, C, G, T.")
    return s


def _revcomp(seq: str) -> str:
    comp = {"A": "T", "T": "A", "C": "G", "G": "C"}
    return "".join(comp[ch] for ch in reversed(seq))


def validate_rpa_primers(
    fwd_primer: str,
    rev_primer: str,
    amplicon_length_bp: Optional[int] = None,
) -> RPAPrimerValidationResult:
    """Validate primer length (30-35 nt), GC (30-70%), 3' dimer risk, and amplicon size for RPA."""
    fwd = _clean_dna(fwd_primer, "fwd_primer")
    rev = _clean_dna(rev_primer, "rev_primer")
    if amplicon_length_bp is not None and (isinstance(amplicon_length_bp, bool) or int(amplicon_length_bp) <= 0):
        raise ValueError("amplicon_length_bp must be > 0.")

    warns: List[str] = []
    for label, seq in (("Forward", fwd), ("Reverse", rev)):
        if len(seq) < 30 or len(seq) > 35:
            warns.append(f"{label} RPA primer length {len(seq)} nt outside optimal 30-35 nt.")
        gc = 100.0 * sum(1 for c in seq if c in ("G", "C")) / len(seq)
        if gc < 30.0 or gc > 70.0:
            warns.append(f"{label} RPA primer GC% ({gc:.1f}%) outside recommended 30-70%.")
        if "GGGG" in seq or "CCCC" in seq or "AAAA" in seq or "TTTT" in seq:
            warns.append(f"{label} RPA primer contains a >=4 bp homopolymer run.")
        if seq.endswith("GGG") or seq.endswith("CCC"):
            warns.append(f"{label} RPA primer has a heavy 3' GC clamp (>2 G/C at 3' end).")

    # Check 3' end self/cross complementarity >= 4 nt
    if len(fwd) >= 4 and len(rev) >= 4 and fwd[-4:] == _revcomp(rev[-4:]):
        warns.append("Potential 3'-end heterodimer match (>=4 bp) between RPA primers.")

    if amplicon_length_bp is not None and int(amplicon_length_bp) > 500:
        warns.append(f"RPA amplicon length {int(amplicon_length_bp)} bp exceeds recommended 100-500 bp efficiency window.")

    fwd_gc = 100.0 * sum(1 for c in fwd if c in ("G", "C")) / len(fwd)
    rev_gc = 100.0 * sum(1 for c in rev if c in ("G", "C")) / len(rev)

    return RPAPrimerValidationResult(
        fwd_length_nt=len(fwd),
        rev_length_nt=len(rev),
        fwd_gc_pct=fwd_gc,
        rev_gc_pct=rev_gc,
        amplicon_length_bp=int(amplicon_length_bp) if amplicon_length_bp is not None else None,
        valid=len(warns) == 0,
        warnings=tuple(warns),
    )


__all__ = [
    "LAMPPrimerMix",
    "LAMPReactionResult",
    "RCAReactionResult",
    "RPAPrimerValidationResult",
    "plan_lamp_reaction",
    "plan_rca_reaction",
    "validate_rpa_primers",
]
