"""MIQE-compliant qPCR analysis: ddCt (Livak), Pfaffl efficiency-corrected ratio, melt curve, QC."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Dict, List, Optional, Sequence, Tuple

from .dose_response import _validate_finite_sequence, _validate_positive_scalar
from .stats_qc import WelchTTestResult, welch_t_test


@dataclass(frozen=True)
class DDCtResult:
    """Immutable Livak & Schmittgen (2001) 2^(-ddCt) relative expression result."""

    target_gene: str
    reference_genes: Tuple[str, ...]
    control_condition: str
    treatment_condition: str
    delta_ct_control: float
    delta_ct_treatment: float
    delta_delta_ct: float
    fold_change: float
    log2_fold_change: float
    p_value: Optional[float]
    significant: Optional[bool]
    delta_ct_control_samples: Tuple[float, ...]
    delta_ct_treatment_samples: Tuple[float, ...]
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "reference_genes", tuple(str(g) for g in self.reference_genes))
        object.__setattr__(
            self, "delta_ct_control_samples", tuple(float(x) for x in self.delta_ct_control_samples)
        )
        object.__setattr__(
            self, "delta_ct_treatment_samples", tuple(float(x) for x in self.delta_ct_treatment_samples)
        )
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        p_txt = "N/A" if self.p_value is None else f"{self.p_value:.4g}"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>qPCR &Delta;&Delta;Ct ({html.escape(self.target_gene)})</h4>"
            f"<p><strong>Fold Change:</strong> {html.escape(f'{self.fold_change:.4f}')}x | "
            f"<strong>log2FC:</strong> {html.escape(f'{self.log2_fold_change:+.3f}')} | "
            f"<strong>p:</strong> {html.escape(p_txt)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class PfafflResult:
    """Immutable Pfaffl (2001) efficiency-corrected relative expression ratio."""

    target_gene: str
    reference_gene: str
    e_target: float
    e_ref: float
    delta_ct_target: float
    delta_ct_ref: float
    ratio: float
    log2_fold_change: float

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Pfaffl qPCR Ratio ({html.escape(self.target_gene)})</h4>"
            f"<p><strong>Ratio:</strong> {html.escape(f'{self.ratio:.4f}')} | "
            f"<strong>E_target:</strong> {html.escape(f'{self.e_target:.3f}')}, "
            f"<strong>E_ref:</strong> {html.escape(f'{self.e_ref:.3f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class MeltPeak:
    """Immutable derivative melt peak detected from -dF/dT."""

    temperature_c: float
    neg_df_dt: float
    is_primary: bool
    is_primer_dimer_candidate: bool


@dataclass(frozen=True)
class MeltCurveResult:
    """Immutable qPCR melt curve derivative analysis result."""

    primary_tm_c: float
    primary_peak_height: float
    peaks: Tuple[MeltPeak, ...]
    primer_dimer_detected: bool
    single_specific_peak: bool
    temperatures_c: Tuple[float, ...]
    neg_df_dt: Tuple[float, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "peaks", tuple(self.peaks))
        object.__setattr__(self, "temperatures_c", tuple(float(x) for x in self.temperatures_c))
        object.__setattr__(self, "neg_df_dt", tuple(float(x) for x in self.neg_df_dt))

    def _repr_html_(self) -> str:
        spec = "Specific Single Peak" if self.single_specific_peak else "Secondary / Dimer Peak Detected"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>qPCR Melt Curve Analysis</h4>"
            f"<p><strong>Primary Tm:</strong> {html.escape(f'{self.primary_tm_c:.2f}')} &deg;C | "
            f"<strong>Call:</strong> {html.escape(spec)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class MIQEQCResult:
    """Immutable MIQE guideline compliance evaluation."""

    passed: bool
    replicate_sd: Optional[float]
    ntc_ct: Optional[float]
    amplification_efficiency_pct: Optional[float]
    standard_curve_r2: Optional[float]
    flags: Tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "flags", tuple(str(f) for f in self.flags))

    def _repr_html_(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>MIQE QC [{html.escape(status)}]</h4>"
            f"<p><strong>Flags:</strong> {html.escape(', '.join(self.flags) if self.flags else 'None')}</p>"
            "</div>"
        )


def _validate_ct_series(name: str, values: Sequence[float]) -> Tuple[float, ...]:
    cts = _validate_finite_sequence(name, values, min_len=1)
    for i, ct in enumerate(cts):
        if ct < 0.0 or ct > 60.0:
            raise ValueError(f"{name}[{i}] must lie within [0, 60] cycles (got {ct}).")
    return cts


def analyze_ddct(
    control_target_cts: Sequence[float],
    control_ref_cts: Dict[str, Sequence[float]],
    treatment_target_cts: Sequence[float],
    treatment_ref_cts: Dict[str, Sequence[float]],
    target_gene: str = "Target",
    control_condition: str = "Control",
    treatment_condition: str = "Treatment",
    alpha: float = 0.05,
) -> DDCtResult:
    """Compute Livak 2^(-ddCt) with multi-reference geometric-mean normalization and Welch t-test."""
    ctrl_t = _validate_ct_series("control_target_cts", control_target_cts)
    treat_t = _validate_ct_series("treatment_target_cts", treatment_target_cts)
    if not control_ref_cts or not treatment_ref_cts:
        raise ValueError("At least one reference gene must be provided.")
    ref_names = tuple(sorted(control_ref_cts.keys()))
    if tuple(sorted(treatment_ref_cts.keys())) != ref_names:
        raise ValueError("Reference gene keys must match between control and treatment.")

    n_ctrl = len(ctrl_t)
    n_treat = len(treat_t)
    ctrl_refs_valid: Dict[str, Tuple[float, ...]] = {}
    treat_refs_valid: Dict[str, Tuple[float, ...]] = {}
    for ref in ref_names:
        c_vec = _validate_ct_series(f"control_ref_cts[{ref!r}]", control_ref_cts[ref])
        t_vec = _validate_ct_series(f"treatment_ref_cts[{ref!r}]", treatment_ref_cts[ref])
        if len(c_vec) != n_ctrl:
            raise ValueError(f"control_ref_cts[{ref!r}] length {len(c_vec)} != {n_ctrl}.")
        if len(t_vec) != n_treat:
            raise ValueError(f"treatment_ref_cts[{ref!r}] length {len(t_vec)} != {n_treat}.")
        ctrl_refs_valid[ref] = c_vec
        treat_refs_valid[ref] = t_vec

    # Arithmetic mean of Ct across references equals -log2(geometric_mean(2^-Ct))
    dct_ctrl_samples = tuple(
        ctrl_t[i] - (sum(ctrl_refs_valid[r][i] for r in ref_names) / len(ref_names))
        for i in range(n_ctrl)
    )
    dct_treat_samples = tuple(
        treat_t[i] - (sum(treat_refs_valid[r][i] for r in ref_names) / len(ref_names))
        for i in range(n_treat)
    )

    mean_dct_ctrl = sum(dct_ctrl_samples) / n_ctrl
    mean_dct_treat = sum(dct_treat_samples) / n_treat
    ddct = mean_dct_treat - mean_dct_ctrl
    fold_change = 2.0 ** (-ddct)
    log2_fc = -ddct

    warns: List[str] = []
    p_val: Optional[float] = None
    sig: Optional[bool] = None
    if n_ctrl >= 2 and n_treat >= 2:
        try:
            w: WelchTTestResult = welch_t_test(dct_treat_samples, dct_ctrl_samples, alpha=alpha)
            p_val = w.p_value
            sig = w.significant
        except ValueError as exc:
            warns.append(str(exc))
    else:
        warns.append("Fewer than 2 replicates in at least one group; Welch t-test skipped.")

    return DDCtResult(
        target_gene=target_gene,
        reference_genes=ref_names,
        control_condition=control_condition,
        treatment_condition=treatment_condition,
        delta_ct_control=mean_dct_ctrl,
        delta_ct_treatment=mean_dct_treat,
        delta_delta_ct=ddct,
        fold_change=fold_change,
        log2_fold_change=log2_fc,
        p_value=p_val,
        significant=sig,
        delta_ct_control_samples=dct_ctrl_samples,
        delta_ct_treatment_samples=dct_treat_samples,
        warnings=tuple(warns),
    )


def analyze_pfaffl(
    control_target_cts: Sequence[float],
    treatment_target_cts: Sequence[float],
    control_ref_cts: Sequence[float],
    treatment_ref_cts: Sequence[float],
    e_target: float = 2.0,
    e_ref: float = 2.0,
    target_gene: str = "Target",
    reference_gene: str = "Reference",
) -> PfafflResult:
    """Compute Pfaffl (2001) efficiency-corrected relative expression ratio."""
    et = _validate_positive_scalar("e_target", e_target)
    er = _validate_positive_scalar("e_ref", e_ref)
    if et <= 1.0 or er <= 1.0:
        raise ValueError("Amplification base efficiencies (e_target, e_ref) must be > 1.0.")

    ct_c = _validate_ct_series("control_target_cts", control_target_cts)
    ct_t = _validate_ct_series("treatment_target_cts", treatment_target_cts)
    cr_c = _validate_ct_series("control_ref_cts", control_ref_cts)
    cr_t = _validate_ct_series("treatment_ref_cts", treatment_ref_cts)

    dct_target = (sum(ct_c) / len(ct_c)) - (sum(ct_t) / len(ct_t))
    dct_ref = (sum(cr_c) / len(cr_c)) - (sum(cr_t) / len(cr_t))

    ratio = (et ** dct_target) / (er ** dct_ref)
    return PfafflResult(
        target_gene=target_gene,
        reference_gene=reference_gene,
        e_target=et,
        e_ref=er,
        delta_ct_target=dct_target,
        delta_ct_ref=dct_ref,
        ratio=ratio,
        log2_fold_change=math.log2(ratio),
    )


def analyze_melt_curve(
    temperatures_c: Sequence[float],
    fluorescence: Sequence[float],
    min_relative_prominence: float = 0.08,
) -> MeltCurveResult:
    """Analyze high-resolution melt curve using numerical -dF/dT to detect Tm & primer dimers."""
    temps = _validate_finite_sequence("temperatures_c", temperatures_c, min_len=5)
    fluo = _validate_finite_sequence("fluorescence", fluorescence, min_len=5)
    if len(temps) != len(fluo):
        raise ValueError("temperatures_c and fluorescence must have identical length.")
    for i in range(1, len(temps)):
        if temps[i] <= temps[i - 1]:
            raise ValueError("temperatures_c must be strictly increasing.")
    if not (0.0 < min_relative_prominence < 1.0):
        raise ValueError("min_relative_prominence must lie in (0, 1).")

    n = len(temps)
    neg_deriv: List[float] = []
    for i in range(n):
        if i == 0:
            df = (fluo[1] - fluo[0]) / (temps[1] - temps[0])
        elif i == n - 1:
            df = (fluo[-1] - fluo[-2]) / (temps[-1] - temps[-2])
        else:
            df = (fluo[i + 1] - fluo[i - 1]) / (temps[i + 1] - temps[i - 1])
        neg_deriv.append(-df)

    # Identify local maxima in -dF/dT
    cand_indices: List[int] = []
    for i in range(1, n - 1):
        if neg_deriv[i] > neg_deriv[i - 1] and neg_deriv[i] >= neg_deriv[i + 1] and neg_deriv[i] > 0.0:
            cand_indices.append(i)
    if not cand_indices:
        best_idx = max(range(n), key=lambda idx: neg_deriv[idx])
        cand_indices.append(best_idx)

    primary_idx = max(cand_indices, key=lambda idx: neg_deriv[idx])
    max_height = max(1e-12, neg_deriv[primary_idx])
    primary_tm = temps[primary_idx]

    sig_indices = [idx for idx in cand_indices if neg_deriv[idx] >= min_relative_prominence * max_height]
    peaks: List[MeltPeak] = []
    dimer_detected = False
    for idx in sig_indices:
        t_val = temps[idx]
        is_prim = idx == primary_idx
        is_dimer = (not is_prim) and (t_val < primary_tm - 3.5 or t_val < 77.0)
        if is_dimer:
            dimer_detected = True
        peaks.append(
            MeltPeak(
                temperature_c=t_val,
                neg_df_dt=neg_deriv[idx],
                is_primary=is_prim,
                is_primer_dimer_candidate=is_dimer,
            )
        )

    return MeltCurveResult(
        primary_tm_c=primary_tm,
        primary_peak_height=neg_deriv[primary_idx],
        peaks=tuple(peaks),
        primer_dimer_detected=dimer_detected,
        single_specific_peak=(len(peaks) == 1 and not dimer_detected),
        temperatures_c=temps,
        neg_df_dt=tuple(neg_deriv),
    )


def evaluate_miqe_qc(
    replicate_cts: Optional[Sequence[float]] = None,
    ntc_ct: Optional[float] = None,
    amplification_efficiency_pct: Optional[float] = None,
    standard_curve_r2: Optional[float] = None,
    min_sample_ct: Optional[float] = None,
) -> MIQEQCResult:
    """Audit qPCR run parameters against core MIQE quality thresholds."""
    flags: List[str] = []
    rep_sd: Optional[float] = None
    if replicate_cts is not None:
        cts = _validate_ct_series("replicate_cts", replicate_cts)
        if len(cts) < 2:
            raise ValueError("replicate_cts requires at least 2 replicates for SD assessment.")
        mean_ct = sum(cts) / len(cts)
        rep_sd = math.sqrt(sum((c - mean_ct) ** 2 for c in cts) / (len(cts) - 1))
        if rep_sd > 0.25:
            flags.append(f"HIGH_REPLICATE_SD ({rep_sd:.3f} > 0.25)")

    ntc_val: Optional[float] = None
    if ntc_ct is not None:
        ntc_val = _validate_positive_scalar("ntc_ct", ntc_ct, allow_zero=False)
        if ntc_val < 35.0:
            flags.append(f"NTC_CONTAMINATION (Ct={ntc_val:.2f} < 35.0)")
        elif min_sample_ct is not None:
            ms = _validate_positive_scalar("min_sample_ct", min_sample_ct, allow_zero=False)
            if (ntc_val - ms) < 5.0:
                flags.append(f"NTC_DELTA_CT_LOW (delta={ntc_val - ms:.2f} < 5.0)")

    eff_val: Optional[float] = None
    if amplification_efficiency_pct is not None:
        eff_val = float(amplification_efficiency_pct)
        if not math.isfinite(eff_val):
            raise ValueError("amplification_efficiency_pct must be finite.")
        if eff_val < 90.0 or eff_val > 110.0:
            flags.append(f"EFFICIENCY_OUT_OF_RANGE ({eff_val:.1f}% outside 90-110%)")

    r2_val: Optional[float] = None
    if standard_curve_r2 is not None:
        r2_val = float(standard_curve_r2)
        if not math.isfinite(r2_val) or r2_val > 1.0:
            raise ValueError("standard_curve_r2 must be finite and <= 1.0.")
        if r2_val < 0.99:
            flags.append(f"LOW_STANDARD_CURVE_R2 ({r2_val:.4f} < 0.99)")

    return MIQEQCResult(
        passed=len(flags) == 0,
        replicate_sd=rep_sd,
        ntc_ct=ntc_val,
        amplification_efficiency_pct=eff_val,
        standard_curve_r2=r2_val,
        flags=tuple(flags),
    )


__all__ = [
    "DDCtResult",
    "PfafflResult",
    "MeltPeak",
    "MeltCurveResult",
    "MIQEQCResult",
    "analyze_ddct",
    "analyze_pfaffl",
    "analyze_melt_curve",
    "evaluate_miqe_qc",
]
