"""Enzyme kinetics (Michaelis-Menten, substrate/reversible inhibition, Cheng-Prusoff, v0)."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import List, Optional, Sequence, Tuple

from .dose_response import _nelder_mead, _run_lm, _validate_finite_sequence, _validate_positive_scalar


@dataclass(frozen=True)
class MichaelisMentenResult:
    """Immutable Michaelis-Menten nonlinear regression result."""

    vmax: float
    km: float
    kcat: Optional[float]
    catalytic_efficiency: Optional[float]
    r_squared: float
    rmse: float
    aic_c: float
    residuals: Tuple[float, ...]
    converged: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))

    def predict(self, substrate_conc: float) -> float:
        s = _validate_positive_scalar("substrate_conc", substrate_conc, allow_zero=True)
        return (self.vmax * s) / (self.km + s)

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Michaelis-Menten Kinetics</h4>"
            f"<p><strong>Vmax:</strong> {html.escape(f'{self.vmax:.5g}')} | "
            f"<strong>Km:</strong> {html.escape(f'{self.km:.5g}')} | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class SubstrateInhibitionResult:
    """Immutable Haldane substrate inhibition fit result."""

    vmax: float
    km: float
    ksi: float
    s_peak: float
    v_max_apparent: float
    r_squared: float
    rmse: float
    aic_c: float
    residuals: Tuple[float, ...]
    converged: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Substrate Inhibition Kinetics</h4>"
            f"<p><strong>Vmax:</strong> {html.escape(f'{self.vmax:.5g}')} | "
            f"<strong>Km:</strong> {html.escape(f'{self.km:.5g}')} | "
            f"<strong>Ksi:</strong> {html.escape(f'{self.ksi:.5g}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class InhibitionModelScore:
    """AICc score summary for a candidate reversible inhibition mechanism."""

    mechanism: str
    vmax: float
    km: float
    ki: float
    ki_prime: Optional[float]
    alpha: Optional[float]
    r_squared: float
    rmse: float
    aic_c: float


@dataclass(frozen=True)
class EnzymeInhibitionResult:
    """Immutable global multi-model reversible enzyme inhibition comparison."""

    best_mechanism: str
    vmax: float
    km: float
    ki: float
    ki_prime: Optional[float]
    alpha: Optional[float]
    r_squared: float
    aic_c: float
    model_scores: Tuple[InhibitionModelScore, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_scores", tuple(self.model_scores))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Reversible Inhibition Fit ({html.escape(self.best_mechanism)})</h4>"
            f"<p><strong>Vmax:</strong> {html.escape(f'{self.vmax:.5g}')} | "
            f"<strong>Km:</strong> {html.escape(f'{self.km:.5g}')} | "
            f"<strong>Ki:</strong> {html.escape(f'{self.ki:.5g}')} | "
            f"<strong>AICc:</strong> {html.escape(f'{self.aic_c:.3f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class ChengPrusoffResult:
    """Immutable Cheng-Prusoff Ki estimate with tight-binding audit."""

    ic50: float
    substrate_conc: float
    km: float
    ki: float
    enzyme_conc: Optional[float]
    e_to_ki_ratio: Optional[float]
    tight_binding_warning: bool
    morrison_recommended: bool

    def _repr_html_(self) -> str:
        warn_str = "Morrison Recommended" if self.tight_binding_warning else "Standard Regime"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Cheng-Prusoff K<sub>i</sub></h4>"
            f"<p><strong>Ki:</strong> {html.escape(f'{self.ki:.5g}')} "
            f"({html.escape(warn_str)})</p>"
            "</div>"
        )


@dataclass(frozen=True)
class InitialVelocityResult:
    """Immutable initial velocity linear slope calculation."""

    initial_velocity: float
    intercept: float
    r_squared: float
    window_size: int
    unit: str


def _compute_aicc(n: int, sse: float, k_params: int) -> float:
    sse_safe = max(sse, 1e-18)
    aic = n * math.log(sse_safe / n) + 2.0 * k_params
    if n > k_params + 1:
        return aic + (2.0 * k_params * (k_params + 1)) / (n - k_params - 1)
    return aic + 2.0 * k_params * (k_params + 1)


def fit_michaelis_menten(
    substrate_concs: Sequence[float],
    velocities: Sequence[float],
    enzyme_conc: Optional[float] = None,
) -> MichaelisMentenResult:
    """Fit v = Vmax * [S] / (Km + [S]) in pure Python via LM + Nelder-Mead fallback."""
    s_vals = _validate_finite_sequence("substrate_concs", substrate_concs, min_len=3)
    v_vals = _validate_finite_sequence("velocities", velocities, min_len=3)
    if len(s_vals) != len(v_vals):
        raise ValueError("substrate_concs and velocities must have identical length.")
    for i, s in enumerate(s_vals):
        if s < 0.0:
            raise ValueError(f"substrate_concs[{i}] must be >= 0 (got {s}).")
    if all(s == 0.0 for s in s_vals):
        raise ValueError("At least one substrate concentration must be > 0.")
    enz = _validate_positive_scalar("enzyme_conc", enzyme_conc) if enzyme_conc is not None else None

    v_max_obs = max(max(v_vals), 1e-6)
    pos_s = [s for s in s_vals if s > 0.0]
    med_s = sorted(pos_s)[len(pos_s) // 2]
    vmax0 = v_max_obs * 1.15
    km0 = med_s
    bounds = [
        (math.log(max(1e-9, v_max_obs * 0.1)), math.log(v_max_obs * 100.0)),
        (math.log(min(pos_s)) - 6.0, math.log(max(pos_s)) + 6.0),
    ]

    def _res(p: List[float]) -> List[float]:
        vmax, km = math.exp(p[0]), math.exp(p[1])
        return [(vmax * s_vals[i]) / (km + s_vals[i]) - v_vals[i] for i in range(len(s_vals))]

    def _sse(p: List[float]) -> float:
        r = _res(p)
        return sum(x * x for x in r)

    p_best, sse_best, conv, _, _ = _run_lm(_res, [math.log(vmax0), math.log(km0)], bounds)
    if not conv or sse_best > 1e-6:
        p_nm, sse_nm, _ = _nelder_mead(_sse, p_best, [0.3, 0.5], bounds)
        if sse_nm < sse_best:
            p_best, sse_best, conv = p_nm, sse_nm, True

    vmax = math.exp(p_best[0])
    km = math.exp(p_best[1])
    resids = tuple(_res(p_best))
    n = len(s_vals)
    v_mean = sum(v_vals) / n
    sst = sum((y - v_mean) ** 2 for y in v_vals)
    r2 = 1.0 - (sse_best / sst) if sst > 1e-18 else 1.0
    rmse = math.sqrt(sse_best / n)
    kcat = (vmax / enz) if enz is not None else None
    cat_eff = (kcat / km) if kcat is not None else None

    return MichaelisMentenResult(
        vmax=vmax,
        km=km,
        kcat=kcat,
        catalytic_efficiency=cat_eff,
        r_squared=r2,
        rmse=rmse,
        aic_c=_compute_aicc(n, sse_best, 2),
        residuals=resids,
        converged=bool(conv),
    )


def fit_substrate_inhibition(
    substrate_concs: Sequence[float],
    velocities: Sequence[float],
) -> SubstrateInhibitionResult:
    """Fit Haldane substrate inhibition: v = Vmax * [S] / (Km + [S] * (1 + [S] / Ksi))."""
    s_vals = _validate_finite_sequence("substrate_concs", substrate_concs, min_len=4)
    v_vals = _validate_finite_sequence("velocities", velocities, min_len=4)
    if len(s_vals) != len(v_vals):
        raise ValueError("substrate_concs and velocities must have identical length.")
    for i, s in enumerate(s_vals):
        if s < 0.0:
            raise ValueError(f"substrate_concs[{i}] must be >= 0 (got {s}).")
    pos_s = [s for s in s_vals if s > 0.0]
    if not pos_s:
        raise ValueError("At least one substrate concentration must be > 0.")

    peak_idx = max(range(len(v_vals)), key=lambda i: v_vals[i])
    s_peak_est = max(s_vals[peak_idx], min(pos_s))
    v_peak = max(v_vals[peak_idx], 1e-6)
    bounds = [
        (math.log(max(1e-9, v_peak * 0.5)), math.log(v_peak * 200.0)),
        (math.log(min(pos_s)) - 6.0, math.log(max(pos_s)) + 6.0),
        (math.log(min(pos_s)) - 4.0, math.log(max(pos_s)) + 8.0),
    ]

    def _res(p: List[float]) -> List[float]:
        vmax, km, ksi = math.exp(p[0]), math.exp(p[1]), math.exp(p[2])
        return [
            (vmax * s_vals[i]) / (km + s_vals[i] * (1.0 + s_vals[i] / ksi)) - v_vals[i]
            for i in range(len(s_vals))
        ]

    def _sse(p: List[float]) -> float:
        r = _res(p)
        return sum(x * x for x in r)

    candidates = []
    for mult in (1.5, 3.0):
        x0 = [math.log(v_peak * mult), math.log(s_peak_est * 0.4), math.log(s_peak_est * 2.5)]
        p_lm, sse_lm, conv, _, _ = _run_lm(_res, x0, bounds)
        candidates.append((sse_lm, p_lm, conv))
    candidates.sort(key=lambda item: item[0])
    sse_best, p_best, conv = candidates[0]
    if not conv or sse_best > 1e-6:
        p_nm, sse_nm, _ = _nelder_mead(_sse, p_best, [0.3, 0.4, 0.4], bounds, max_iter=800)
        if sse_nm < sse_best:
            p_pol, sse_pol, conv_pol, _, _ = _run_lm(_res, p_nm, bounds)
            p_best, sse_best, conv = (p_pol, sse_pol, conv_pol) if sse_pol <= sse_nm else (p_nm, sse_nm, True)

    vmax, km, ksi = math.exp(p_best[0]), math.exp(p_best[1]), math.exp(p_best[2])
    s_peak = math.sqrt(km * ksi)
    v_app = (vmax * s_peak) / (km + s_peak * (1.0 + s_peak / ksi))
    resids = tuple(_res(p_best))
    n = len(s_vals)
    sst = sum((y - sum(v_vals) / n) ** 2 for y in v_vals)
    r2 = 1.0 - (sse_best / sst) if sst > 1e-18 else 1.0
    return SubstrateInhibitionResult(
        vmax=vmax,
        km=km,
        ksi=ksi,
        s_peak=s_peak,
        v_max_apparent=v_app,
        r_squared=r2,
        rmse=math.sqrt(sse_best / n),
        aic_c=_compute_aicc(n, sse_best, 3),
        residuals=resids,
        converged=bool(conv),
    )


def fit_enzyme_inhibition(
    substrate_concs: Sequence[float],
    inhibitor_concs: Sequence[float],
    velocities: Sequence[float],
) -> EnzymeInhibitionResult:
    """Globally fit and rank competitive, uncompetitive, non-competitive, and mixed inhibition by AICc."""
    s_vals = _validate_finite_sequence("substrate_concs", substrate_concs, min_len=6)
    i_vals = _validate_finite_sequence("inhibitor_concs", inhibitor_concs, min_len=6)
    v_vals = _validate_finite_sequence("velocities", velocities, min_len=6)
    if not (len(s_vals) == len(i_vals) == len(v_vals)):
        raise ValueError("substrate_concs, inhibitor_concs, and velocities must have identical length.")
    for idx in range(len(s_vals)):
        if s_vals[idx] < 0.0:
            raise ValueError(f"substrate_concs[{idx}] must be >= 0.")
        if i_vals[idx] < 0.0:
            raise ValueError(f"inhibitor_concs[{idx}] must be >= 0.")

    pos_s = [s for s in s_vals if s > 0.0]
    pos_i = [inh for inh in i_vals if inh > 0.0]
    if not pos_s or not pos_i:
        raise ValueError("Inhibition fit requires at least one positive substrate and inhibitor concentration.")

    n = len(s_vals)
    v_max_obs = max(max(v_vals), 1e-6)
    med_s = sorted(pos_s)[len(pos_s) // 2]
    med_i = sorted(pos_i)[len(pos_i) // 2]
    y_mean = sum(v_vals) / n
    sst = sum((y - y_mean) ** 2 for y in v_vals)

    b_vmax = (math.log(max(1e-9, v_max_obs * 0.2)), math.log(v_max_obs * 50.0))
    b_km = (math.log(min(pos_s)) - 6.0, math.log(max(pos_s)) + 6.0)
    b_ki = (math.log(min(pos_i)) - 6.0, math.log(max(pos_i)) + 6.0)
    b_alpha = (math.log(0.05), math.log(20.0))

    scores: List[InhibitionModelScore] = []
    for mech in ("competitive", "uncompetitive", "non_competitive", "mixed"):
        bounds = [b_vmax, b_km, b_ki] + ([b_alpha] if mech == "mixed" else [])

        def _pred(p: List[float], idx: int, m: str = mech) -> float:
            vm = math.exp(p[0])
            km = math.exp(p[1])
            ki = math.exp(p[2])
            s = s_vals[idx]
            inh = i_vals[idx]
            if m == "competitive":
                return (vm * s) / (km * (1.0 + inh / ki) + s)
            if m == "uncompetitive":
                return (vm * s) / (km + s * (1.0 + inh / ki))
            if m == "non_competitive":
                return (vm * s) / ((km + s) * (1.0 + inh / ki))
            alpha = math.exp(p[3])
            return (vm * s) / (km * (1.0 + inh / ki) + s * (1.0 + inh / (alpha * ki)))

        def _res(p: List[float], m: str = mech) -> List[float]:
            return [_pred(p, k, m) - v_vals[k] for k in range(n)]

        def _sse(p: List[float], m: str = mech) -> float:
            return sum(v * v for v in _res(p, m))

        x0 = [math.log(v_max_obs * 1.15), math.log(med_s), math.log(med_i)] + (
            [math.log(2.0)] if mech == "mixed" else []
        )
        p_best, sse_best, conv, _, _ = _run_lm(_res, x0, bounds)
        if not conv or sse_best > 1e-6:
            steps = [0.3, 0.4, 0.4] + ([0.4] if mech == "mixed" else [])
            p_nm, sse_nm, _ = _nelder_mead(_sse, p_best, steps, bounds, max_iter=800)
            if sse_nm < sse_best:
                p_pol, sse_pol, _, _, _ = _run_lm(_res, p_nm, bounds)
                p_best, sse_best = (p_pol, sse_pol) if sse_pol <= sse_nm else (p_nm, sse_nm)

        vmax = math.exp(p_best[0])
        km = math.exp(p_best[1])
        ki = math.exp(p_best[2])
        alpha_val = math.exp(p_best[3]) if mech == "mixed" else None
        kip_val = (ki * alpha_val) if alpha_val is not None else None
        k_params = 4 if mech == "mixed" else 3
        r2 = 1.0 - (sse_best / sst) if sst > 1e-18 else 1.0
        scores.append(
            InhibitionModelScore(
                mechanism=mech,
                vmax=vmax,
                km=km,
                ki=ki,
                ki_prime=kip_val,
                alpha=alpha_val,
                r_squared=r2,
                rmse=math.sqrt(sse_best / n),
                aic_c=_compute_aicc(n, sse_best, k_params),
            )
        )

    scores.sort(key=lambda s: s.aic_c)
    winner = scores[0]
    return EnzymeInhibitionResult(
        best_mechanism=winner.mechanism,
        vmax=winner.vmax,
        km=winner.km,
        ki=winner.ki,
        ki_prime=winner.ki_prime,
        alpha=winner.alpha,
        r_squared=winner.r_squared,
        aic_c=winner.aic_c,
        model_scores=tuple(scores),
    )


def cheng_prusoff_ki(
    ic50: float,
    substrate_conc: float,
    km: float,
    enzyme_conc: Optional[float] = None,
) -> ChengPrusoffResult:
    """Convert IC50 to competitive Ki via Cheng-Prusoff (1973) with tight-binding audit."""
    ic50_val = _validate_positive_scalar("ic50", ic50, allow_zero=False)
    s_val = _validate_positive_scalar("substrate_conc", substrate_conc, allow_zero=True)
    km_val = _validate_positive_scalar("km", km, allow_zero=False)
    ki = ic50_val / (1.0 + s_val / km_val)

    e_val = _validate_positive_scalar("enzyme_conc", enzyme_conc, allow_zero=True) if enzyme_conc is not None else None
    ratio = (e_val / ki) if e_val is not None else None
    tight = (ratio > 0.1) if ratio is not None else False
    return ChengPrusoffResult(
        ic50=ic50_val,
        substrate_conc=s_val,
        km=km_val,
        ki=ki,
        enzyme_conc=e_val,
        e_to_ki_ratio=ratio,
        tight_binding_warning=tight,
        morrison_recommended=tight,
    )


def compute_initial_velocity(
    times: Sequence[float],
    signals: Sequence[float],
    pathlength_cm: float = 1.0,
    extinction_coeff: Optional[float] = None,
    window_points: Optional[int] = None,
) -> InitialVelocityResult:
    """Estimate initial enzyme velocity v0 = d[P]/dt over linear progression window."""
    t_vals = _validate_finite_sequence("times", times, min_len=3)
    y_vals = _validate_finite_sequence("signals", signals, min_len=3)
    if len(t_vals) != len(y_vals):
        raise ValueError("times and signals must have identical length.")
    for idx in range(1, len(t_vals)):
        if t_vals[idx] <= t_vals[idx - 1]:
            raise ValueError("times must be strictly increasing.")

    path_cm = _validate_positive_scalar("pathlength_cm", pathlength_cm, allow_zero=False)
    if extinction_coeff is not None:
        eps = _validate_positive_scalar("extinction_coeff", extinction_coeff, allow_zero=False)
        conv_y = tuple(y / (eps * path_cm) for y in y_vals)
        unit = "conc/time"
    else:
        conv_y = y_vals
        unit = "signal/time"

    if window_points is not None:
        if window_points < 3 or window_points > len(t_vals):
            raise ValueError(f"window_points must be between 3 and {len(t_vals)}.")
        k_win = int(window_points)
    else:
        k_win = len(t_vals)
        # Prefer longest initial prefix maintaining high linearity (R^2 >= 0.98)
        for cand in range(len(t_vals), 2, -1):
            tx = t_vals[:cand]
            yx = conv_y[:cand]
            mx = sum(tx) / cand
            my = sum(yx) / cand
            sxx = sum((x - mx) ** 2 for x in tx)
            sxy = sum((x - mx) * (y - my) for x, y in zip(tx, yx))
            syy = sum((y - my) ** 2 for y in yx)
            slope_c = sxy / sxx
            inter_c = my - slope_c * mx
            sse_c = sum((y - (slope_c * x + inter_c)) ** 2 for x, y in zip(tx, yx))
            r2_c = 1.0 - (sse_c / syy) if syy > 1e-18 else 1.0
            if r2_c >= 0.99:
                k_win = cand
                break

    tx = t_vals[:k_win]
    yx = conv_y[:k_win]
    mx = sum(tx) / k_win
    my = sum(yx) / k_win
    sxx = sum((x - mx) ** 2 for x in tx)
    sxy = sum((x - mx) * (y - my) for x, y in zip(tx, yx))
    syy = sum((y - my) ** 2 for y in yx)
    slope = sxy / sxx
    intercept = my - slope * mx
    sse = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(tx, yx))
    r2 = 1.0 - (sse / syy) if syy > 1e-18 else 1.0

    return InitialVelocityResult(
        initial_velocity=slope,
        intercept=intercept,
        r_squared=r2,
        window_size=k_win,
        unit=unit,
    )


__all__ = [
    "MichaelisMentenResult",
    "SubstrateInhibitionResult",
    "InhibitionModelScore",
    "EnzymeInhibitionResult",
    "ChengPrusoffResult",
    "InitialVelocityResult",
    "fit_michaelis_menten",
    "fit_substrate_inhibition",
    "fit_enzyme_inhibition",
    "cheng_prusoff_ki",
    "compute_initial_velocity",
]
