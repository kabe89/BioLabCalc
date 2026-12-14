"""Dose-response curve fitting (4PL/5PL), ELISA standard interpolation, and cell viability."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Callable, List, Optional, Sequence, Tuple


def _validate_finite_sequence(name: str, values: Sequence[float], min_len: int = 1) -> Tuple[float, ...]:
    if values is None:
        raise ValueError(f"{name} must not be None.")
    out: List[float] = []
    for idx, val in enumerate(values):
        if isinstance(val, bool):
            raise ValueError(f"{name}[{idx}] must be numeric, not bool.")
        try:
            fval = float(val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name}[{idx}] is not numeric: {val!r}") from exc
        if not math.isfinite(fval):
            raise ValueError(f"{name}[{idx}] must be finite (got {fval!r}).")
        out.append(fval)
    if len(out) < min_len:
        raise ValueError(f"{name} requires at least {min_len} values (got {len(out)}).")
    return tuple(out)


def _validate_positive_scalar(name: str, value: float, allow_zero: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, not bool.")
    try:
        fval = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} is not numeric: {value!r}") from exc
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite (got {fval!r}).")
    if allow_zero:
        if fval < 0.0:
            raise ValueError(f"{name} must be >= 0 (got {fval}).")
    else:
        if fval <= 0.0:
            raise ValueError(f"{name} must be > 0 (got {fval}).")
    return fval


def _t_critical_95(df: int) -> float:
    """Approximate two-tailed 95% Student's t critical value for df >= 1."""
    if df <= 0:
        return 1.959963984540054
    table = {
        1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706,
        6: 2.4469, 7: 2.3646, 8: 2.3060, 9: 2.2622, 10: 2.2281,
        12: 2.1788, 15: 2.1314, 20: 2.0860, 25: 2.0595, 30: 2.0423,
    }
    if df in table:
        return table[df]
    z = 1.959963984540054
    z3 = z * z * z
    z5 = z3 * z * z
    return z + (z3 + z) / (4.0 * df) + (5.0 * z5 + 16.0 * z3 + 3.0 * z) / (96.0 * df * df)


def _solve_linear_system(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    """Solve Ax = b in pure Python using Gauss-Jordan elimination with partial pivoting."""
    n = len(b)
    if n == 0:
        return []
    aug = [list(map(float, a[i])) + [float(b[i])] for i in range(n)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-14:
            return None
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        pivot = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor != 0.0:
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _invert_symmetric(mat: List[List[float]]) -> Optional[List[List[float]]]:
    n = len(mat)
    inv: List[List[float]] = []
    for i in range(n):
        rhs = [1.0 if j == i else 0.0 for j in range(n)]
        col = _solve_linear_system(mat, rhs)
        if col is None:
            return None
        inv.append(col)
    return [[inv[j][i] for j in range(n)] for i in range(n)]


def _eval_5pl_scalar(
    x: float, bottom: float, top: float, c: float, hill_slope: float, asymmetry_g: float
) -> float:
    """Evaluate 5PL model: bottom + (top - bottom) / (1 + (x / c)^hill_slope)^asymmetry_g."""
    if x <= 0.0:
        return top if hill_slope >= 0.0 else bottom
    log_ratio = hill_slope * (math.log(x) - math.log(c))
    eff = log_ratio * asymmetry_g
    if log_ratio > 40.0 or eff > 700.0:
        if eff >= 700.0:
            return bottom
        return bottom + (top - bottom) / math.exp(eff)
    if log_ratio < -40.0:
        return top
    base_log = asymmetry_g * math.log(1.0 + math.exp(log_ratio))
    if base_log >= 700.0:
        return bottom
    return bottom + (top - bottom) / math.exp(base_log)


@dataclass(frozen=True)
class DoseResponseFitResult:
    """Immutable 4PL or 5PL nonlinear regression fit summary."""

    model: str
    bottom: float
    top: float
    ic50_or_ec50: float
    hill_slope: float
    asymmetry_g: float
    inflection_c: float
    r_squared: float
    rmse: float
    aic_c: float
    ci95_ic50: Tuple[float, float]
    residuals: Tuple[float, ...]
    converged: bool
    iterations: int
    concentrations: Tuple[float, ...] = ()
    responses: Tuple[float, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "residuals", tuple(float(v) for v in self.residuals))
        object.__setattr__(self, "concentrations", tuple(float(v) for v in self.concentrations))
        object.__setattr__(self, "responses", tuple(float(v) for v in self.responses))
        if len(self.ci95_ic50) != 2:
            raise ValueError("ci95_ic50 must contain exactly two bounds (low, high).")
        object.__setattr__(self, "ci95_ic50", (float(self.ci95_ic50[0]), float(self.ci95_ic50[1])))

    def predict(self, concentration: float) -> float:
        x = _validate_positive_scalar("concentration", concentration, allow_zero=True)
        return _eval_5pl_scalar(
            x, self.bottom, self.top, self.inflection_c, self.hill_slope, self.asymmetry_g
        )

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>{html.escape(self.model)} Dose-Response Fit</h4>"
            f"<p><strong>IC50/EC50:</strong> {html.escape(f'{self.ic50_or_ec50:.6g}')} "
            f"(95% CI: {html.escape(f'{self.ci95_ic50[0]:.6g}')} - {html.escape(f'{self.ci95_ic50[1]:.6g}')})</p>"
            f"<p><strong>Hill Slope:</strong> {html.escape(f'{self.hill_slope:.4f}')} | "
            f"<strong>g:</strong> {html.escape(f'{self.asymmetry_g:.4f}')} | "
            f"<strong>R&sup2;:</strong> {html.escape(f'{self.r_squared:.5f}')} | "
            f"<strong>AICc:</strong> {html.escape(f'{self.aic_c:.3f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class ELISAInterpolationResult:
    """Immutable ELISA inverse standard curve interpolation output."""

    observed_signal: float
    dilution_factor: float
    raw_concentration: Optional[float]
    final_concentration: Optional[float]
    status_flag: str
    within_range: bool
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        conc_str = "Out of range" if self.final_concentration is None else f"{self.final_concentration:.6g}"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>ELISA Interpolation</h4>"
            f"<p><strong>Signal:</strong> {html.escape(f'{self.observed_signal:.4f}')} | "
            f"<strong>Dilution:</strong> {html.escape(f'{self.dilution_factor:.4g}x')} | "
            f"<strong>Concentration:</strong> {html.escape(conc_str)} "
            f"[{html.escape(self.status_flag)}]</p>"
            "</div>"
        )


@dataclass(frozen=True)
class ViabilityAnalysisResult:
    """Immutable MTT/CCK-8/AlamarBlue cell viability dose-response result."""

    fit: Optional[DoseResponseFitResult]
    concentrations: Tuple[float, ...]
    normalized_viability_pct: Tuple[float, ...]
    vehicle_mean: float
    blank_mean: float
    ic50: Optional[float]
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "concentrations", tuple(float(v) for v in self.concentrations))
        object.__setattr__(
            self, "normalized_viability_pct", tuple(float(v) for v in self.normalized_viability_pct)
        )
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        ic50_txt = "N/A" if self.ic50 is None else f"{self.ic50:.6g}"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Cell Viability Curve</h4>"
            f"<p><strong>Vehicle Mean:</strong> {html.escape(f'{self.vehicle_mean:.4f}')} | "
            f"<strong>Blank Mean:</strong> {html.escape(f'{self.blank_mean:.4f}')} | "
            f"<strong>IC50:</strong> {html.escape(ic50_txt)}</p>"
            "</div>"
        )


def _nelder_mead(
    fn: Callable[[List[float]], float],
    x0: List[float],
    steps: List[float],
    bounds: Sequence[Tuple[float, float]],
    max_iter: int = 600,
    tol: float = 1e-10,
) -> Tuple[List[float], float, int]:
    """Bounded derivative-free Nelder-Mead simplex optimizer."""
    dim = len(x0)

    def _clamp(vec: List[float]) -> List[float]:
        return [max(bounds[i][0], min(bounds[i][1], vec[i])) for i in range(dim)]

    simplex: List[Tuple[float, List[float]]] = []
    p0 = _clamp(list(x0))
    simplex.append((fn(p0), p0))
    for i in range(dim):
        p = list(p0)
        p[i] = max(bounds[i][0], min(bounds[i][1], p[i] + steps[i]))
        if abs(p[i] - p0[i]) < 1e-9:
            p[i] = max(bounds[i][0], min(bounds[i][1], p0[i] - steps[i]))
        simplex.append((fn(p), p))

    iters = 0
    for it in range(max_iter):
        iters = it + 1
        simplex.sort(key=lambda item: item[0])
        best_val = simplex[0][0]
        worst_val = simplex[-1][0]
        if abs(worst_val - best_val) <= tol:
            break

        centroid = [
            sum(simplex[k][1][d] for k in range(dim)) / dim for d in range(dim)
        ]
        worst = simplex[-1][1]
        xr = _clamp([centroid[d] + 1.0 * (centroid[d] - worst[d]) for d in range(dim)])
        fxr = fn(xr)

        if simplex[0][0] <= fxr < simplex[-2][0]:
            simplex[-1] = (fxr, xr)
            continue
        if fxr < simplex[0][0]:
            xe = _clamp([centroid[d] + 2.0 * (xr[d] - centroid[d]) for d in range(dim)])
            fxe = fn(xe)
            simplex[-1] = (fxe, xe) if fxe < fxr else (fxr, xr)
            continue
        xc = _clamp([centroid[d] + 0.5 * (worst[d] - centroid[d]) for d in range(dim)])
        fxc = fn(xc)
        if fxc < worst_val:
            simplex[-1] = (fxc, xc)
            continue
        best_pt = simplex[0][1]
        new_simplex = [simplex[0]]
        for k in range(1, dim + 1):
            pts = _clamp([best_pt[d] + 0.5 * (simplex[k][1][d] - best_pt[d]) for d in range(dim)])
            new_simplex.append((fn(pts), pts))
        simplex = new_simplex

    simplex.sort(key=lambda item: item[0])
    return simplex[0][1], simplex[0][0], iters


def _run_lm(
    residual_fn: Callable[[List[float]], List[float]],
    x0: List[float],
    bounds: Sequence[Tuple[float, float]],
    max_iter: int = 200,
) -> Tuple[List[float], float, bool, int, Optional[List[List[float]]]]:
    """Pure-Python Levenberg-Marquardt nonlinear least-squares solver."""
    p = [max(bounds[i][0], min(bounds[i][1], x0[i])) for i in range(len(x0))]
    dim = len(p)
    lam = 1e-2
    r = residual_fn(p)
    sse = sum(v * v for v in r)
    converged = False
    iters = 0

    for it in range(max_iter):
        iters = it + 1
        # Finite difference Jacobian wrt p
        jac_cols: List[List[float]] = []
        for j in range(dim):
            eps = 1e-6 * max(1.0, abs(p[j]))
            pj = list(p)
            pj[j] = min(bounds[j][1], p[j] + eps)
            actual_eps = pj[j] - p[j]
            if abs(actual_eps) < 1e-12:
                pj[j] = max(bounds[j][0], p[j] - eps)
                actual_eps = pj[j] - p[j]
            rj = residual_fn(pj)
            jac_cols.append([(rj[i] - r[i]) / actual_eps for i in range(len(r))])

        jtj = [[0.0] * dim for _ in range(dim)]
        jtr = [0.0] * dim
        for i in range(dim):
            for k in range(len(r)):
                jtr[i] += jac_cols[i][k] * r[k]
            for j in range(dim):
                s = 0.0
                for k in range(len(r)):
                    s += jac_cols[i][k] * jac_cols[j][k]
                jtj[i][j] = s

        a_mat = [
            [
                jtj[i][j] + (lam * max(1e-8, jtj[i][i]) if i == j else 0.0)
                for j in range(dim)
            ]
            for i in range(dim)
        ]
        rhs = [-v for v in jtr]
        delta = _solve_linear_system(a_mat, rhs)
        if delta is None:
            lam *= 10.0
            if lam > 1e12:
                break
            continue

        cand = [max(bounds[i][0], min(bounds[i][1], p[i] + delta[i])) for i in range(dim)]
        r_cand = residual_fn(cand)
        sse_cand = sum(v * v for v in r_cand)

        if sse_cand <= sse:
            rel_imp = abs(sse - sse_cand) / max(1.0, sse)
            step_norm = math.sqrt(sum(d * d for d in delta))
            p = cand
            r = r_cand
            sse = sse_cand
            lam = max(1e-7, lam * 0.3)
            if rel_imp < 1e-12 and step_norm < 1e-7:
                converged = True
                break
        else:
            lam *= 5.0
            if lam > 1e12:
                break

    # Final un-damped J^T J for covariance estimate
    jac_final: List[List[float]] = []
    for j in range(dim):
        eps = 1e-6 * max(1.0, abs(p[j]))
        pj = list(p)
        pj[j] = min(bounds[j][1], p[j] + eps)
        actual_eps = pj[j] - p[j]
        if abs(actual_eps) < 1e-12:
            pj[j] = max(bounds[j][0], p[j] - eps)
            actual_eps = pj[j] - p[j]
        rj = residual_fn(pj)
        jac_final.append([(rj[i] - r[i]) / actual_eps for i in range(len(r))])
    jtj_final = [
        [sum(jac_final[i][k] * jac_final[j][k] for k in range(len(r))) for j in range(dim)]
        for i in range(dim)
    ]
    return p, sse, converged or (sse < 1e-9), iters, jtj_final


def _prepare_dose_inputs(
    concentrations: Sequence[float], responses: Sequence[float], min_points: int
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    concs = _validate_finite_sequence("concentrations", concentrations, min_len=min_points)
    resps = _validate_finite_sequence("responses", responses, min_len=min_points)
    if len(concs) != len(resps):
        raise ValueError(
            f"concentrations and responses must have identical length ({len(concs)} != {len(resps)})."
        )
    positive_concs = []
    for i, c in enumerate(concs):
        if c < 0.0:
            raise ValueError(f"concentrations[{i}] must be >= 0 (got {c}).")
        if c > 0.0:
            positive_concs.append(c)
    if not positive_concs:
        raise ValueError("At least one concentration must be > 0.")
    return concs, resps


def _initial_guesses(
    concs: Tuple[float, ...], resps: Tuple[float, ...]
) -> Tuple[float, float, float, float]:
    pairs = sorted(zip(concs, resps), key=lambda pair: pair[0])
    y_min = min(resps)
    y_max = max(resps)
    y_span = max(1e-6, y_max - y_min)

    low_avg = sum(p[1] for p in pairs[: max(1, len(pairs) // 4)]) / max(1, len(pairs) // 4)
    high_avg = sum(p[1] for p in pairs[-max(1, len(pairs) // 4) :]) / max(1, len(pairs) // 4)
    if low_avg >= high_avg:
        # Inhibition: y(0) -> top, y(inf) -> bottom
        top = y_max + 0.02 * y_span
        bottom = max(0.0, y_min - 0.02 * y_span) if y_min >= 0.0 else y_min - 0.02 * y_span
    else:
        # Activation / ELISA: y(0) -> bottom, y(inf) -> top
        bottom = max(0.0, y_min - 0.02 * y_span) if y_min >= 0.0 else y_min - 0.02 * y_span
        top = y_max + 0.02 * y_span

    pos_pairs = [(c, y) for c, y in pairs if c > 0.0]
    y_mid = 0.5 * (bottom + top)
    est_c = pos_pairs[len(pos_pairs) // 2][0]
    for i in range(len(pos_pairs) - 1):
        c1, y1 = pos_pairs[i]
        c2, y2 = pos_pairs[i + 1]
        if (y1 - y_mid) * (y2 - y_mid) <= 0.0 and abs(y2 - y1) > 1e-12:
            frac = abs(y_mid - y1) / abs(y2 - y1)
            est_c = math.exp(math.log(c1) + frac * (math.log(c2) - math.log(c1)))
            break
    est_h = 1.0
    return bottom, top, est_c, est_h


def _fit_logistic_core(
    concentrations: Sequence[float],
    responses: Sequence[float],
    five_param: bool,
) -> DoseResponseFitResult:
    min_pts = 5 if five_param else 4
    concs, resps = _prepare_dose_inputs(concentrations, responses, min_pts)
    n = len(concs)
    pos_c = [c for c in concs if c > 0.0]
    min_c = min(pos_c)
    max_c = max(pos_c)
    y_min = min(resps)
    y_max = max(resps)
    y_span = max(1.0, y_max - y_min)

    b0, t0, c0, h0 = _initial_guesses(concs, resps)
    log_c_bounds = (math.log(min_c) - 8.0, math.log(max_c) + 8.0)
    log_h_bounds = (math.log(0.05), math.log(15.0))
    log_g_bounds = (math.log(0.05), math.log(15.0))
    plat_low = y_min - 2.0 * y_span
    plat_high = y_max + 2.0 * y_span

    if five_param:
        bounds = [(plat_low, plat_high), (plat_low, plat_high), log_c_bounds, log_h_bounds, log_g_bounds]
    else:
        bounds = [(plat_low, plat_high), (plat_low, plat_high), log_c_bounds, log_h_bounds]

    def _residuals(params: List[float]) -> List[float]:
        b_val, t_val, lc, lh = params[0], params[1], params[2], params[3]
        g_val = math.exp(params[4]) if five_param else 1.0
        c_val = math.exp(lc)
        h_val = math.exp(lh)
        return [
            _eval_5pl_scalar(concs[i], b_val, t_val, c_val, h_val, g_val) - resps[i]
            for i in range(n)
        ]

    def _sse_fn(params: List[float]) -> float:
        r = _residuals(params)
        return sum(v * v for v in r)

    candidates = []
    # Seed 1: primary estimate, Seed 2: geometric center
    seeds_c = [math.log(c0), 0.5 * (math.log(min_c) + math.log(max_c))]
    seeds_g = [0.0, math.log(0.5), math.log(2.0)] if five_param else [0.0]

    for sc in seeds_c:
        for sg in seeds_g:
            x_start = [b0, t0, sc, math.log(h0)] + ([sg] if five_param else [])
            p_lm, sse_lm, conv_lm, it_lm, jtj = _run_lm(_residuals, x_start, bounds)
            candidates.append((sse_lm, p_lm, conv_lm, it_lm, jtj))

    candidates.sort(key=lambda item: item[0])
    best_sse, best_p, best_conv, best_iters, best_jtj = candidates[0]

    # Bounded Nelder-Mead fallback / polish if LM did not achieve tight fit or did not converge
    nm_steps = [0.05 * y_span, 0.05 * y_span, 0.5, 0.2] + ([0.2] if five_param else [])
    if not best_conv or best_sse > 1e-6:
        p_nm, sse_nm, it_nm = _nelder_mead(_sse_fn, best_p, nm_steps, bounds, max_iter=600)
        if sse_nm < best_sse:
            # One quick LM polish from NM solution
            p_polish, sse_pol, conv_pol, it_pol, jtj_pol = _run_lm(_residuals, p_nm, bounds, max_iter=120)
            if sse_pol <= sse_nm:
                best_p, best_sse, best_conv, best_iters, best_jtj = (
                    p_polish, sse_pol, conv_pol, best_iters + it_nm + it_pol, jtj_pol
                )
            else:
                best_p, best_sse, best_conv, best_iters = p_nm, sse_nm, True, best_iters + it_nm

    bottom, top, lc, lh = best_p[0], best_p[1], best_p[2], best_p[3]
    inflection_c = math.exp(lc)
    hill_slope = math.exp(lh)
    asymmetry_g = math.exp(best_p[4]) if five_param else 1.0

    # Exact half-maximal concentration: y(x_50) = bottom + (top - bottom) / 2
    half_term = (2.0 ** (1.0 / asymmetry_g)) - 1.0
    ic50_or_ec50 = inflection_c * (half_term ** (1.0 / hill_slope)) if five_param else inflection_c

    y_mean = sum(resps) / n
    sst = sum((y - y_mean) ** 2 for y in resps)
    r_squared = 1.0 - (best_sse / sst) if sst > 1e-18 else 1.0
    rmse = math.sqrt(best_sse / n)

    k_params = 5 if five_param else 4
    sse_safe = max(best_sse, 1e-18)
    aic = n * math.log(sse_safe / n) + 2.0 * k_params
    if n > k_params + 1:
        aic_c = aic + (2.0 * k_params * (k_params + 1)) / (n - k_params - 1)
    else:
        aic_c = aic + 2.0 * k_params * (k_params + 1)

    # 95% confidence interval for log(c) from covariance approximation
    df = max(1, n - k_params)
    t_crit = _t_critical_95(df)
    se_lc = 0.0
    if best_jtj is not None:
        damped = [
            [best_jtj[i][j] + (1e-10 if i == j else 0.0) for j in range(len(best_p))]
            for i in range(len(best_p))
        ]
        cov = _invert_symmetric(damped)
        if cov is not None and cov[2][2] > 0.0:
            s2 = best_sse / df
            se_lc = math.sqrt(max(0.0, s2 * cov[2][2]))
    margin = min(10.0, t_crit * se_lc)
    ci95 = (ic50_or_ec50 * math.exp(-margin), ic50_or_ec50 * math.exp(margin))
    resids = tuple(_residuals(best_p))

    return DoseResponseFitResult(
        model="5PL" if five_param else "4PL",
        bottom=bottom,
        top=top,
        ic50_or_ec50=ic50_or_ec50,
        hill_slope=hill_slope,
        asymmetry_g=asymmetry_g,
        inflection_c=inflection_c,
        r_squared=r_squared,
        rmse=rmse,
        aic_c=aic_c,
        ci95_ic50=ci95,
        residuals=resids,
        converged=bool(best_conv),
        iterations=int(best_iters),
        concentrations=concs,
        responses=resps,
    )


def fit_4pl(concentrations: Sequence[float], responses: Sequence[float]) -> DoseResponseFitResult:
    """Fit a 4-parameter logistic curve (pure-Python Levenberg-Marquardt + Nelder-Mead fallback)."""
    return _fit_logistic_core(concentrations, responses, five_param=False)


def fit_5pl(concentrations: Sequence[float], responses: Sequence[float]) -> DoseResponseFitResult:
    """Fit a 5-parameter asymmetric logistic curve."""
    return _fit_logistic_core(concentrations, responses, five_param=True)


def interpolate_elisa(
    fit_result: DoseResponseFitResult,
    observed_signal: float,
    dilution_factor: float = 1.0,
    lloq: Optional[float] = None,
    uloq: Optional[float] = None,
) -> ELISAInterpolationResult:
    """Invert a 4PL or 5PL ELISA standard curve safely without complex-power errors."""
    if not isinstance(fit_result, DoseResponseFitResult):
        raise ValueError("fit_result must be a DoseResponseFitResult.")
    if isinstance(observed_signal, bool) or not math.isfinite(float(observed_signal)):
        raise ValueError(f"observed_signal must be finite (got {observed_signal!r}).")
    sig = float(observed_signal)
    dil = _validate_positive_scalar("dilution_factor", dilution_factor, allow_zero=False)

    low_plat = min(fit_result.bottom, fit_result.top)
    high_plat = max(fit_result.bottom, fit_result.top)
    span = abs(fit_result.top - fit_result.bottom)
    if span <= 1e-12:
        raise ValueError("Standard curve has zero dynamic range (top == bottom).")

    eps = 1e-9 * max(1.0, span)
    if sig <= low_plat + eps or sig >= high_plat - eps:
        return ELISAInterpolationResult(
            observed_signal=sig,
            dilution_factor=dil,
            raw_concentration=None,
            final_concentration=None,
            status_flag="OUT_OF_RANGE",
            within_range=False,
            warnings=("Signal lies at or beyond standard curve asymptotes.",),
        )

    ratio_y = (fit_result.top - fit_result.bottom) / (sig - fit_result.bottom)
    if ratio_y <= 1.0:
        return ELISAInterpolationResult(
            observed_signal=sig,
            dilution_factor=dil,
            raw_concentration=None,
            final_concentration=None,
            status_flag="OUT_OF_RANGE",
            within_range=False,
            warnings=("Signal outside valid inverse logistic domain.",),
        )

    inner = (ratio_y ** (1.0 / fit_result.asymmetry_g)) - 1.0
    if inner <= 0.0:
        return ELISAInterpolationResult(
            observed_signal=sig,
            dilution_factor=dil,
            raw_concentration=None,
            final_concentration=None,
            status_flag="OUT_OF_RANGE",
            within_range=False,
            warnings=("Inverse logistic inner term is non-positive.",),
        )

    raw_conc = fit_result.inflection_c * (inner ** (1.0 / fit_result.hill_slope))
    final_conc = raw_conc * dil

    status = "OK"
    within = True
    warns: List[str] = []
    if lloq is not None:
        lloq_val = _validate_positive_scalar("lloq", lloq, allow_zero=True)
        if raw_conc < lloq_val:
            status = "BELOW_LLOQ"
            within = False
            warns.append(f"Raw concentration {raw_conc:.4g} < LLOQ {lloq_val:.4g}.")
    if uloq is not None:
        uloq_val = _validate_positive_scalar("uloq", uloq, allow_zero=False)
        if raw_conc > uloq_val:
            status = "ABOVE_ULOQ"
            within = False
            warns.append(f"Raw concentration {raw_conc:.4g} > ULOQ {uloq_val:.4g}.")

    return ELISAInterpolationResult(
        observed_signal=sig,
        dilution_factor=dil,
        raw_concentration=raw_conc,
        final_concentration=final_conc,
        status_flag=status,
        within_range=within,
        warnings=tuple(warns),
    )


def analyze_viability_curve(
    concentrations: Sequence[float],
    raw_signals: Sequence[float],
    vehicle_signals: Sequence[float],
    blank_signals: Optional[Sequence[float]] = None,
    model: str = "4PL",
) -> ViabilityAnalysisResult:
    """Normalize MTT/CCK-8/AlamarBlue signals against vehicle & blank and fit 4PL/5PL curve."""
    concs = _validate_finite_sequence("concentrations", concentrations, min_len=4)
    raw = _validate_finite_sequence("raw_signals", raw_signals, min_len=4)
    if len(concs) != len(raw):
        raise ValueError("concentrations and raw_signals must have identical length.")
    for idx, c in enumerate(concs):
        if c < 0.0:
            raise ValueError(f"concentrations[{idx}] must be >= 0 (got {c}).")

    vehicle = _validate_finite_sequence("vehicle_signals", vehicle_signals, min_len=1)
    vehicle_mean = sum(vehicle) / len(vehicle)
    if blank_signals is not None:
        blanks = _validate_finite_sequence("blank_signals", blank_signals, min_len=1)
        blank_mean = sum(blanks) / len(blanks)
    else:
        blank_mean = 0.0

    denom = vehicle_mean - blank_mean
    if abs(denom) <= 1e-12:
        raise ValueError("Zero normalization denominator: vehicle_mean equals blank_mean.")

    norm_pct = tuple(((s - blank_mean) / denom) * 100.0 for s in raw)
    mode = str(model).upper()
    if mode not in ("4PL", "5PL"):
        raise ValueError(f"Unsupported model {model!r}; expected '4PL' or '5PL'.")

    fit_res: Optional[DoseResponseFitResult]
    warns: List[str] = []
    if mode == "5PL":
        if len(concs) < 5:
            raise ValueError("5PL viability fit requires at least 5 concentration points.")
        fit_res = fit_5pl(concs, norm_pct)
    else:
        fit_res = fit_4pl(concs, norm_pct)

    ic50 = fit_res.ic50_or_ec50 if fit_res is not None else None
    return ViabilityAnalysisResult(
        fit=fit_res,
        concentrations=concs,
        normalized_viability_pct=norm_pct,
        vehicle_mean=vehicle_mean,
        blank_mean=blank_mean,
        ic50=ic50,
        warnings=tuple(warns),
    )


__all__ = [
    "DoseResponseFitResult",
    "ELISAInterpolationResult",
    "ViabilityAnalysisResult",
    "fit_4pl",
    "fit_5pl",
    "interpolate_elisa",
    "analyze_viability_curve",
]
