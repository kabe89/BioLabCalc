"""Differential Scanning Fluorimetry (DSF / Thermal Shift Assay) smoothing, Boltzmann fitting & Tm comparison."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import List, Optional, Sequence, Tuple

from .binding_kinetics import (
    R_KCAL_MOL_K,
    _fit_multistart,
    _regression_summary,
    _validate_temperature_c,
)
from .dose_response import _solve_linear_system, _validate_finite_sequence, _validate_positive_scalar
from .stats_qc import welch_t_test

SUPPORTED_SG_WINDOWS = (5, 7, 9)


def savitzky_golay_smooth_and_derivative(
    temperatures_c: Sequence[float],
    fluorescence: Sequence[float],
    window_size: int = 7,
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Compute Savitzky-Golay cubic smoothed fluorescence and dF/dT first derivative."""
    if window_size not in SUPPORTED_SG_WINDOWS:
        raise ValueError(f"window_size must be one of {SUPPORTED_SG_WINDOWS} (got {window_size}).")
    temps = _validate_finite_sequence("temperatures_c", temperatures_c, min_len=window_size)
    fluo = _validate_finite_sequence("fluorescence", fluorescence, min_len=window_size)
    if len(temps) != len(fluo):
        raise ValueError(
            f"temperatures_c and fluorescence must have identical length ({len(temps)} != {len(fluo)})."
        )
    for i in range(1, len(temps)):
        if temps[i] <= temps[i - 1]:
            raise ValueError("temperatures_c must be strictly increasing.")

    n = len(temps)
    half = window_size // 2
    degree = min(3, window_size - 1)
    smoothed: List[float] = []
    derivatives: List[float] = []

    for i in range(n):
        start = max(0, i - half)
        end = min(n, start + window_size)
        if end - start < window_size:
            start = max(0, end - window_size)

        t_center = temps[i]
        dx = [temps[k] - t_center for k in range(start, end)]
        y_win = [fluo[k] for k in range(start, end)]

        # Solve normal equations (X^T X) c = X^T y for polynomial sum_p c_p * dx^p
        cols = degree + 1
        xtx = [[0.0] * cols for _ in range(cols)]
        xty = [0.0] * cols
        for x_val, y_val in zip(dx, y_win):
            powers = [1.0]
            for _ in range(1, 2 * degree + 1):
                powers.append(powers[-1] * x_val)
            for r in range(cols):
                xty[r] += powers[r] * y_val
                for c_idx in range(cols):
                    xtx[r][c_idx] += powers[r + c_idx]

        coeffs = _solve_linear_system(xtx, xty)
        if coeffs is None:
            smoothed.append(fluo[i])
            if 0 < i < n - 1:
                derivatives.append((fluo[i + 1] - fluo[i - 1]) / (temps[i + 1] - temps[i - 1]))
            elif i == 0:
                derivatives.append((fluo[1] - fluo[0]) / (temps[1] - temps[0]))
            else:
                derivatives.append((fluo[-1] - fluo[-2]) / (temps[-1] - temps[-2]))
        else:
            smoothed.append(coeffs[0])
            derivatives.append(coeffs[1])

    return tuple(smoothed), tuple(derivatives)


def _eval_boltzmann(temp_c: float, bottom: float, top: float, tm_c: float, slope_a: float) -> float:
    exponent = (tm_c - temp_c) / slope_a
    if exponent > 700.0:
        return bottom
    if exponent < -700.0:
        return top
    return bottom + (top - bottom) / (1.0 + math.exp(exponent))


@dataclass(frozen=True)
class ThermalShiftResult:
    """Immutable DSF / Thermofluor melt curve analysis result."""

    tm_derivative_c: float
    tm_boltzmann_c: float
    bottom_fluorescence: float
    top_fluorescence: float
    slope_a: float
    van_t_hoff_dh_kcal: float
    high_initial_baseline_warning: bool
    r_squared: float
    rmse: float
    aic_c: float
    temperatures_fitted_c: Tuple[float, ...]
    smoothed_fluorescence: Tuple[float, ...]
    df_dt: Tuple[float, ...]
    residuals: Tuple[float, ...]
    converged: bool
    iterations: int
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "temperatures_fitted_c", tuple(float(v) for v in self.temperatures_fitted_c)
        )
        object.__setattr__(
            self, "smoothed_fluorescence", tuple(float(v) for v in self.smoothed_fluorescence)
        )
        object.__setattr__(self, "df_dt", tuple(float(v) for v in self.df_dt))
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def predict(self, temperature_c: float) -> float:
        t_c, _ = _validate_temperature_c(temperature_c)
        return _eval_boltzmann(
            t_c, self.bottom_fluorescence, self.top_fluorescence, self.tm_boltzmann_c, self.slope_a
        )

    def _repr_html_(self) -> str:
        warn_txt = " | <strong>High Initial Baseline Warning</strong>" if self.high_initial_baseline_warning else ""
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Thermal Shift Assay (DSF)</h4>"
            f"<p><strong>Tm (dF/dT):</strong> {html.escape(f'{self.tm_derivative_c:.2f}')} &deg;C | "
            f"<strong>Tm (Boltzmann):</strong> {html.escape(f'{self.tm_boltzmann_c:.2f}')} &deg;C | "
            f"<strong>Slope a:</strong> {html.escape(f'{self.slope_a:.3f}')} | "
            f"<strong>&Delta;H<sub>vH</sub>:</strong> {html.escape(f'{self.van_t_hoff_dh_kcal:.1f}')} kcal/mol | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')}"
            f"{warn_txt}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class ThermalShiftComparisonResult:
    """Immutable apo vs. ligand Delta-Tm statistical comparison."""

    apo_mean_c: float
    ligand_mean_c: float
    apo_sd_c: float
    ligand_sd_c: float
    delta_tm_c: float
    welch_t_stat: float
    welch_p_value: float
    ci95_delta_tm: Tuple[float, float]
    cohens_d: float
    significant_at_05: bool
    stabilized: bool
    destabilized: bool

    def __post_init__(self) -> None:
        if len(self.ci95_delta_tm) != 2:
            raise ValueError("ci95_delta_tm must have length 2.")
        object.__setattr__(
            self,
            "ci95_delta_tm",
            (float(self.ci95_delta_tm[0]), float(self.ci95_delta_tm[1])),
        )

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Thermal Shift &Delta;Tm Comparison</h4>"
            f"<p><strong>Apo Tm:</strong> {html.escape(f'{self.apo_mean_c:.2f}')} &plusmn; "
            f"{html.escape(f'{self.apo_sd_c:.2f}')} &deg;C | "
            f"<strong>Ligand Tm:</strong> {html.escape(f'{self.ligand_mean_c:.2f}')} &plusmn; "
            f"{html.escape(f'{self.ligand_sd_c:.2f}')} &deg;C | "
            f"<strong>&Delta;Tm:</strong> {html.escape(f'{self.delta_tm_c:+.2f}')} &deg;C "
            f"(p = {html.escape(f'{self.welch_p_value:.4g}')})</p>"
            "</div>"
        )


def _refine_derivative_peak(temps: Sequence[float], df_dt: Sequence[float]) -> Tuple[int, float]:
    n = len(temps)
    search_indices = range(1, n - 1) if n >= 5 else range(n)
    best_idx = max(search_indices, key=lambda idx: df_dt[idx])
    if 0 < best_idx < n - 1:
        x1, x2, x3 = temps[best_idx - 1], temps[best_idx], temps[best_idx + 1]
        y1, y2, y3 = df_dt[best_idx - 1], df_dt[best_idx], df_dt[best_idx + 1]
        denom = (x1 - x2) * (x1 - x3) * (x2 - x3)
        if abs(denom) > 1e-18:
            a_coef = (x3 * (y2 - y1) + x2 * (y1 - y3) + x1 * (y3 - y2)) / denom
            b_coef = (x3 * x3 * (y1 - y2) + x2 * x2 * (y3 - y1) + x1 * x1 * (y2 - y3)) / denom
            if a_coef < -1e-15:
                vertex_x = -b_coef / (2.0 * a_coef)
                if x1 <= vertex_x <= x3:
                    return best_idx, vertex_x
    return best_idx, temps[best_idx]


def analyze_thermal_shift(
    temperatures_c: Sequence[float],
    fluorescence: Sequence[float],
    trim_post_peak: bool = True,
    window_size: int = 7,
) -> ThermalShiftResult:
    """Analyze a DSF melt curve via Savitzky-Golay dF/dT and Boltzmann sigmoid fitting."""
    if window_size not in SUPPORTED_SG_WINDOWS:
        raise ValueError(f"window_size must be one of {SUPPORTED_SG_WINDOWS} (got {window_size}).")
    raw_t = _validate_finite_sequence("temperatures_c", temperatures_c, min_len=window_size)
    raw_f = _validate_finite_sequence("fluorescence", fluorescence, min_len=window_size)
    if len(raw_t) != len(raw_f):
        raise ValueError(
            f"temperatures_c and fluorescence must have identical length ({len(raw_t)} != {len(raw_f)})."
        )

    pairs = sorted(zip(raw_t, raw_f), key=lambda pair: pair[0])
    temps = tuple(p[0] for p in pairs)
    fluo = tuple(p[1] for p in pairs)
    for i in range(1, len(temps)):
        if temps[i] <= temps[i - 1]:
            raise ValueError(f"Duplicate temperature found in temperatures_c: {temps[i]}.")
    for t_val in temps:
        _validate_temperature_c(t_val)

    smoothed, df_dt = savitzky_golay_smooth_and_derivative(temps, fluo, window_size=window_size)
    peak_deriv_idx, tm_deriv = _refine_derivative_peak(temps, df_dt)

    if trim_post_peak:
        post_candidates = range(peak_deriv_idx, len(smoothed))
        peak_fluo_idx = max(post_candidates, key=lambda idx: smoothed[idx])
        fit_end = max(peak_fluo_idx + 1, min(len(temps), max(5, peak_deriv_idx + 3)))
        t_fit = temps[:fit_end]
        f_fit = fluo[:fit_end]
    else:
        t_fit = temps
        f_fit = fluo

    n_fit = len(t_fit)
    f_min = min(f_fit)
    f_max = max(f_fit)
    f_span = max(1e-6, f_max - f_min)

    t_min = t_fit[0]
    t_max = t_fit[-1]
    t_span = max(1.0, t_max - t_min)

    bounds: List[Tuple[float, float]] = [
        (f_min - f_span, f_max + f_span),
        (f_min - f_span, f_max + 2.0 * f_span),
        (t_min - 0.25 * t_span, t_max + 0.25 * t_span),
        (0.05, max(20.0, t_span)),
    ]

    def _residuals(params: List[float]) -> List[float]:
        b_v, top_v, tm_v, a_v = params
        return [_eval_boltzmann(t_fit[i], b_v, top_v, tm_v, a_v) - f_fit[i] for i in range(n_fit)]

    starts = [
        [f_min, f_max, tm_deriv, 1.5],
        [f_min, f_max, tm_deriv, 3.0],
        [f_fit[0], f_max, tm_deriv, 1.0],
        [f_min, f_max, 0.5 * (t_min + t_max), 2.5],
    ]
    nm_steps = [0.05 * f_span, 0.05 * f_span, 1.0, 0.5]
    best_p, _, converged, iterations = _fit_multistart(_residuals, starts, bounds, nm_steps)
    bottom_f, top_f, tm_boltz, slope_a = best_p

    preds = [_eval_boltzmann(t_fit[i], bottom_f, top_f, tm_boltz, slope_a) for i in range(n_fit)]
    residuals, _, r_squared, rmse, aic_c = _regression_summary(f_fit, preds, 4)

    _, tm_kelvin = _validate_temperature_c(tm_boltz)
    van_t_hoff_dh_kcal = R_KCAL_MOL_K * (tm_kelvin * tm_kelvin) / slope_a

    init_count = min(3, max(1, n_fit // 6))
    f_init_mean = sum(f_fit[:init_count]) / init_count
    high_init_warn = False
    if f_max > 0.0 and f_init_mean >= 0.5 * f_max:
        high_init_warn = True
    elif top_f > bottom_f and (f_init_mean - bottom_f) >= 0.35 * (top_f - bottom_f):
        high_init_warn = True

    warnings_list: List[str] = []
    if high_init_warn:
        warnings_list.append(
            "High initial baseline fluorescence detected; protein may be partially unfolded, "
            "aggregated, or dye concentration excessive."
        )
    if df_dt[peak_deriv_idx] <= 0.0:
        warnings_list.append("No positive melting dF/dT transition peak detected.")

    return ThermalShiftResult(
        tm_derivative_c=tm_deriv,
        tm_boltzmann_c=tm_boltz,
        bottom_fluorescence=bottom_f,
        top_fluorescence=top_f,
        slope_a=slope_a,
        van_t_hoff_dh_kcal=van_t_hoff_dh_kcal,
        high_initial_baseline_warning=high_init_warn,
        r_squared=r_squared,
        rmse=rmse,
        aic_c=aic_c,
        temperatures_fitted_c=t_fit,
        smoothed_fluorescence=smoothed,
        df_dt=df_dt,
        residuals=residuals,
        converged=converged,
        iterations=iterations,
        warnings=tuple(warnings_list),
    )


def compare_thermal_shifts(
    apo_tms: Sequence[float],
    ligand_tms: Sequence[float],
) -> ThermalShiftComparisonResult:
    """Compare replicate apo vs. ligand-bound Tm values via Welch's t-test."""
    apo_vals = _validate_finite_sequence("apo_tms", apo_tms, min_len=2)
    lig_vals = _validate_finite_sequence("ligand_tms", ligand_tms, min_len=2)
    for idx, val in enumerate(apo_vals):
        _validate_temperature_c(val)
    for idx, val in enumerate(lig_vals):
        _validate_temperature_c(val)

    wt = welch_t_test(lig_vals, apo_vals, alpha=0.05)
    delta_tm = wt.mean_a - wt.mean_b  # ligand_mean - apo_mean
    sig = wt.significant
    return ThermalShiftComparisonResult(
        apo_mean_c=wt.mean_b,
        ligand_mean_c=wt.mean_a,
        apo_sd_c=wt.sd_b,
        ligand_sd_c=wt.sd_a,
        delta_tm_c=delta_tm,
        welch_t_stat=wt.t_statistic,
        welch_p_value=wt.p_value,
        ci95_delta_tm=wt.ci95_diff,
        cohens_d=wt.cohens_d,
        significant_at_05=sig,
        stabilized=sig and delta_tm > 0.0,
        destabilized=sig and delta_tm < 0.0,
    )


__all__ = [
    "SUPPORTED_SG_WINDOWS",
    "ThermalShiftResult",
    "ThermalShiftComparisonResult",
    "savitzky_golay_smooth_and_derivative",
    "analyze_thermal_shift",
    "compare_thermal_shifts",
]
