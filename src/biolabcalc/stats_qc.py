"""Wet-lab biostatistics, outlier screening, multiple-testing correction, and assay QC."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .dose_response import _t_critical_95, _validate_finite_sequence


def _sample_mean_sd(values: Tuple[float, ...]) -> Tuple[float, float]:
    n = len(values)
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    return mean, math.sqrt(max(0.0, var))


def _betacf(a: float, b: float, x: float) -> float:
    """Evaluates continued fraction for incomplete beta function (Numerical Recipes Lentz)."""
    max_it = 200
    eps = 3.0e-12
    fpmin = 1.0e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_it + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """Compute regularized incomplete beta function I_x(a, b) for 0 <= x <= 1."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return max(0.0, min(1.0, bt * _betacf(a, b, x) / a))
    return max(0.0, min(1.0, 1.0 - bt * _betacf(b, a, 1.0 - x) / b))


def _students_t_two_tailed_p(t_abs: float, df: float) -> float:
    x = df / (df + t_abs * t_abs)
    return max(0.0, min(1.0, _regularized_incomplete_beta(0.5 * df, 0.5, x)))


def _f_sf_p_value(f_stat: float, df1: float, df2: float) -> float:
    """Upper-tail p-value P(F >= f_stat) using regularized incomplete beta."""
    if f_stat <= 0.0:
        return 1.0
    x = df2 / (df2 + df1 * f_stat)
    return max(0.0, min(1.0, _regularized_incomplete_beta(0.5 * df2, 0.5 * df1, x)))


def _normal_two_tailed_p(z_abs: float) -> float:
    return max(0.0, min(1.0, math.erfc(z_abs / math.sqrt(2.0))))


def _t_quantile_upper(tail_prob: float, df: float) -> float:
    """Invert two-tailed t CDF via bisection to find t > 0 with P(|T| >= t) = 2 * tail_prob."""
    target_two_tail = 2.0 * tail_prob
    low, high = 0.0, 1.0
    while _students_t_two_tailed_p(high, df) > target_two_tail and high < 1e6:
        high *= 2.0
    for _ in range(80):
        mid = 0.5 * (low + high)
        if _students_t_two_tailed_p(mid, df) > target_two_tail:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


@dataclass(frozen=True)
class WelchTTestResult:
    """Immutable two-sample Welch t-test result."""

    t_statistic: float
    df: float
    p_value: float
    cohens_d: float
    ci95_diff: Tuple[float, float]
    mean_a: float
    mean_b: float
    sd_a: float
    sd_b: float
    n_a: int
    n_b: int
    significant: bool

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Welch Two-Sample t-Test</h4>"
            f"<p><strong>t({html.escape(f'{self.df:.2f}')}) =</strong> {html.escape(f'{self.t_statistic:.4f}')}, "
            f"<strong>p =</strong> {html.escape(f'{self.p_value:.4g}')}, "
            f"<strong>Cohen's d =</strong> {html.escape(f'{self.cohens_d:.4f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class MannWhitneyResult:
    """Immutable Mann-Whitney U non-parametric test result."""

    u_statistic: float
    z_score: float
    p_value: float
    rank_biserial_r: float
    n_a: int
    n_b: int
    significant: bool

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Mann-Whitney U Test</h4>"
            f"<p><strong>U =</strong> {html.escape(f'{self.u_statistic:.2f}')}, "
            f"<strong>z =</strong> {html.escape(f'{self.z_score:.4f}')}, "
            f"<strong>p =</strong> {html.escape(f'{self.p_value:.4g}')}, "
            f"<strong>r =</strong> {html.escape(f'{self.rank_biserial_r:.4f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class AnovaPairwiseComparison:
    """Immutable pairwise comparison row from one-way ANOVA + BH FDR."""

    group_a: str
    group_b: str
    mean_diff: float
    raw_p_value: float
    adjusted_p_value: float
    significant: bool


@dataclass(frozen=True)
class OneWayAnovaResult:
    """Immutable one-way ANOVA result with BH-adjusted pairwise contrasts."""

    f_statistic: float
    df_between: int
    df_within: int
    p_value: float
    eta_squared: float
    group_names: Tuple[str, ...]
    group_means: Tuple[float, ...]
    pairwise_comparisons: Tuple[AnovaPairwiseComparison, ...]
    significant: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "group_names", tuple(str(g) for g in self.group_names))
        object.__setattr__(self, "group_means", tuple(float(m) for m in self.group_means))
        object.__setattr__(self, "pairwise_comparisons", tuple(self.pairwise_comparisons))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>One-Way ANOVA</h4>"
            f"<p><strong>F({self.df_between}, {self.df_within}) =</strong> {html.escape(f'{self.f_statistic:.4f}')}, "
            f"<strong>p =</strong> {html.escape(f'{self.p_value:.4g}')}, "
            f"<strong>&eta;&sup2; =</strong> {html.escape(f'{self.eta_squared:.4f}')}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class GrubbsOutlierResult:
    """Immutable two-sided Grubbs single-outlier screen result."""

    g_statistic: float
    g_critical: float
    outlier_detected: bool
    outlier_index: Optional[int]
    outlier_value: Optional[float]
    mean: float
    sd: float
    n: int
    alpha: float


@dataclass(frozen=True)
class AssayQCResult:
    """Immutable HTS / bioassay quality-control metrics."""

    z_prime: float
    ssmd: float
    signal_to_background: Optional[float]
    signal_to_noise: Optional[float]
    quality_tier: str
    mean_positive: float
    sd_positive: float
    mean_negative: float
    sd_negative: float

    def _repr_html_(self) -> str:
        sb_txt = "N/A" if self.signal_to_background is None else f"{self.signal_to_background:.2f}"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Assay QC Summary [{html.escape(self.quality_tier)}]</h4>"
            f"<p><strong>Z'-factor:</strong> {html.escape(f'{self.z_prime:.4f}')} | "
            f"<strong>SSMD:</strong> {html.escape(f'{self.ssmd:.3f}')} | "
            f"<strong>S/B:</strong> {html.escape(sb_txt)}</p>"
            "</div>"
        )


def welch_t_test(
    group_a: Sequence[float],
    group_b: Sequence[float],
    alpha: float = 0.05,
) -> WelchTTestResult:
    """Compute Welch's unequal-variance two-sample t-test with exact Beta CDF p-value."""
    a = _validate_finite_sequence("group_a", group_a, min_len=2)
    b = _validate_finite_sequence("group_b", group_b, min_len=2)
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1) (got {alpha}).")

    mean_a, sd_a = _sample_mean_sd(a)
    mean_b, sd_b = _sample_mean_sd(b)
    n_a, n_b = len(a), len(b)
    v_a = (sd_a * sd_a) / n_a
    v_b = (sd_b * sd_b) / n_b
    se = math.sqrt(v_a + v_b)
    diff = mean_a - mean_b
    if se <= 1e-15:
        if abs(diff) <= 1e-15:
            return WelchTTestResult(
                t_statistic=0.0,
                df=float(n_a + n_b - 2),
                p_value=1.0,
                cohens_d=0.0,
                ci95_diff=(0.0, 0.0),
                mean_a=mean_a,
                mean_b=mean_b,
                sd_a=sd_a,
                sd_b=sd_b,
                n_a=n_a,
                n_b=n_b,
                significant=False,
            )
        raise ValueError("Zero variance in both groups prevents Welch standard error computation.")

    t_stat = diff / se
    denom_df = (v_a * v_a) / (n_a - 1) + (v_b * v_b) / (n_b - 1)
    df = ((v_a + v_b) ** 2) / denom_df
    p_val = _students_t_two_tailed_p(abs(t_stat), df)

    pooled_var = (((n_a - 1) * sd_a * sd_a) + ((n_b - 1) * sd_b * sd_b)) / (n_a + n_b - 2)
    cohens_d = diff / math.sqrt(pooled_var) if pooled_var > 1e-18 else 0.0
    t_crit = _t_quantile_upper(0.025, df)
    ci = (diff - t_crit * se, diff + t_crit * se)

    return WelchTTestResult(
        t_statistic=t_stat,
        df=df,
        p_value=p_val,
        cohens_d=cohens_d,
        ci95_diff=ci,
        mean_a=mean_a,
        mean_b=mean_b,
        sd_a=sd_a,
        sd_b=sd_b,
        n_a=n_a,
        n_b=n_b,
        significant=p_val < alpha,
    )


def mann_whitney_u(
    group_a: Sequence[float],
    group_b: Sequence[float],
    alpha: float = 0.05,
) -> MannWhitneyResult:
    """Compute two-sided Mann-Whitney U test with tie correction and rank-biserial r."""
    a = _validate_finite_sequence("group_a", group_a, min_len=2)
    b = _validate_finite_sequence("group_b", group_b, min_len=2)
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1) (got {alpha}).")

    n_a, n_b = len(a), len(b)
    n_tot = n_a + n_b
    combined: List[Tuple[float, int]] = [(v, 0) for v in a] + [(v, 1) for v in b]
    combined.sort(key=lambda item: item[0])

    ranks_a = 0.0
    tie_corr_sum = 0.0
    i = 0
    while i < n_tot:
        j = i + 1
        while j < n_tot and combined[j][0] == combined[i][0]:
            j += 1
        count = j - i
        avg_rank = 0.5 * ((i + 1) + j)
        for k in range(i, j):
            if combined[k][1] == 0:
                ranks_a += avg_rank
        if count > 1:
            tie_corr_sum += count * (count * count - 1)
        i = j

    u_a = ranks_a - (n_a * (n_a + 1)) / 2.0
    u_b = n_a * n_b - u_a
    u_min = min(u_a, u_b)
    mean_u = 0.5 * n_a * n_b
    var_term = n_tot + 1.0 - tie_corr_sum / (n_tot * (n_tot - 1.0))
    sigma_u = math.sqrt(max(0.0, (n_a * n_b / 12.0) * var_term))
    if sigma_u <= 1e-15:
        z_score = 0.0
        p_val = 1.0
    else:
        diff = abs(u_a - mean_u)
        cont_corr = max(0.0, diff - 0.5)
        z_mag = cont_corr / sigma_u
        z_score = math.copysign(z_mag, u_a - mean_u)
        p_val = _normal_two_tailed_p(z_mag)

    rank_biserial = (2.0 * u_a) / (n_a * n_b) - 1.0
    return MannWhitneyResult(
        u_statistic=u_min,
        z_score=z_score,
        p_value=p_val,
        rank_biserial_r=rank_biserial,
        n_a=n_a,
        n_b=n_b,
        significant=p_val < alpha,
    )


def benjamini_hochberg(p_values: Sequence[float]) -> Tuple[float, ...]:
    """Adjust raw p-values for False Discovery Rate using Benjamini-Hochberg (1995)."""
    p_tup = _validate_finite_sequence("p_values", p_values, min_len=1)
    for i, p in enumerate(p_tup):
        if p < 0.0 or p > 1.0:
            raise ValueError(f"p_values[{i}] must lie in [0, 1] (got {p}).")
    m = len(p_tup)
    indexed = sorted(enumerate(p_tup), key=lambda item: item[1])
    adj = [0.0] * m
    running_min = 1.0
    for rank_idx in range(m - 1, -1, -1):
        orig_idx, p_val = indexed[rank_idx]
        rank = rank_idx + 1
        candidate = min(1.0, (p_val * m) / rank)
        running_min = min(running_min, candidate)
        adj[orig_idx] = running_min
    return tuple(adj)


def one_way_anova(
    groups: Mapping[str, Sequence[float]],
    alpha: float = 0.05,
) -> OneWayAnovaResult:
    """Compute one-way ANOVA (F, p, eta^2) plus BH-adjusted pairwise Welch comparisons."""
    if not isinstance(groups, Mapping) or len(groups) < 2:
        raise ValueError("groups must be a mapping with at least 2 groups.")
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1) (got {alpha}).")

    names = list(groups.keys())
    validated: Dict[str, Tuple[float, ...]] = {}
    all_vals: List[float] = []
    for name in names:
        vals = _validate_finite_sequence(f"groups[{name!r}]", groups[name], min_len=2)
        validated[name] = vals
        all_vals.extend(vals)

    k = len(names)
    n_total = len(all_vals)
    grand_mean = sum(all_vals) / n_total
    means = {name: sum(validated[name]) / len(validated[name]) for name in names}

    ss_between = sum(len(validated[name]) * ((means[name] - grand_mean) ** 2) for name in names)
    ss_within = sum(
        sum((x - means[name]) ** 2 for x in validated[name]) for name in names
    )
    df_between = k - 1
    df_within = n_total - k
    ss_total = ss_between + ss_within
    eta_sq = ss_between / ss_total if ss_total > 1e-18 else 0.0

    if ss_within <= 1e-18:
        if ss_between <= 1e-18:
            f_stat = 0.0
            p_val = 1.0
        else:
            f_stat = 1e12
            p_val = 0.0
    else:
        ms_between = ss_between / df_between
        ms_within = ss_within / df_within
        f_stat = ms_between / ms_within
        p_val = _f_sf_p_value(f_stat, float(df_between), float(df_within))

    pair_records: List[Tuple[str, str, float, float]] = []
    raw_ps: List[float] = []
    for i in range(k):
        for j in range(i + 1, k):
            g1, g2 = names[i], names[j]
            w_res = welch_t_test(validated[g1], validated[g2], alpha=alpha)
            pair_records.append((g1, g2, means[g1] - means[g2], w_res.p_value))
            raw_ps.append(w_res.p_value)

    adj_ps = benjamini_hochberg(raw_ps)
    comparisons = tuple(
        AnovaPairwiseComparison(
            group_a=rec[0],
            group_b=rec[1],
            mean_diff=rec[2],
            raw_p_value=rec[3],
            adjusted_p_value=adj_p,
            significant=adj_p < alpha,
        )
        for rec, adj_p in zip(pair_records, adj_ps)
    )

    return OneWayAnovaResult(
        f_statistic=f_stat,
        df_between=df_between,
        df_within=df_within,
        p_value=p_val,
        eta_squared=eta_sq,
        group_names=tuple(names),
        group_means=tuple(means[n] for n in names),
        pairwise_comparisons=comparisons,
        significant=p_val < alpha,
    )


def grubbs_outlier_test(values: Sequence[float], alpha: float = 0.05) -> GrubbsOutlierResult:
    """Two-sided Grubbs test for a single outlier in approximately normal data (n >= 3)."""
    vals = _validate_finite_sequence("values", values, min_len=3)
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1) (got {alpha}).")

    n = len(vals)
    mean, sd = _sample_mean_sd(vals)
    t_crit = _t_quantile_upper(alpha / (2.0 * n), float(n - 2))
    g_crit = ((n - 1) / math.sqrt(n)) * math.sqrt((t_crit * t_crit) / (n - 2 + t_crit * t_crit))

    if sd <= 1e-15:
        return GrubbsOutlierResult(
            g_statistic=0.0,
            g_critical=g_crit,
            outlier_detected=False,
            outlier_index=None,
            outlier_value=None,
            mean=mean,
            sd=sd,
            n=n,
            alpha=alpha,
        )

    deviations = [abs(x - mean) for x in vals]
    max_idx = max(range(n), key=lambda idx: deviations[idx])
    g_stat = deviations[max_idx] / sd
    detected = g_stat > g_crit

    return GrubbsOutlierResult(
        g_statistic=g_stat,
        g_critical=g_crit,
        outlier_detected=detected,
        outlier_index=max_idx if detected else None,
        outlier_value=vals[max_idx] if detected else None,
        mean=mean,
        sd=sd,
        n=n,
        alpha=alpha,
    )


def calculate_assay_qc(
    positive_controls: Sequence[float],
    negative_controls: Sequence[float],
) -> AssayQCResult:
    """Evaluate screening assay Z'-factor, SSMD, S/B, and S/N quality tiers."""
    pos = _validate_finite_sequence("positive_controls", positive_controls, min_len=2)
    neg = _validate_finite_sequence("negative_controls", negative_controls, min_len=2)
    mean_p, sd_p = _sample_mean_sd(pos)
    mean_n, sd_n = _sample_mean_sd(neg)
    diff = abs(mean_p - mean_n)
    if diff <= 1e-12:
        raise ValueError("Positive and negative control means are identical (zero assay window).")

    z_prime = 1.0 - (3.0 * (sd_p + sd_n)) / diff
    ssmd_denom = math.sqrt(sd_p * sd_p + sd_n * sd_n)
    ssmd = (mean_p - mean_n) / ssmd_denom if ssmd_denom > 1e-15 else 0.0
    s_to_b = (mean_p / mean_n) if abs(mean_n) > 1e-12 else None
    s_to_n = (diff / sd_n) if sd_n > 1e-12 else None

    if z_prime >= 0.5:
        tier = "EXCELLENT"
    elif z_prime >= 0.0:
        tier = "MARGINAL"
    else:
        tier = "FAIL"

    return AssayQCResult(
        z_prime=z_prime,
        ssmd=ssmd,
        signal_to_background=s_to_b,
        signal_to_noise=s_to_n,
        quality_tier=tier,
        mean_positive=mean_p,
        sd_positive=sd_p,
        mean_negative=mean_n,
        sd_negative=sd_n,
    )


__all__ = [
    "WelchTTestResult",
    "MannWhitneyResult",
    "AnovaPairwiseComparison",
    "OneWayAnovaResult",
    "GrubbsOutlierResult",
    "AssayQCResult",
    "welch_t_test",
    "mann_whitney_u",
    "benjamini_hochberg",
    "one_way_anova",
    "grubbs_outlier_test",
    "calculate_assay_qc",
]
