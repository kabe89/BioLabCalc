"""Pure-Python cold-chain burn-down forecasting, freezer-fossil analytics, and inline SVG charts."""

from __future__ import annotations

import datetime
import html
import math
import os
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

    def __post_init__(self) -> None:
        object.__setattr__(self, "expired", tuple(self.expired or ()))
        object.__setattr__(self, "within_30_days", tuple(self.within_30_days or ()))
        object.__setattr__(self, "within_60_days", tuple(self.within_60_days or ()))
        object.__setattr__(self, "within_90_days", tuple(self.within_90_days or ()))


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
        dx = pts[-1][0] - pts[0][0]
        dv = pts[0][1] - pts[-1][1]
        if dx > 0 and dv > 0:
            daily_rate = dv / dx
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
        proj_days = min(max(7.0, days_left * 1.25), 365.0)
        pts_out = (
            (0.0, round(cur_vol, 3)),
            (round(proj_days * 0.5, 2), round(max(dead_ul, cur_vol - daily_rate * proj_days * 0.5), 3)),
            (round(days_left, 2), round(dead_ul, 3)),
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
    """Group expiring inventory into Expired, <=30d, <=60d, <=90d, and >90d."""
    today = reference_date or datetime.date.today()
    exp: List[str] = []
    d30: List[str] = []
    d60: List[str] = []
    d90: List[str] = []
    beyond = 0

    for tube in inventory.tubes:
        if not tube.expiration_date:
            beyond += 1
            continue
        try:
            ed = datetime.date.fromisoformat(tube.expiration_date[:10])
        except ValueError:
            beyond += 1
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


def render_analytics_svg_bundle(
    inventory: TubeInventory,
    theme: str = "minimal-light",
) -> Dict[str, str]:
    """Generate all 4 theme-aware inline SVG analytics panels with Python stdlib only."""
    pal = _THEME_CHART_PALETTE.get(theme if theme in VALID_VISUAL_THEMES else "minimal-light", _THEME_CHART_PALETTE["minimal-light"])
    fossil = compute_freezer_fossil_heatmap(inventory)
    ft_matrix = compute_freeze_thaw_risk_matrix(inventory)
    horizon = compute_expiry_horizon(inventory)

    first_tube = inventory.tubes[0] if inventory.tubes else TubeRecord(tube_id="EMPTY", sample_name="Sample", volume_ul=0.0)
    burndown_svg = render_burndown_chart_svg(compute_burndown_forecast(first_tube), theme=theme)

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

    # Freeze-thaw scatter SVG
    dots = []
    for pt in ft_matrix.points[:150]:
        cx = 40.0 + min(10, pt.freeze_thaw_cycles) * 32.0
        cy = 140.0 - max(0.0, min(1.0, pt.fill_fraction)) * 100.0
        dot_col = pal["danger"] if pt.aliquot_recommended else pal["accent"]
        dots.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="{dot_col}" fill-opacity="0.85"/>')
    ft_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 175" role="img" aria-label="Freeze-Thaw Risk Scatter">'
        f'<rect x="0" y="0" width="400" height="175" rx="6" fill="{pal["bg"]}" stroke="{pal["grid"]}"/>'
        f'<text x="12" y="20" font-size="11" font-weight="700" fill="{pal["ink"]}">Freeze-Thaw vs Volume Risk (Danger: {ft_matrix.danger_quadrant_count})</text>'
        f'<line x1="40" y1="35" x2="40" y2="140" stroke="{pal["muted"]}"/>'
        f'<line x1="40" y1="140" x2="375" y2="140" stroke="{pal["muted"]}"/>'
        + "".join(dots)
        + "</svg>"
    )

    # Expiry horizon bar SVG
    exp_bars = [
        ("Expired", len(horizon.expired), pal["danger"]),
        ("<=30d", len(horizon.within_30_days), pal["warn"]),
        ("<=60d", len(horizon.within_60_days), pal["accent"]),
        ("<=90d", len(horizon.within_90_days), pal["ok"]),
    ]
    max_exp = max(1, max(c for _, c, _ in exp_bars))
    exp_els = []
    for idx, (lbl, cnt, col) in enumerate(exp_bars):
        bw = max(2.0, (cnt / float(max_exp)) * 220.0)
        y = 34 + idx * 32
        exp_els.append(
            f'<text x="12" y="{y + 13}" font-size="10" fill="{pal["ink"]}">{html.escape(lbl)}</text>'
            f'<rect x="95" y="{y}" width="{bw:.1f}" height="18" rx="3" fill="{col}"/>'
            f'<text x="{100 + bw:.1f}" y="{y + 13}" font-size="10" fill="{pal["ink"]}">{cnt}</text>'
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
) -> str:
    """Export 300 DPI multi-panel analytics summary PNG/PDF using optional matplotlib ([viz])."""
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
    pal = _THEME_CHART_PALETTE.get(theme if theme in VALID_VISUAL_THEMES else "minimal-light", _THEME_CHART_PALETTE["minimal-light"])

    target = os.path.abspath(output_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    fig = plt.figure(figsize=(9.0, 4.2), dpi=300)
    try:
        ax1 = fig.add_subplot(121)
        ax1.bar(
            ["<6m", "6-24m", ">2y", "Unknown"],
            [fossil.recent_under_6m, fossil.aging_6_to_24m, fossil.fossil_over_2y, fossil.unknown_age],
            color=[pal["ok"], pal["warn"], pal["danger"], pal["muted"]],
        )
        ax1.set_title("Freezer Fossil Age Buckets")
        ax2 = fig.add_subplot(122)
        ax2.bar(
            ["Expired", "<=30d", "<=60d", "<=90d"],
            [len(horizon.expired), len(horizon.within_30_days), len(horizon.within_60_days), len(horizon.within_90_days)],
            color=[pal["danger"], pal["warn"], pal["accent"], pal["ok"]],
        )
        ax2.set_title("Expiry Horizon")
        fig.tight_layout()
        fig.savefig(target, dpi=300)
    finally:
        plt.close(fig)
    return target
