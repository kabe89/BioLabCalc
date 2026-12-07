"""Ligand binding equilibria, Morrison tight-binding solver, and SPR 1:1 Langmuir kinetics."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Callable, List, Optional, Sequence, Tuple

from .dose_response import (
    _nelder_mead,
    _prepare_dose_inputs,
    _run_lm,
    _validate_finite_sequence,
    _validate_positive_scalar,
)

# Gas constant in kcal / (mol * K) — CODATA exact molar gas constant R / 4184
R_KCAL_MOL_K = 1.98720425864083e-3
CAL_TO_JOULE = 4.184


def _validate_temperature_c(temperature_celsius: float) -> Tuple[float, float]:
    if isinstance(temperature_celsius, bool):
        raise ValueError("temperature_celsius must be numeric, not bool.")
    try:
        t_c = float(temperature_celsius)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"temperature_celsius is not numeric: {temperature_celsius!r}") from exc
    if not math.isfinite(t_c):
        raise ValueError(f"temperature_celsius must be finite (got {t_c!r}).")
    t_k = t_c + 273.15
    if t_k <= 0.0:
        raise ValueError(f"temperature_celsius must be > -273.15 C (got {t_c}).")
    return t_c, t_k


def _regression_summary(
    observed: Sequence[float],
    predicted: Sequence[float],
    num_params: int,
) -> Tuple[Tuple[float, ...], float, float, float, float]:
    """Compute residuals, SSE, R^2, RMSE, and corrected AICc."""
    n = len(observed)
    residuals = tuple(float(predicted[i] - observed[i]) for i in range(n))
    sse = sum(r * r for r in residuals)
    y_mean = sum(observed) / n
    sst = sum((y - y_mean) ** 2 for y in observed)
    r_squared = 1.0 - (sse / sst) if sst > 1e-18 else 1.0
    rmse = math.sqrt(sse / n)
    sse_safe = max(sse, 1e-18)
    aic = n * math.log(sse_safe / n) + 2.0 * num_params
    if n > num_params + 1:
        aic_c = aic + (2.0 * num_params * (num_params + 1)) / (n - num_params - 1)
    else:
        aic_c = aic + 2.0 * num_params * (num_params + 1)
    return residuals, sse, r_squared, rmse, aic_c


def _fit_multistart(
    residual_fn: Callable[[List[float]], List[float]],
    starts: Sequence[List[float]],
    bounds: Sequence[Tuple[float, float]],
    nm_steps: Sequence[float],
) -> Tuple[List[float], float, bool, int]:
    """Run multi-start Levenberg-Marquardt plus bounded Nelder-Mead fallback."""
    def _sse_fn(params: List[float]) -> float:
        r = residual_fn(params)
        return sum(v * v for v in r)

    candidates = []
    for x0 in starts:
        p_lm, sse_lm, conv_lm, it_lm, _ = _run_lm(residual_fn, list(x0), bounds)
        candidates.append((sse_lm, p_lm, conv_lm, it_lm))

    candidates.sort(key=lambda item: item[0])
    best_sse, best_p, best_conv, best_iters = candidates[0]

    if not best_conv or best_sse > 1e-6:
        p_nm, sse_nm, it_nm = _nelder_mead(_sse_fn, best_p, list(nm_steps), bounds, max_iter=700)
        if sse_nm < best_sse:
            p_pol, sse_pol, conv_pol, it_pol, _ = _run_lm(
                residual_fn, p_nm, bounds, max_iter=150
            )
            if sse_pol <= sse_nm:
                return p_pol, sse_pol, conv_pol, best_iters + it_nm + it_pol
            return p_nm, sse_nm, True, best_iters + it_nm

    return best_p, best_sse, best_conv, best_iters


@dataclass(frozen=True)
class BindingThermodynamicsResult:
    """Immutable standard-state binding free energy and affinity constants."""

    kd_m: float
    ka_per_m: float
    temperature_celsius: float
    temperature_kelvin: float
    delta_g_kcal_mol: float
    delta_g_kj_mol: float

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Binding Thermodynamics (1 M Standard State)</h4>"
            f"<p><strong>Kd:</strong> {html.escape(f'{self.kd_m:.4e}')} M | "
            f"<strong>Ka:</strong> {html.escape(f'{self.ka_per_m:.4e}')} M<sup>-1</sup> | "
            f"<strong>&Delta;G&deg;:</strong> {html.escape(f'{self.delta_g_kcal_mol:.3f}')} kcal/mol "
            f"({html.escape(f'{self.delta_g_kj_mol:.3f}')} kJ/mol) at "
            f"{html.escape(f'{self.temperature_celsius:.2f}')} &deg;C</p>"
            "</div>"
        )


@dataclass(frozen=True)
class EquilibriumBindingResult:
    """Immutable one-site saturation binding fit (with optional non-specific binding)."""

    model: str
    bmax: float
    kd: float
    ns: float
    scatchard_coords: Tuple[Tuple[float, float], ...]
    receptor_conc: Optional[float]
    tight_binding_warning: bool
    r_squared: float
    rmse: float
    aic_c: float
    residuals: Tuple[float, ...]
    converged: bool
    iterations: int
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "scatchard_coords",
            tuple((float(b), float(bf)) for b, bf in self.scatchard_coords),
        )
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def predict(self, ligand_conc: float) -> float:
        lig = _validate_positive_scalar("ligand_conc", ligand_conc, allow_zero=True)
        return (self.bmax * lig) / (self.kd + lig) + self.ns * lig

    def _repr_html_(self) -> str:
        warn_badge = " | <strong>Warning: Tight Binding Regime</strong>" if self.tight_binding_warning else ""
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>One-Site Equilibrium Binding ({html.escape(self.model)})</h4>"
            f"<p><strong>Bmax:</strong> {html.escape(f'{self.bmax:.5g}')} | "
            f"<strong>Kd:</strong> {html.escape(f'{self.kd:.5g}')} | "
            f"<strong>NS:</strong> {html.escape(f'{self.ns:.4g}')} | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')}"
            f"{warn_badge}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class MorrisonBindingResult:
    """Immutable Morrison (1969) quadratic tight-binding regression result."""

    kd_app: float
    receptor_conc: float
    baseline: float
    amplitude: float
    bmax_or_span: float
    mode: str
    fractional_occupancy: Tuple[float, ...]
    r_squared: float
    rmse: float
    aic_c: float
    residuals: Tuple[float, ...]
    converged: bool
    iterations: int
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "fractional_occupancy", tuple(float(v) for v in self.fractional_occupancy)
        )
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def predict(self, ligand_conc: float) -> float:
        lig = _validate_positive_scalar("ligand_conc", ligand_conc, allow_zero=True)
        occ = _morrison_fraction_bound(lig, self.receptor_conc, self.kd_app)
        return self.baseline + self.amplitude * occ

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Morrison Tight-Binding Fit ({html.escape(self.mode)})</h4>"
            f"<p><strong>Kd_app:</strong> {html.escape(f'{self.kd_app:.5g}')} | "
            f"<strong>[E]total:</strong> {html.escape(f'{self.receptor_conc:.5g}')} | "
            f"<strong>Span:</strong> {html.escape(f'{self.bmax_or_span:.5g}')} | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class SPRKineticsResult:
    """Immutable Surface Plasmon Resonance (SPR) 1:1 Langmuir kinetic fit result."""

    kon: float
    koff: float
    kd_m: float
    residence_time_s: float
    delta_g_kcal_mol: float
    rmax_apparent: float
    r_eq: float
    r_dissoc_0: float
    analyte_conc_m: float
    temperature_celsius: float
    mass_transport_warning: bool
    r_squared: float
    rmse: float
    aic_c: float
    residuals: Tuple[float, ...]
    converged: bool
    iterations: int
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        mt_note = " | <strong>Mass-Transport Warning</strong>" if self.mass_transport_warning else ""
        return (
            "<div class='biolabcalc-card'>"
            "<h4>SPR 1:1 Langmuir Kinetics</h4>"
            f"<p><strong>kon:</strong> {html.escape(f'{self.kon:.4e}')} M<sup>-1</sup>s<sup>-1</sup> | "
            f"<strong>koff:</strong> {html.escape(f'{self.koff:.4e}')} s<sup>-1</sup> | "
            f"<strong>Kd:</strong> {html.escape(f'{self.kd_m:.4e}')} M | "
            f"<strong>&tau;:</strong> {html.escape(f'{self.residence_time_s:.3g}')} s | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')}"
            f"{mt_note}</p>"
            "</div>"
        )


def calculate_binding_thermodynamics(
    kd_m: float,
    temperature_celsius: float = 25.0,
) -> BindingThermodynamicsResult:
    """Compute standard-state binding free energy DeltaG = R*T*ln(Kd/1M) and Ka."""
    kd = _validate_positive_scalar("kd_m", kd_m, allow_zero=False)
    t_c, t_k = _validate_temperature_c(temperature_celsius)
    delta_g_kcal = R_KCAL_MOL_K * t_k * math.log(kd)
    delta_g_kj = delta_g_kcal * CAL_TO_JOULE
    ka = 1.0 / kd
    return BindingThermodynamicsResult(
        kd_m=kd,
        ka_per_m=ka,
        temperature_celsius=t_c,
        temperature_kelvin=t_k,
        delta_g_kcal_mol=delta_g_kcal,
        delta_g_kj_mol=delta_g_kj,
    )


def fit_one_site_binding(
    ligand_concs: Sequence[float],
    responses: Sequence[float],
    include_nonspecific: bool = False,
    receptor_conc: Optional[float] = None,
) -> EquilibriumBindingResult:
    """Fit one-site saturation binding: y = (Bmax * [L]) / (Kd + [L]) + NS * [L]."""
    min_pts = 4 if include_nonspecific else 3
    concs, resps = _prepare_dose_inputs(ligand_concs, responses, min_pts)
    rec_conc: Optional[float] = None
    if receptor_conc is not None:
        rec_conc = _validate_positive_scalar("receptor_conc", receptor_conc, allow_zero=False)

    n = len(concs)
    pos_concs = [c for c in concs if c > 0.0]
    min_c = min(pos_concs)
    max_c = max(pos_concs)
    y_max = max(resps)
    y_min = min(resps)
    y_span = max(1e-6, y_max - min(0.0, y_min))

    pairs = sorted(zip(concs, resps), key=lambda p: p[0])
    est_ns = 0.0
    if include_nonspecific and len(pairs) >= 3:
        c1, y1 = pairs[-2]
        c2, y2 = pairs[-1]
        if c2 > c1:
            est_ns = max(0.0, (y2 - y1) / (c2 - c1))

    specific_est_max = max(1e-6, max(y - est_ns * c for c, y in pairs))
    half_target = 0.5 * specific_est_max
    est_kd = math.sqrt(min_c * max_c)
    for c, y in pairs:
        if c > 0.0 and (y - est_ns * c) >= half_target:
            est_kd = c
            break

    log_kd_bounds = (math.log(min_c) - 8.0, math.log(max_c) + 8.0)
    bmax_bounds = (1e-9, max(1.0, y_max * 10.0))
    ns_bounds = (0.0, max(1e-3, (y_max / max(min_c, 1e-12)) * 2.0))

    if include_nonspecific:
        bounds: List[Tuple[float, float]] = [bmax_bounds, log_kd_bounds, ns_bounds]

        def _residuals(params: List[float]) -> List[float]:
            bmax_val = params[0]
            kd_val = math.exp(params[1])
            ns_val = params[2]
            return [
                (bmax_val * concs[i]) / (kd_val + concs[i]) + ns_val * concs[i] - resps[i]
                for i in range(n)
            ]

        kd_seeds = [est_kd, math.sqrt(min_c * max_c), 0.2 * max_c]
        starts = [
            [specific_est_max * 1.1, math.log(max(1e-18, k)), max(0.0, ns_s)]
            for k in kd_seeds
            for ns_s in (est_ns, 0.5 * est_ns)
        ]
        nm_steps = [0.1 * y_span, 0.5, max(1e-4, 0.25 * est_ns)]
    else:
        bounds = [bmax_bounds, log_kd_bounds]

        def _residuals(params: List[float]) -> List[float]:
            bmax_val = params[0]
            kd_val = math.exp(params[1])
            return [
                (bmax_val * concs[i]) / (kd_val + concs[i]) - resps[i]
                for i in range(n)
            ]

        kd_seeds = [est_kd, math.sqrt(min_c * max_c), 0.25 * max_c]
        starts = [[max(1e-6, y_max) * 1.05, math.log(max(1e-18, k))] for k in kd_seeds]
        nm_steps = [0.1 * y_span, 0.5]

    best_p, _, converged, iterations = _fit_multistart(_residuals, starts, bounds, nm_steps)
    bmax = best_p[0]
    kd = math.exp(best_p[1])
    ns = best_p[2] if include_nonspecific else 0.0

    preds = [(bmax * concs[i]) / (kd + concs[i]) + ns * concs[i] for i in range(n)]
    residuals, _, r_squared, rmse, aic_c = _regression_summary(
        resps, preds, 3 if include_nonspecific else 2
    )

    scatchard: List[Tuple[float, float]] = []
    for c, y in zip(concs, resps):
        if c > 0.0:
            bound_specific = y - ns * c
            scatchard.append((bound_specific, bound_specific / c))

    warnings_list: List[str] = []
    tight_warning = False
    if rec_conc is not None and rec_conc >= 0.1 * kd:
        tight_warning = True
        warnings_list.append(
            f"Ligand depletion / tight-binding regime ([R]={rec_conc:.4g} >= 0.1*Kd={0.1 * kd:.4g}); "
            "consider fit_morrison_tight_binding()."
        )

    return EquilibriumBindingResult(
        model="one_site_specific_plus_ns" if include_nonspecific else "one_site_specific",
        bmax=bmax,
        kd=kd,
        ns=ns,
        scatchard_coords=tuple(scatchard),
        receptor_conc=rec_conc,
        tight_binding_warning=tight_warning,
        r_squared=r_squared,
        rmse=rmse,
        aic_c=aic_c,
        residuals=residuals,
        converged=converged,
        iterations=iterations,
        warnings=tuple(warnings_list),
    )


def _morrison_fraction_bound(ligand_conc: float, receptor_conc: float, kd_app: float) -> float:
    """Exact quadratic Morrison (1969) fractional occupancy [EL]/[E] in [0, 1]."""
    if ligand_conc <= 0.0:
        return 0.0
    total = receptor_conc + ligand_conc + kd_app
    discriminant = max(0.0, total * total - 4.0 * receptor_conc * ligand_conc)
    el = 0.5 * (total - math.sqrt(discriminant))
    frac = el / receptor_conc
    return max(0.0, min(1.0, frac))


def fit_morrison_tight_binding(
    ligand_concs: Sequence[float],
    responses: Sequence[float],
    receptor_conc: float,
) -> MorrisonBindingResult:
    """Fit Morrison (1969) tight-binding equation with fixed total receptor/enzyme [E]."""
    rec_conc = _validate_positive_scalar("receptor_conc", receptor_conc, allow_zero=False)
    concs, resps = _prepare_dose_inputs(ligand_concs, responses, min_points=4)
    n = len(concs)
    pos_concs = [c for c in concs if c > 0.0]
    min_c = min(pos_concs)
    max_c = max(pos_concs)

    pairs = sorted(zip(concs, resps), key=lambda p: p[0])
    low_y = sum(y for _, y in pairs[: max(1, n // 4)]) / max(1, n // 4)
    high_y = sum(y for _, y in pairs[-max(1, n // 4) :]) / max(1, n // 4)
    is_inhibition = low_y > high_y

    y_min = min(resps)
    y_max = max(resps)
    y_span = max(1e-6, y_max - y_min)

    low_kd_bound = min(min_c, rec_conc) * 1e-4
    high_kd_bound = max(max_c, rec_conc) * 1e3
    log_kd_bounds = (math.log(max(1e-18, low_kd_bound)), math.log(max(1e-12, high_kd_bound)))
    base_bounds = (y_min - 2.0 * y_span, y_max + 2.0 * y_span)
    amp_bounds = (-4.0 * y_span, 4.0 * y_span)
    bounds = [log_kd_bounds, base_bounds, amp_bounds]

    def _residuals(params: List[float]) -> List[float]:
        kd_val = math.exp(params[0])
        base_val = params[1]
        amp_val = params[2]
        return [
            base_val + amp_val * _morrison_fraction_bound(concs[i], rec_conc, kd_val) - resps[i]
            for i in range(n)
        ]

    base0 = y_max if is_inhibition else (0.0 if y_min >= 0.0 else y_min)
    amp0 = -(y_span) if is_inhibition else (y_max - base0)
    kd_seeds = [
        max(1e-18, 0.1 * rec_conc),
        max(1e-18, rec_conc),
        max(1e-18, math.sqrt(min_c * max_c)),
    ]
    base_seeds = [base0, pairs[0][1]] if not is_inhibition else [pairs[0][1], y_max]
    starts = []
    for k_s in kd_seeds:
        for b_s in base_seeds:
            a_s = -(y_max - y_min) if is_inhibition else (y_max - b_s)
            starts.append([math.log(k_s), b_s, a_s])

    nm_steps = [0.5, 0.1 * y_span, 0.1 * y_span]
    best_p, _, converged, iterations = _fit_multistart(_residuals, starts, bounds, nm_steps)
    kd_app = math.exp(best_p[0])
    baseline = best_p[1]
    amplitude = best_p[2]

    fractions = tuple(_morrison_fraction_bound(c, rec_conc, kd_app) for c in concs)
    preds = [baseline + amplitude * f for f in fractions]
    residuals, _, r_squared, rmse, aic_c = _regression_summary(resps, preds, 3)

    mode = "inhibition" if amplitude < 0.0 else "saturation"
    warnings_list: List[str] = []
    if kd_app > 10.0 * rec_conc:
        warnings_list.append(
            f"Weak-binding regime (Kd_app={kd_app:.4g} > 10*[E]={10.0 * rec_conc:.4g}); "
            "free ligand approximates total ligand."
        )

    return MorrisonBindingResult(
        kd_app=kd_app,
        receptor_conc=rec_conc,
        baseline=baseline,
        amplitude=amplitude,
        bmax_or_span=abs(amplitude),
        mode=mode,
        fractional_occupancy=fractions,
        r_squared=r_squared,
        rmse=rmse,
        aic_c=aic_c,
        residuals=residuals,
        converged=converged,
        iterations=iterations,
        warnings=tuple(warnings_list),
    )


def _validate_time_response_phase(
    name_t: str,
    name_r: str,
    times: Sequence[float],
    responses: Sequence[float],
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    t_seq = _validate_finite_sequence(name_t, times, min_len=3)
    r_seq = _validate_finite_sequence(name_r, responses, min_len=3)
    if len(t_seq) != len(r_seq):
        raise ValueError(f"{name_t} and {name_r} must have identical length ({len(t_seq)} != {len(r_seq)}).")
    for i in range(1, len(t_seq)):
        if t_seq[i] < t_seq[i - 1]:
            raise ValueError(f"{name_t} must be non-decreasing.")
    if t_seq[-1] <= t_seq[0]:
        raise ValueError(f"{name_t} must span positive duration.")
    return t_seq, r_seq


def _estimate_koff_initial(t_d: Sequence[float], r_d: Sequence[float]) -> float:
    t0 = t_d[0]
    r0 = r_d[0]
    pairs = [(t - t0, y) for t, y in zip(t_d, r_d) if y > 0.0]
    if len(pairs) >= 2 and r0 > 0.0:
        first_t, first_y = pairs[0]
        last_t, last_y = pairs[-1]
        if last_t > first_t and last_y < first_y:
            return max(1e-7, math.log(first_y / last_y) / (last_t - first_t))
    dur = max(1e-6, t_d[-1] - t0)
    return 1.0 / dur


def fit_spr_langmuir(
    assoc_times: Sequence[float],
    assoc_responses: Sequence[float],
    dissoc_times: Sequence[float],
    dissoc_responses: Sequence[float],
    analyte_conc_m: float,
    temperature_celsius: float = 25.0,
) -> SPRKineticsResult:
    """Jointly fit 1:1 Langmuir SPR association and dissociation phases."""
    ta, ra = _validate_time_response_phase("assoc_times", "assoc_responses", assoc_times, assoc_responses)
    td, rd = _validate_time_response_phase("dissoc_times", "dissoc_responses", dissoc_times, dissoc_responses)
    conc_m = _validate_positive_scalar("analyte_conc_m", analyte_conc_m, allow_zero=False)
    t_c, _ = _validate_temperature_c(temperature_celsius)

    ta0 = ta[0]
    td0 = td[0]
    dt_a = [t - ta0 for t in ta]
    dt_d = [t - td0 for t in td]
    t_assoc_end = dt_a[-1]

    koff_est = _estimate_koff_initial(td, rd)
    r_assoc_peak = max(ra)
    r_dissoc_peak = max(rd)
    r_ref = max(1e-6, r_assoc_peak, r_dissoc_peak)

    # Estimate kobs from half-rise in association
    half_r = 0.5 * ra[-1]
    t_half = max(1e-6, 0.25 * t_assoc_end)
    for t_val, y_val in zip(dt_a, ra):
        if t_val > 0.0 and y_val >= half_r:
            t_half = t_val
            break
    kobs_est = max(koff_est * 1.1, math.log(2.0) / t_half)
    kon_est = max(1.0, (kobs_est - koff_est) / conc_m)

    kd_est = koff_est / kon_est
    rmax_est = max(r_ref, r_ref * (conc_m + kd_est) / conc_m)

    # Decide if dissociation starts smoothly from association end vs jump
    smooth_handoff = abs(rd[0] - ra[-1]) <= 0.1 * max(1.0, abs(ra[-1]))
    use_3param = smooth_handoff or (len(ta) + len(td) <= 6)

    log_kon_bounds = (math.log(1e-1), math.log(1e11))
    log_koff_bounds = (math.log(1e-8), math.log(1e2))
    rmax_bounds = (1e-6, max(1.0, r_ref * 50.0))

    y_all = list(ra) + list(rd)
    if use_3param:
        bounds: List[Tuple[float, float]] = [log_kon_bounds, log_koff_bounds, rmax_bounds]

        def _residuals(params: List[float]) -> List[float]:
            kon_v = math.exp(params[0])
            koff_v = math.exp(params[1])
            rmax_v = params[2]
            kobs_v = kon_v * conc_m + koff_v
            req_v = rmax_v * (kon_v * conc_m) / kobs_v
            r_end_v = req_v * (1.0 - math.exp(-min(700.0, kobs_v * t_assoc_end)))
            res_a = [req_v * (1.0 - math.exp(-min(700.0, kobs_v * dt))) - obs for dt, obs in zip(dt_a, ra)]
            res_d = [r_end_v * math.exp(-min(700.0, koff_v * dt)) - obs for dt, obs in zip(dt_d, rd)]
            return res_a + res_d

        starts = [
            [math.log(kon_est), math.log(koff_est), rmax_est],
            [math.log(max(1e2, kon_est * 0.1)), math.log(max(1e-6, koff_est * 2.0)), r_ref * 1.5],
            [math.log(min(1e9, kon_est * 10.0)), math.log(max(1e-6, koff_est * 0.5)), r_ref * 1.2],
        ]
        nm_steps = [0.7, 0.7, max(0.5, 0.1 * rmax_est)]
        num_params = 3
    else:
        rd0_bounds = (1e-6, max(1.0, r_ref * 20.0))
        bounds = [log_kon_bounds, log_koff_bounds, rmax_bounds, rd0_bounds]

        def _residuals(params: List[float]) -> List[float]:
            kon_v = math.exp(params[0])
            koff_v = math.exp(params[1])
            rmax_v = params[2]
            rd0_v = params[3]
            kobs_v = kon_v * conc_m + koff_v
            req_v = rmax_v * (kon_v * conc_m) / kobs_v
            res_a = [req_v * (1.0 - math.exp(-min(700.0, kobs_v * dt))) - obs for dt, obs in zip(dt_a, ra)]
            res_d = [rd0_v * math.exp(-min(700.0, koff_v * dt)) - obs for dt, obs in zip(dt_d, rd)]
            return res_a + res_d

        rd0_init = max(1e-3, rd[0])
        starts = [
            [math.log(kon_est), math.log(koff_est), rmax_est, rd0_init],
            [math.log(max(1e2, kon_est * 0.2)), math.log(max(1e-6, koff_est * 2.0)), r_ref * 1.5, rd0_init],
        ]
        nm_steps = [0.7, 0.7, max(0.5, 0.1 * rmax_est), max(0.5, 0.1 * rd0_init)]
        num_params = 4

    best_p, _, converged, iterations = _fit_multistart(_residuals, starts, bounds, nm_steps)
    kon = math.exp(best_p[0])
    koff = math.exp(best_p[1])
    rmax = best_p[2]
    kobs = kon * conc_m + koff
    r_eq = rmax * (kon * conc_m) / kobs
    if use_3param:
        r_dissoc_0 = r_eq * (1.0 - math.exp(-min(700.0, kobs * t_assoc_end)))
    else:
        r_dissoc_0 = best_p[3]

    preds_a = [r_eq * (1.0 - math.exp(-min(700.0, kobs * dt))) for dt in dt_a]
    preds_d = [r_dissoc_0 * math.exp(-min(700.0, koff * dt)) for dt in dt_d]
    preds_all = preds_a + preds_d
    residuals, _, r_squared, rmse, aic_c = _regression_summary(y_all, preds_all, num_params)

    kd_m = koff / kon
    residence_time_s = 1.0 / koff
    thermo = calculate_binding_thermodynamics(kd_m, temperature_celsius=t_c)

    warnings_list: List[str] = []
    mt_warning = kon > 1.0e7
    if mt_warning:
        warnings_list.append(
            f"Fitted kon={kon:.3e} M^-1 s^-1 > 1e7 M^-1 s^-1; association may be mass-transport limited."
        )

    return SPRKineticsResult(
        kon=kon,
        koff=koff,
        kd_m=kd_m,
        residence_time_s=residence_time_s,
        delta_g_kcal_mol=thermo.delta_g_kcal_mol,
        rmax_apparent=rmax,
        r_eq=r_eq,
        r_dissoc_0=r_dissoc_0,
        analyte_conc_m=conc_m,
        temperature_celsius=t_c,
        mass_transport_warning=mt_warning,
        r_squared=r_squared,
        rmse=rmse,
        aic_c=aic_c,
        residuals=residuals,
        converged=converged,
        iterations=iterations,
        warnings=tuple(warnings_list),
    )


__all__ = [
    "BindingThermodynamicsResult",
    "EquilibriumBindingResult",
    "MorrisonBindingResult",
    "SPRKineticsResult",
    "calculate_binding_thermodynamics",
    "fit_one_site_binding",
    "fit_morrison_tight_binding",
    "fit_spr_langmuir",
]
