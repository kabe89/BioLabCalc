"""Pure-Python cold-chain burn-down forecasting, freezer-fossil analytics, and inline SVG charts."""

from __future__ import annotations

import datetime
import html
import math
import os
import tempfile
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .inventory_visualizer import (
    VALID_VISUAL_THEMES,
    compute_tube_volume_gauge,
    resolve_vessel_spec,
)
from .tube_inventory import TubeInventory, TubeRecord

_THEME_CHART_PALETTE: Dict[str, Dict[str, str]] = {
    "minimal-light": {"bg": "#FFFFFF", "ink": "#0F172A", "muted": "#64748B", "grid": "#E2E8F0", "accent": "#1D4ED8", "warn": "#D97706", "danger": "#DC2626", "ok": "#16A34A"},
    "minimal-slate": {"bg": "#0F172A", "ink": "#F8FAFC", "muted": "#94A3B8", "grid": "#334155", "accent": "#38BDF8", "warn": "#F59E0B", "danger": "#EF4444", "ok": "#22C55E"},
    "bench-paper": {"bg": "#FAF9F6", "ink": "#1C1917", "muted": "#78716C", "grid": "#E7E5E4", "accent": "#166534", "warn": "#B45309", "danger": "#B91C1C", "ok": "#15803D"},
    "colorblind-safe": {"bg": "#FFFFFF", "ink": "#111111", "muted": "#555555", "grid": "#D0D7DE", "accent": "#0072B2", "warn": "#E69F00", "danger": "#D55E00", "ok": "#009E73"},
}


@dataclass(frozen=True)
class BurnDownForecast:
    """Immutable consumption burn-down forecast for a single tube/reagent."""

    tube_id: str
    sample_name: str
    current_volume_ul: float
    dead_volume_ul: float
    usable_volume_ul: float
    daily_burn_rate_ul: float
    days_until_dead: Optional[float]
    summary: str
    points: Tuple[Tuple[float, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", tuple(self.points or ()))


@dataclass(frozen=True)
class FossilHeatmapReport:
    """Immutable cold-chain occupancy + freezer-fossil age bucket report."""

    total_tubes: int
    recent_under_6m: int
    aging_6_to_24m: int
    fossil_over_2y: int
    unknown_age: int
    unit_occupancy: Tuple[Tuple[str, float, int], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "unit_occupancy", tuple(self.unit_occupancy or ()))


@dataclass(frozen=True)
class FreezeThawPoint:
    tube_id: str
    sample_name: str
    freeze_thaw_cycles: int
    fill_fraction: float
    risk_level: str
    aliquot_recommended: bool


@dataclass(frozen=True)
class FreezeThawRiskMatrix:
    """Immutable freeze-thaw risk vs remaining volume scatter summary."""

    points: Tuple[FreezeThawPoint, ...] = ()
    danger_quadrant_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", tuple(self.points or ()))


@dataclass(frozen=True)
class ExpiryHorizonReport:
    """Immutable 30/60/90-day expiration & reorder timeline."""

    expired: Tuple[str, ...] = ()
    within_30_days: Tuple[str, ...] = ()
    within_60_days: Tuple[str, ...] = ()
    within_90_days: Tuple[str, ...] = ()
    beyond_90_days: int = 0
    unknown_expiry: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "expired", tuple(self.expired or ()))
        object.__setattr__(self, "within_30_days", tuple(self.within_30_days or ()))
        object.__setattr__(self, "within_60_days", tuple(self.within_60_days or ()))
        object.__setattr__(self, "within_90_days", tuple(self.within_90_days or ()))
        object.__setattr__(self, "unknown_expiry", tuple(self.unknown_expiry or ()))


def compute_burndown_forecast(
    tube: TubeRecord,
    usage_events_ul: Sequence[Tuple[float, float]] = (),
) -> BurnDownForecast:
    """Compute EWMA/linear reagent depletion forecast until dead volume.

    `usage_events_ul` is an optional sequence of `(day_offset, volume_ul_remaining)` or `(days_elapsed, consumed_ul)` pairs.
    When empty, estimates rate from `(initial_volume_ul - volume_ul) / age_days` if date_made is available.
    """
    _, _, dead_ul, _ = resolve_vessel_spec(tube.tube_type)
    cur_vol = max(0.0, float(tube.volume_ul if tube.volume_ul is not None else 0.0))
    usable = max(0.0, cur_vol - dead_ul)

    daily_rate = 0.0
    if len(usage_events_ul) >= 2:
        pts = sorted((float(d), float(v)) for d, v in usage_events_ul)
        n = len(pts)
        mean_x = sum(x for x, _ in pts) / float(n)
        mean_y = sum(y for _, y in pts) / float(n)
        denom = sum((x - mean_x) ** 2 for x, _ in pts)
        if denom > 1e-12:
            slope = sum((x - mean_x) * (y - mean_y) for x, y in pts) / denom
            if slope < 0.0:
                daily_rate = -slope
    elif len(usage_events_ul) == 1:
        days_e, cons = float(usage_events_ul[0][0]), float(usage_events_ul[0][1])
        if days_e > 0 and cons > 0:
            daily_rate = cons / days_e
    elif tube.initial_volume_ul and tube.initial_volume_ul > cur_vol and tube.date_made:
        try:
            made_dt = datetime.date.fromisoformat(tube.date_made[:10])
            age = max(1, (datetime.date.today() - made_dt).days)
            daily_rate = (float(tube.initial_volume_ul) - cur_vol) / float(age)
        except ValueError:
            pass

    if daily_rate > 1e-9:
        days_left = round(usable / daily_rate, 1)
        summary = f"{tube.sample_name} reaches {dead_ul:g} uL dead volume in ~{days_left:g} days"
        t_mid = round(days_left * 0.5, 2)
        t_end = round(max(t_mid, days_left), 2)
        pts_out = (
            (0.0, round(cur_vol, 3)),
            (t_mid, round(max(dead_ul, cur_vol - daily_rate * t_mid), 3)),
            (t_end, round(dead_ul, 3)),
        )
    else:
        days_left = None
        summary = f"{tube.sample_name}: stable ({usable:g} uL usable above {dead_ul:g} uL dead vol)"
        pts_out = ((0.0, round(cur_vol, 3)), (30.0, round(cur_vol, 3)))

    return BurnDownForecast(
        tube_id=tube.tube_id,
        sample_name=tube.sample_name,
        current_volume_ul=round(cur_vol, 3),
        dead_volume_ul=round(dead_ul, 3),
        usable_volume_ul=round(usable, 3),
        daily_burn_rate_ul=round(daily_rate, 4),
        days_until_dead=days_left,
        summary=summary,
        points=pts_out,
    )


def compute_freezer_fossil_heatmap(
    inventory: TubeInventory,
    reference_date: Optional[datetime.date] = None,
) -> FossilHeatmapReport:
    """Bucket tubes by age (<6 mo, 6-24 mo, >2 yr) and compute per-unit occupancy."""
    today = reference_date or datetime.date.today()
    recent = 0
    aging = 0
    fossil = 0
    unknown = 0

    for tube in inventory.tubes:
        date_str = tube.date_made or (tube.custom_fields_dict().get("last_accessed") if hasattr(tube, "custom_fields_dict") else None)
        if not date_str:
            unknown += 1
            continue
        try:
            d = datetime.date.fromisoformat(str(date_str)[:10])
        except ValueError:
            unknown += 1
            continue
        age_days = (today - d).days
        if age_days < 180:
            recent += 1
        elif age_days <= 730:
            aging += 1
        else:
            fossil += 1

    unit_occ: List[Tuple[str, float, int]] = []
    unit_boxes: Dict[str, Tuple[int, int]] = {}
    box_to_unit = {b.box_id: (b.freezer_name or "Freezer") for b in inventory.boxes}
    for b in inventory.boxes:
        uname = b.freezer_name or "Freezer"
        occ, tot = unit_boxes.get(uname, (0, 0))
        btubes = sum(1 for t in inventory.tubes if t.box_id == b.box_id)
        unit_boxes[uname] = (occ + btubes, tot + b.rows * b.cols)
    for uname, (occ, tot) in sorted(unit_boxes.items()):
        pct = round((occ / float(tot)) * 100.0, 1) if tot > 0 else 0.0
        unit_occ.append((uname, pct, occ))

    return FossilHeatmapReport(
        total_tubes=len(inventory.tubes),
        recent_under_6m=recent,
        aging_6_to_24m=aging,
        fossil_over_2y=fossil,
        unknown_age=unknown,
        unit_occupancy=tuple(unit_occ),
    )


def compute_freeze_thaw_risk_matrix(inventory: TubeInventory) -> FreezeThawRiskMatrix:
    """Evaluate freeze-thaw cycle count vs remaining fill fraction to spot aliquoting needs."""
    pts: List[FreezeThawPoint] = []
    danger_count = 0
    for tube in inventory.tubes:
        g = compute_tube_volume_gauge(tube)
        in_danger = (g.freeze_thaw_cycles >= 2 and g.fill_fraction >= 0.4) or g.freeze_thaw_risk in ("warn", "critical")
        if in_danger:
            danger_count += 1
        pts.append(
            FreezeThawPoint(
                tube_id=tube.tube_id,
                sample_name=tube.sample_name,
                freeze_thaw_cycles=g.freeze_thaw_cycles,
                fill_fraction=round(g.fill_fraction, 3),
                risk_level=g.freeze_thaw_risk,
                aliquot_recommended=in_danger,
            )
        )
    return FreezeThawRiskMatrix(points=tuple(pts), danger_quadrant_count=danger_count)


def compute_expiry_horizon(
    inventory: TubeInventory,
    reference_date: Optional[datetime.date] = None,
) -> ExpiryHorizonReport:
    """Group expiring inventory into Expired, <=30d, <=60d, <=90d, >90d, and Unknown."""
    today = reference_date or datetime.date.today()
    exp: List[str] = []
    d30: List[str] = []
    d60: List[str] = []
    d90: List[str] = []
    beyond = 0
    unknown: List[str] = []

    for tube in inventory.tubes:
        if not tube.expiration_date:
            unknown.append(tube.tube_id)
            continue
        try:
            ed = datetime.date.fromisoformat(tube.expiration_date[:10])
        except ValueError:
            unknown.append(tube.tube_id)
            continue
        delta = (ed - today).days
        if delta < 0:
            exp.append(tube.tube_id)
        elif delta <= 30:
            d30.append(tube.tube_id)
        elif delta <= 60:
            d60.append(tube.tube_id)
        elif delta <= 90:
            d90.append(tube.tube_id)
        else:
            beyond += 1

    return ExpiryHorizonReport(
        expired=tuple(exp),
        within_30_days=tuple(d30),
        within_60_days=tuple(d60),
        within_90_days=tuple(d90),
        beyond_90_days=beyond,
        unknown_expiry=tuple(unknown),
    )


def render_burndown_chart_svg(
    forecast: BurnDownForecast,
    theme: str = "minimal-light",
    width: int = 440,
    height: int = 200,
) -> str:
    """Render a zero-dependency theme-aware inline SVG burn-down trend chart."""
    pal = _THEME_CHART_PALETTE.get(theme if theme in VALID_VISUAL_THEMES else "minimal-light", _THEME_CHART_PALETTE["minimal-light"])
    pts = forecast.points or ((0.0, forecast.current_volume_ul), (30.0, forecast.current_volume_ul))
    max_x = max(1.0, max(p[0] for p in pts))
    max_y = max(1.0, max(p[1] for p in pts) * 1.15, forecast.dead_volume_ul * 2.0)

    pad_l, pad_r, pad_t, pad_b = 46, 16, 28, 30
    plot_w = max(40, width - pad_l - pad_r)
    plot_h = max(40, height - pad_t - pad_b)

    poly_coords = []
    for dx, vy in pts:
        sx = pad_l + (dx / max_x) * plot_w
        sy = pad_t + plot_h - (vy / max_y) * plot_h
        poly_coords.append(f"{sx:.1f},{sy:.1f}")
    dead_y = pad_t + plot_h - (forecast.dead_volume_ul / max_y) * plot_h

    title_txt = html.escape(forecast.summary)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{title_txt}">'
        f"<title>{title_txt}</title>"
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="6" fill="{pal["bg"]}" stroke="{pal["grid"]}" stroke-width="1"/>'
        f'<text x="{pad_l}" y="18" font-size="11" font-weight="700" fill="{pal["ink"]}">{title_txt}</text>'
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + plot_h}" stroke="{pal["muted"]}" stroke-width="1"/>'
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{pad_l + plot_w}" y2="{pad_t + plot_h}" stroke="{pal["muted"]}" stroke-width="1"/>'
        f'<line x1="{pad_l}" y1="{dead_y:.1f}" x2="{pad_l + plot_w}" y2="{dead_y:.1f}" stroke="{pal["danger"]}" stroke-width="1" stroke-dasharray="4 3"/>'
        f'<polyline fill="none" stroke="{pal["accent"]}" stroke-width="2.2" points="{" ".join(poly_coords)}"/>'
        f'<text x="{pad_l}" y="{height - 8}" font-size="9" fill="{pal["muted"]}">Day 0</text>'
        f'<text x="{pad_l + plot_w - 40}" y="{height - 8}" font-size="9" fill="{pal["muted"]}">Day {int(round(max_x))}</text>'
        f"</svg>"
    )


def _select_focus_tube(inventory: TubeInventory, tube_id: Optional[str] = None) -> TubeRecord:
    if tube_id:
        for t in inventory.tubes:
            if t.tube_id == tube_id:
                return t
    if not inventory.tubes:
        return TubeRecord(tube_id="EMPTY", sample_name="Sample", volume_ul=0.0)
    scored = []
    for idx, t in enumerate(inventory.tubes):
        cur = float(t.volume_ul if t.volume_ul is not None else 0.0)
        consumed = max(0.0, float(t.initial_volume_ul or cur) - cur)
        ft = int(t.freeze_thaw_cycles or 0)
        is_active = 1 if cur > 0.0 else 0
        scored.append(((is_active, consumed, ft, -idx), t))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def render_analytics_svg_bundle(
    inventory: TubeInventory,
    theme: str = "minimal-light",
    tube_id: Optional[str] = None,
) -> Dict[str, str]:
    """Generate all 4 theme-aware inline SVG analytics panels with Python stdlib only."""
    pal = _THEME_CHART_PALETTE.get(theme if theme in VALID_VISUAL_THEMES else "minimal-light", _THEME_CHART_PALETTE["minimal-light"])
    fossil = compute_freezer_fossil_heatmap(inventory)
    ft_matrix = compute_freeze_thaw_risk_matrix(inventory)
    horizon = compute_expiry_horizon(inventory)

    focus_tube = _select_focus_tube(inventory, tube_id=tube_id)
    burndown_svg = render_burndown_chart_svg(compute_burndown_forecast(focus_tube), theme=theme)

    # Freezer-fossil age bar SVG
    total_f = max(1, fossil.recent_under_6m + fossil.aging_6_to_24m + fossil.fossil_over_2y + fossil.unknown_age)
    bars = [
        ("<6 mo", fossil.recent_under_6m, pal["ok"]),
        ("6-24 mo", fossil.aging_6_to_24m, pal["warn"]),
        (">2 yr (Fossil)", fossil.fossil_over_2y, pal["danger"]),
        ("Unknown", fossil.unknown_age, pal["muted"]),
    ]
    bar_els = []
    for idx, (lbl, cnt, col) in enumerate(bars):
        bw = max(2.0, (cnt / float(total_f)) * 220.0)
        y = 34 + idx * 32
        bar_els.append(
            f'<text x="12" y="{y + 13}" font-size="10" fill="{pal["ink"]}">{html.escape(lbl)}</text>'
            f'<rect x="115" y="{y}" width="{bw:.1f}" height="18" rx="3" fill="{col}"/>'
            f'<text x="{120 + bw:.1f}" y="{y + 13}" font-size="10" fill="{pal["ink"]}">{cnt}</text>'
        )
    fossil_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 175" role="img" aria-label="Freezer Fossil Age Heatmap">'
        f'<rect x="0" y="0" width="400" height="175" rx="6" fill="{pal["bg"]}" stroke="{pal["grid"]}"/>'
        f'<text x="12" y="20" font-size="11" font-weight="700" fill="{pal["ink"]}">Freezer Fossil Age Buckets ({fossil.total_tubes} tubes)</text>'
        + "".join(bar_els)
        + "</svg>"
    )

    # Freeze-thaw scatter SVG (dynamic X scale up to max F/T cycles, zero silent clipping)
    dots = []
    pts_all = ft_matrix.points
    max_ft_axis = max([10] + [pt.freeze_thaw_cycles for pt in pts_all]) if pts_all else 10
    for pt in pts_all:
        cx = 40.0 + (pt.freeze_thaw_cycles / float(max_ft_axis)) * 320.0
        cy = 140.0 - max(0.0, min(1.0, pt.fill_fraction)) * 100.0
        dot_col = pal["danger"] if pt.aliquot_recommended else pal["accent"]
        dots.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="{dot_col}" fill-opacity="0.85"/>')
    ft_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 175" role="img" aria-label="Freeze-Thaw Risk Scatter">'
        f'<rect x="0" y="0" width="400" height="175" rx="6" fill="{pal["bg"]}" stroke="{pal["grid"]}"/>'
        f'<text x="12" y="20" font-size="11" font-weight="700" fill="{pal["ink"]}">Freeze-Thaw vs Volume Risk (Danger: {ft_matrix.danger_quadrant_count}, n={len(pts_all)})</text>'
        f'<line x1="40" y1="35" x2="40" y2="140" stroke="{pal["muted"]}"/>'
        f'<line x1="40" y1="140" x2="375" y2="140" stroke="{pal["muted"]}"/>'
        f'<text x="40" y="162" font-size="9" fill="{pal["muted"]}">0</text>'
        f'<text x="355" y="162" font-size="9" fill="{pal["muted"]}">{max_ft_axis} F/T</text>'
        + "".join(dots)
        + "</svg>"
    )

    # Expiry horizon bar SVG (including Unknown Expiry bucket)
    exp_bars = [
        ("Expired", len(horizon.expired), pal["danger"]),
        ("<=30d", len(horizon.within_30_days), pal["warn"]),
        ("<=60d", len(horizon.within_60_days), pal["accent"]),
        ("<=90d", len(horizon.within_90_days), pal["ok"]),
        ("Unknown", len(horizon.unknown_expiry), pal["muted"]),
    ]
    max_exp = max(1, max(c for _, c, _ in exp_bars))
    exp_els = []
    for idx, (lbl, cnt, col) in enumerate(exp_bars):
        bw = max(2.0, (cnt / float(max_exp)) * 220.0)
        y = 32 + idx * 27
        exp_els.append(
            f'<text x="12" y="{y + 12}" font-size="10" fill="{pal["ink"]}">{html.escape(lbl)}</text>'
            f'<rect x="95" y="{y}" width="{bw:.1f}" height="16" rx="3" fill="{col}"/>'
            f'<text x="{100 + bw:.1f}" y="{y + 12}" font-size="10" fill="{pal["ink"]}">{cnt}</text>'
        )
    expiry_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 175" role="img" aria-label="30/60/90-Day Expiry Horizon">'
        f'<rect x="0" y="0" width="400" height="175" rx="6" fill="{pal["bg"]}" stroke="{pal["grid"]}"/>'
        f'<text x="12" y="20" font-size="11" font-weight="700" fill="{pal["ink"]}">Expiration &amp; Reorder Horizon</text>'
        + "".join(exp_els)
        + "</svg>"
    )

    return {
        "burndown_svg": burndown_svg,
        "fossil_svg": fossil_svg,
        "freeze_thaw_svg": ft_svg,
        "expiry_svg": expiry_svg,
    }


def export_analytics_png(
    inventory: TubeInventory,
    output_path: str,
    theme: str = "minimal-light",
    tube_id: Optional[str] = None,
) -> str:
    """Export 300 DPI 4-panel analytics summary PNG/PDF using optional matplotlib ([viz])."""
    try:
        import matplotlib  # type: ignore
        matplotlib.use("Agg", force=False)
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "High-DPI analytics export requires optional extras: pip install 'biolabcalc[viz]'"
        ) from exc

    fossil = compute_freezer_fossil_heatmap(inventory)
    horizon = compute_expiry_horizon(inventory)
    ft_matrix = compute_freeze_thaw_risk_matrix(inventory)
    focus_tube = _select_focus_tube(inventory, tube_id=tube_id)
    forecast = compute_burndown_forecast(focus_tube)
    pal = _THEME_CHART_PALETTE.get(theme if theme in VALID_VISUAL_THEMES else "minimal-light", _THEME_CHART_PALETTE["minimal-light"])

    target = os.path.abspath(output_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    def _style_ax(ax_obj: Any, title_txt: str) -> None:
        ax_obj.set_facecolor(pal["bg"])
        ax_obj.set_title(title_txt, color=pal["ink"], fontsize=10, fontweight="bold")
        ax_obj.tick_params(colors=pal["ink"], labelsize=8)
        for spine in ax_obj.spines.values():
            spine.set_edgecolor(pal["grid"])

    fig = plt.figure(figsize=(10.0, 7.6), dpi=300, facecolor=pal["bg"])
    try:
        # Panel 1: Burn-down forecast
        ax1 = fig.add_subplot(221)
        _style_ax(ax1, f"Burn-Down: {forecast.sample_name[:28]}")
        xs = [p[0] for p in forecast.points] or [0.0, 30.0]
        ys = [p[1] for p in forecast.points] or [forecast.current_volume_ul, forecast.current_volume_ul]
        ax1.plot(xs, ys, color=pal["accent"], linewidth=2.0)
        ax1.axhline(forecast.dead_volume_ul, color=pal["danger"], linestyle="--", linewidth=1.2)
        ax1.set_xlabel("Days", color=pal["muted"], fontsize=8)
        ax1.set_ylabel("Volume (uL)", color=pal["muted"], fontsize=8)

        # Panel 2: Freezer Fossil Age Buckets
        ax2 = fig.add_subplot(222)
        _style_ax(ax2, f"Freezer Fossil Age ({fossil.total_tubes} tubes)")
        ax2.bar(
            ["<6m", "6-24m", ">2y", "Unknown"],
            [fossil.recent_under_6m, fossil.aging_6_to_24m, fossil.fossil_over_2y, fossil.unknown_age],
            color=[pal["ok"], pal["warn"], pal["danger"], pal["muted"]],
        )

        # Panel 3: Freeze-Thaw vs Fill Fraction Risk
        ax3 = fig.add_subplot(223)
        _style_ax(ax3, f"Freeze-Thaw Risk (Danger: {ft_matrix.danger_quadrant_count})")
        if ft_matrix.points:
            ft_x = [p.freeze_thaw_cycles for p in ft_matrix.points]
            ft_y = [p.fill_fraction * 100.0 for p in ft_matrix.points]
            ft_c = [pal["danger"] if p.aliquot_recommended else pal["accent"] for p in ft_matrix.points]
            ax3.scatter(ft_x, ft_y, c=ft_c, s=28, alpha=0.85)
        ax3.set_xlabel("Freeze-Thaw Cycles", color=pal["muted"], fontsize=8)
        ax3.set_ylabel("Fill (%)", color=pal["muted"], fontsize=8)

        # Panel 4: Expiry Horizon (incl. Unknown)
        ax4 = fig.add_subplot(224)
        _style_ax(ax4, "Expiry & Reorder Horizon")
        ax4.bar(
            ["Expired", "<=30d", "<=60d", "<=90d", "Unknown"],
            [
                len(horizon.expired),
                len(horizon.within_30_days),
                len(horizon.within_60_days),
                len(horizon.within_90_days),
                len(horizon.unknown_expiry),
            ],
            color=[pal["danger"], pal["warn"], pal["accent"], pal["ok"], pal["muted"]],
        )

        fig.tight_layout()
        ext = os.path.splitext(target)[1].lower().lstrip(".") or "png"
        fd, tmp_out = tempfile.mkstemp(prefix=".blc_apng_", suffix=f".{ext}", dir=parent or ".")
        try:
            with os.fdopen(fd, "wb") as handle:
                fig.savefig(handle, format=ext, dpi=300, facecolor=pal["bg"])
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_out, target)
        except Exception:
            if os.path.exists(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
            raise
    finally:
        plt.close(fig)
    return target
