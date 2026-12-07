#!/usr/bin/env python3
"""Automated GitHub clone/view traffic aggregator and SVG growth chart renderer.

Uses only the Python 3.8+ standard library (`urllib.request`, `json`, `xml.etree`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
import os
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence
import urllib.error
import urllib.request


def _atomic_write_text(path: str, content: str) -> None:
    """Atomically write UTF-8 text via sibling temporary file + fsync + os.replace."""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, abs_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def fetch_github_traffic_endpoint(
    repo: str,
    endpoint: str,
    token: str,
    opener: Optional[Any] = None,
) -> Dict[str, Any]:
    """Fetch `/traffic/clones` or `/traffic/views` from GitHub REST API v3."""
    if "/" not in repo:
        raise ValueError(f"Repository must be 'owner/name' (got {repo!r}).")
    if endpoint not in ("clones", "views"):
        raise ValueError(f"Unsupported traffic endpoint {endpoint!r}.")
    if not token or not str(token).strip():
        raise ValueError("GitHub traffic token must be non-empty.")

    url = f"https://api.github.com/repos/{repo}/traffic/{endpoint}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token.strip()}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "BioLabCalc-Traffic-Tracker/1.0",
        },
        method="GET",
    )
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    with open_fn(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"Unexpected JSON payload type from {url}.")
    return parsed


def _normalize_iso_day(ts: str) -> str:
    day = str(ts or "").strip()[:10]
    datetime.strptime(day, "%Y-%m-%d")
    return day


def merge_daily_history(
    history: Optional[Dict[str, Any]],
    clones_payload: Optional[Dict[str, Any]] = None,
    views_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge 14-day rolling GitHub traffic buckets idempotently using max() per ISO date."""
    state: Dict[str, Any] = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "days": {},
    }
    if isinstance(history, dict) and isinstance(history.get("days"), dict):
        for day_key, metrics in history["days"].items():
            if not isinstance(metrics, dict):
                continue
            day = _normalize_iso_day(str(day_key))
            state["days"][day] = {
                "clones": max(0, int(metrics.get("clones", 0))),
                "unique_cloners": max(0, int(metrics.get("unique_cloners", 0))),
                "views": max(0, int(metrics.get("views", 0))),
                "unique_visitors": max(0, int(metrics.get("unique_visitors", 0))),
            }

    days: Dict[str, Dict[str, int]] = state["days"]

    if clones_payload and isinstance(clones_payload.get("clones"), list):
        for entry in clones_payload["clones"]:
            if not isinstance(entry, dict) or "timestamp" not in entry:
                continue
            day = _normalize_iso_day(entry["timestamp"])
            bucket = days.setdefault(
                day, {"clones": 0, "unique_cloners": 0, "views": 0, "unique_visitors": 0}
            )
            bucket["clones"] = max(bucket["clones"], max(0, int(entry.get("count", 0))))
            bucket["unique_cloners"] = max(bucket["unique_cloners"], max(0, int(entry.get("uniques", 0))))

    if views_payload and isinstance(views_payload.get("views"), list):
        for entry in views_payload["views"]:
            if not isinstance(entry, dict) or "timestamp" not in entry:
                continue
            day = _normalize_iso_day(entry["timestamp"])
            bucket = days.setdefault(
                day, {"clones": 0, "unique_cloners": 0, "views": 0, "unique_visitors": 0}
            )
            bucket["views"] = max(bucket["views"], max(0, int(entry.get("count", 0))))
            bucket["unique_visitors"] = max(bucket["unique_visitors"], max(0, int(entry.get("uniques", 0))))

    state["days"] = dict(sorted(days.items(), key=lambda kv: kv[0]))
    return state


def compute_cumulative_series(history: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build strictly chronological, monotonically non-decreasing cumulative daily series."""
    raw_days = history.get("days", {}) if isinstance(history, dict) else {}
    ordered_dates = sorted(raw_days.keys())
    series: List[Dict[str, Any]] = []
    cum_clones = 0
    cum_uniques = 0
    cum_views = 0
    cum_visitors = 0

    for day in ordered_dates:
        m = raw_days[day]
        d_clones = max(0, int(m.get("clones", 0)))
        d_uniques = max(0, int(m.get("unique_cloners", 0)))
        d_views = max(0, int(m.get("views", 0)))
        d_visitors = max(0, int(m.get("unique_visitors", 0)))

        cum_clones += d_clones
        cum_uniques += d_uniques
        cum_views += d_views
        cum_visitors += d_visitors

        series.append(
            {
                "date": day,
                "daily_clones": d_clones,
                "daily_unique_cloners": d_uniques,
                "daily_views": d_views,
                "daily_unique_visitors": d_visitors,
                "total_clones": cum_clones,
                "total_unique_cloners": cum_uniques,
                "total_views": cum_views,
                "total_unique_visitors": cum_visitors,
            }
        )
    return series


def build_shields_badges(series: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Generate Shields.io Endpoint JSON schemas for clones, unique cloners, and views."""
    latest = series[-1] if series else {}
    total_clones = int(latest.get("total_clones", 0))
    total_uniques = int(latest.get("total_unique_cloners", 0))
    total_views = int(latest.get("total_views", 0))

    return {
        "clones.json": {
            "schemaVersion": 1,
            "label": "Total Clones",
            "message": f"{total_clones:,}",
            "color": "2563eb",
            "namedLogo": "github",
        },
        "unique_cloners.json": {
            "schemaVersion": 1,
            "label": "Unique Cloners",
            "message": f"{total_uniques:,}",
            "color": "059669",
            "namedLogo": "github",
        },
        "views.json": {
            "schemaVersion": 1,
            "label": "Repo Views",
            "message": f"{total_views:,}",
            "color": "7c3aed",
            "namedLogo": "github",
        },
    }


def _select_tick_indices(total_points: int, max_ticks: int = 7) -> List[int]:
    if total_points <= 0:
        return []
    if total_points <= max_ticks:
        return list(range(total_points))
    step = (total_points - 1) / float(max_ticks - 1)
    indices = sorted({min(total_points - 1, int(round(i * step))) for i in range(max_ticks)})
    if indices[0] != 0:
        indices[0] = 0
    if indices[-1] != total_points - 1:
        indices[-1] = total_points - 1
    return indices


def render_cumulative_chart_svg(
    series: Sequence[Dict[str, Any]],
    dark_mode: bool = False,
    title: str = "BioLabCalc Cumulative Total Clones Over Time",
) -> str:
    """Render valid XML SVG cumulative growth line/area chart supporting 0, 1, and 365+ days."""
    width = 760
    height = 300
    pad_left = 68
    pad_right = 28
    pad_top = 48
    pad_bottom = 48
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    if dark_mode:
        bg = "#0f172a"
        border = "#1e293b"
        text_primary = "#f8fafc"
        text_muted = "#94a3b8"
        grid = "#1e293b"
        line_color = "#38bdf8"
        fill_color = "rgba(56, 189, 248, 0.16)"
    else:
        bg = "#ffffff"
        border = "#e2e8f0"
        text_primary = "#0f172a"
        text_muted = "#64748b"
        grid = "#f1f5f9"
        line_color = "#2563eb"
        fill_color = "rgba(37, 99, 235, 0.12)"

    esc_title = html.escape(title)
    parts: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{esc_title}">',
        f'  <rect x="0" y="0" width="{width}" height="{height}" rx="10" fill="{bg}" stroke="{border}" stroke-width="1"/>',
        f'  <text x="{pad_left}" y="28" font-family="system-ui,-apple-system,sans-serif" font-size="14" font-weight="700" fill="{text_primary}">{esc_title}</text>',
    ]

    if not series:
        parts.append(
            f'  <text x="{width / 2:.1f}" y="{height / 2:.1f}" text-anchor="middle" '
            f'font-family="system-ui,-apple-system,sans-serif" font-size="13" fill="{text_muted}">'
            "No traffic history recorded yet</text>"
        )
        parts.append("</svg>")
        return "\n".join(parts)

    latest_total = int(series[-1]["total_clones"])
    max_y = max(1, latest_total)
    y_max_scaled = max(1.0, max_y * 1.1)

    # Horizontal grid lines (4 intervals)
    for k in range(5):
        frac = k / 4.0
        y_val = y_max_scaled * (1.0 - frac)
        py = pad_top + frac * plot_h
        parts.append(f'  <line x1="{pad_left}" y1="{py:.1f}" x2="{width - pad_right}" y2="{py:.1f}" stroke="{grid}" stroke-width="1"/>')
        parts.append(
            f'  <text x="{pad_left - 8}" y="{py + 4:.1f}" text-anchor="end" '
            f'font-family="monospace" font-size="10" fill="{text_muted}">{int(round(y_val)):,}</text>'
        )

    parts.append(
        f'  <text x="{width - pad_right}" y="28" text-anchor="end" '
        f'font-family="monospace" font-size="12" font-weight="700" fill="{line_color}">Total: {latest_total:,}</text>'
    )

    n = len(series)
    coords: List[tuple[float, float]] = []
    for idx, pt in enumerate(series):
        if n == 1:
            px = pad_left + plot_w * 0.5
        else:
            px = pad_left + (idx / float(n - 1)) * plot_w
        py = pad_top + plot_h - (float(pt["total_clones"]) / y_max_scaled) * plot_h
        coords.append((px, py))

    if n >= 2:
        poly_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
        area_pts = f"{coords[0][0]:.1f},{pad_top + plot_h:.1f} {poly_pts} {coords[-1][0]:.1f},{pad_top + plot_h:.1f}"
        parts.append(f'  <polygon points="{area_pts}" fill="{fill_color}"/>')
        parts.append(f'  <polyline fill="none" stroke="{line_color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{poly_pts}"/>')
        # Highlight start and end markers
        for cx, cy in (coords[0], coords[-1]):
            parts.append(f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="4" fill="{line_color}"/>')
    else:
        cx, cy = coords[0]
        parts.append(f'  <circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="{line_color}"/>')

    # Thinned X-axis ticks (safe across 1 day and 400+ days)
    tick_indices = _select_tick_indices(n, max_ticks=7)
    for t_idx in tick_indices:
        tx = coords[t_idx][0]
        lbl = html.escape(str(series[t_idx]["date"]))
        parts.append(f'  <line x1="{tx:.1f}" y1="{pad_top + plot_h}" x2="{tx:.1f}" y2="{pad_top + plot_h + 5}" stroke="{text_muted}" stroke-width="1"/>')
        parts.append(
            f'  <text x="{tx:.1f}" y="{pad_top + plot_h + 20}" text-anchor="middle" '
            f'font-family="monospace" font-size="10" fill="{text_muted}">{lbl}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def update_traffic_artifacts(
    history_path: str,
    badges_dir: str,
    clones_payload: Optional[Dict[str, Any]] = None,
    views_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge API payloads into history JSON, compute cumulative series, and write JSON/SVG outputs."""
    existing: Optional[Dict[str, Any]] = None
    if os.path.isfile(history_path):
        with open(history_path, "r", encoding="utf-8") as handle:
            existing = json.load(handle)

    merged = merge_daily_history(existing, clones_payload=clones_payload, views_payload=views_payload)
    series = compute_cumulative_series(merged)
    badges = build_shields_badges(series)

    _atomic_write_text(history_path, json.dumps(merged, indent=2) + "\n")
    os.makedirs(badges_dir, exist_ok=True)
    for fname, payload in badges.items():
        _atomic_write_text(os.path.join(badges_dir, fname), json.dumps(payload, indent=2) + "\n")

    light_svg = render_cumulative_chart_svg(series, dark_mode=False)
    dark_svg = render_cumulative_chart_svg(series, dark_mode=True)
    _atomic_write_text(os.path.join(badges_dir, "clones_chart.svg"), light_svg)
    _atomic_write_text(os.path.join(badges_dir, "clones_chart_dark.svg"), dark_svg)

    return {"history": merged, "series": series, "badges": badges}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Update GitHub clone/view traffic history, Shields.io JSON badges, and cumulative SVGs.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "kabe89/BioLabCalc"), help="GitHub owner/repo")
    parser.add_argument("--history", default="traffic_history.json", help="Path to persistent traffic_history.json")
    parser.add_argument("--badges-dir", default="badges", help="Output directory for JSON badges and SVG charts")
    parser.add_argument("--offline", action="store_true", help="Rebuild charts/badges strictly from existing traffic_history.json")
    args = parser.parse_args(argv)

    clones_data: Optional[Dict[str, Any]] = None
    views_data: Optional[Dict[str, Any]] = None
    token = os.environ.get("TRAFFIC_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""

    if not args.offline:
        if not token.strip():
            print("[SKIP] TRAFFIC_TOKEN / GITHUB_TOKEN not set; skipping remote fetch.")
            return 0
        clones_data = fetch_github_traffic_endpoint(args.repo, "clones", token)
        views_data = fetch_github_traffic_endpoint(args.repo, "views", token)

    out = update_traffic_artifacts(
        history_path=args.history,
        badges_dir=args.badges_dir,
        clones_payload=clones_data,
        views_payload=views_data,
    )
    print(f"[OK] Traffic stats updated ({len(out['series'])} daily buckets).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
