"""1D gel & Western blot densitometry quantification and Bio-Rad image integration."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Any, List, Optional, Sequence, Tuple, Union

from .dose_response import _validate_finite_sequence, _validate_positive_scalar
from .eln.parsers.biorad_parser import BioRadImage, BioRadParser
from .stats_qc import WelchTTestResult, welch_t_test


@dataclass(frozen=True)
class BandQuantification:
    """Immutable single-band integrated optical density quantification."""

    band_index: int
    start_idx: int
    end_idx: int
    peak_idx: int
    peak_height: float
    integrated_optical_density: float
    lane_fraction_pct: float
    saturated: bool


@dataclass(frozen=True)
class LaneDensitometryResult:
    """Immutable 1D lane baseline-subtracted band quantification."""

    raw_profile: Tuple[float, ...]
    baseline: Tuple[float, ...]
    corrected_profile: Tuple[float, ...]
    bands: Tuple[BandQuantification, ...]
    total_iod: float
    saturation_warning: bool
    baseline_method: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw_profile", tuple(float(v) for v in self.raw_profile))
        object.__setattr__(self, "baseline", tuple(float(v) for v in self.baseline))
        object.__setattr__(self, "corrected_profile", tuple(float(v) for v in self.corrected_profile))
        object.__setattr__(self, "bands", tuple(self.bands))

    def _repr_html_(self) -> str:
        sat_txt = "YES (saturated)" if self.saturation_warning else "No"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>1D Lane Densitometry</h4>"
            f"<p><strong>Bands:</strong> {len(self.bands)} | "
            f"<strong>Total IOD:</strong> {html.escape(f'{self.total_iod:.2f}')} | "
            f"<strong>Saturation:</strong> {html.escape(sat_txt)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class WesternBlotResult:
    """Immutable housekeeping-normalized Western blot fold-change result."""

    control_normalized: Tuple[float, ...]
    treatment_normalized: Tuple[float, ...]
    control_mean: float
    treatment_mean: float
    fold_change: float
    p_value: Optional[float]
    significant: Optional[bool]
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "control_normalized", tuple(float(v) for v in self.control_normalized))
        object.__setattr__(self, "treatment_normalized", tuple(float(v) for v in self.treatment_normalized))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        p_txt = "N/A" if self.p_value is None else f"{self.p_value:.4g}"
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Western Blot Densitometry</h4>"
            f"<p><strong>Normalized Fold Change:</strong> {html.escape(f'{self.fold_change:.3f}')}x | "
            f"<strong>p:</strong> {html.escape(p_txt)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class BioRadImageLanesResult:
    """Immutable multi-lane densitometry result extracted from a Bio-Rad scan."""

    width: int
    height: int
    bit_depth: int
    lanes: Tuple[LaneDensitometryResult, ...]
    saturated_pixel_count: int
    saturation_warning: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "lanes", tuple(self.lanes))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>Bio-Rad Multi-Lane Quantification</h4>"
            f"<p><strong>Lanes:</strong> {len(self.lanes)} | "
            f"<strong>Image:</strong> {self.width} &times; {self.height} ({self.bit_depth}-bit) | "
            f"<strong>Saturation Warning:</strong> {'YES' if self.saturation_warning else 'No'}</p>"
            "</div>"
        )


def _compute_baseline(profile: Tuple[float, ...], method: str, window_size: int) -> Tuple[float, ...]:
    n = len(profile)
    m = str(method).lower()
    if m == "linear":
        if n == 1:
            return (profile[0],)
        start_v, end_v = profile[0], profile[-1]
        return tuple(start_v + (end_v - start_v) * (i / (n - 1)) for i in range(n))
    if m == "min":
        m_val = min(profile)
        return tuple(m_val for _ in range(n))
    if m == "rolling_min":
        half = max(1, int(window_size) // 2)
        eroded = [min(profile[max(0, i - half) : min(n, i + half + 1)]) for i in range(n)]
        # Smooth baseline via morphological opening / local mean of eroded curve
        opened = [
            sum(eroded[max(0, i - half) : min(n, i + half + 1)])
            / (min(n, i + half + 1) - max(0, i - half))
            for i in range(n)
        ]
        return tuple(min(opened[i], profile[i]) for i in range(n))
    raise ValueError(f"Unsupported baseline_method {method!r}; expected 'rolling_min', 'linear', or 'min'.")


def quantify_lane_bands(
    profile: Sequence[float],
    peak_windows: Optional[Sequence[Tuple[int, int]]] = None,
    baseline_method: str = "rolling_min",
    saturation_threshold: Optional[float] = None,
    window_size: int = 15,
) -> LaneDensitometryResult:
    """Subtract lane baseline, integrate band IODs, and detect signal saturation."""
    raw = _validate_finite_sequence("profile", profile, min_len=3)
    n = len(raw)
    if window_size < 3:
        raise ValueError("window_size must be >= 3.")
    sat_thr = (
        _validate_positive_scalar("saturation_threshold", saturation_threshold)
        if saturation_threshold is not None
        else None
    )

    baseline = _compute_baseline(raw, baseline_method, window_size)
    corrected = tuple(max(0.0, raw[i] - baseline[i]) for i in range(n))

    windows: List[Tuple[int, int]] = []
    if peak_windows is not None:
        if len(peak_windows) == 0:
            raise ValueError("peak_windows, when provided, must not be empty.")
        for idx, (s, e) in enumerate(peak_windows):
            if not (0 <= s <= e < n):
                raise ValueError(f"peak_windows[{idx}]={(s, e)} out of bounds [0, {n - 1}].")
            windows.append((int(s), int(e)))
    else:
        max_corr = max(corrected)
        if max_corr > 1e-12:
            thr = 0.1 * max_corr
            in_peak = False
            start = 0
            for i, val in enumerate(corrected):
                if val >= thr and not in_peak:
                    in_peak = True
                    start = i
                elif val < thr and in_peak:
                    in_peak = False
                    windows.append((start, i - 1))
            if in_peak:
                windows.append((start, n - 1))

    iods: List[float] = []
    sat_flags: List[bool] = []
    peaks_idx: List[int] = []
    peak_heights: List[float] = []
    any_sat = False
    for s, e in windows:
        iod = sum(corrected[s : e + 1])
        pk = max(range(s, e + 1), key=lambda k: corrected[k])
        sat = any(raw[k] >= sat_thr for k in range(s, e + 1)) if sat_thr is not None else False
        if sat:
            any_sat = True
        iods.append(iod)
        sat_flags.append(sat)
        peaks_idx.append(pk)
        peak_heights.append(corrected[pk])

    if not any_sat and sat_thr is not None:
        any_sat = any(v >= sat_thr for v in raw)

    total_iod = sum(iods)
    bands = tuple(
        BandQuantification(
            band_index=idx + 1,
            start_idx=windows[idx][0],
            end_idx=windows[idx][1],
            peak_idx=peaks_idx[idx],
            peak_height=peak_heights[idx],
            integrated_optical_density=iods[idx],
            lane_fraction_pct=(100.0 * iods[idx] / total_iod) if total_iod > 1e-12 else 0.0,
            saturated=sat_flags[idx],
        )
        for idx in range(len(windows))
    )

    return LaneDensitometryResult(
        raw_profile=raw,
        baseline=baseline,
        corrected_profile=corrected,
        bands=bands,
        total_iod=total_iod,
        saturation_warning=any_sat,
        baseline_method=baseline_method,
    )


def normalize_western_blot(
    control_target_iods: Sequence[float],
    control_housekeeping_iods: Sequence[float],
    treatment_target_iods: Sequence[float],
    treatment_housekeeping_iods: Sequence[float],
    alpha: float = 0.05,
) -> WesternBlotResult:
    """Normalize target band IODs to housekeeping loading controls and compare via Welch t-test."""
    ct = _validate_finite_sequence("control_target_iods", control_target_iods, min_len=1)
    ch = _validate_finite_sequence("control_housekeeping_iods", control_housekeeping_iods, min_len=1)
    tt = _validate_finite_sequence("treatment_target_iods", treatment_target_iods, min_len=1)
    th = _validate_finite_sequence("treatment_housekeeping_iods", treatment_housekeeping_iods, min_len=1)
    if len(ct) != len(ch):
        raise ValueError("control target and housekeeping IOD arrays must have identical length.")
    if len(tt) != len(th):
        raise ValueError("treatment target and housekeeping IOD arrays must have identical length.")

    for i, val in enumerate(ch):
        if val <= 0.0:
            raise ValueError(f"control_housekeeping_iods[{i}] must be > 0 (got {val}).")
    for i, val in enumerate(th):
        if val <= 0.0:
            raise ValueError(f"treatment_housekeeping_iods[{i}] must be > 0 (got {val}).")
    for i, val in enumerate(ct + tt):
        if val < 0.0:
            raise ValueError(f"Target band IOD must be >= 0 (got {val}).")

    ctrl_ratios = [t / h for t, h in zip(ct, ch)]
    treat_ratios = [t / h for t, h in zip(tt, th)]
    ctrl_base = sum(ctrl_ratios) / len(ctrl_ratios)
    if ctrl_base <= 1e-12:
        raise ValueError("Control normalized signal mean is zero; cannot express relative fold change.")

    ctrl_norm = tuple(r / ctrl_base for r in ctrl_ratios)
    treat_norm = tuple(r / ctrl_base for r in treat_ratios)
    ctrl_mean = sum(ctrl_norm) / len(ctrl_norm)
    treat_mean = sum(treat_norm) / len(treat_norm)
    fold = treat_mean / ctrl_mean

    warns: List[str] = []
    p_val: Optional[float] = None
    sig: Optional[bool] = None
    if len(ctrl_norm) >= 2 and len(treat_norm) >= 2:
        try:
            w: WelchTTestResult = welch_t_test(treat_norm, ctrl_norm, alpha=alpha)
            p_val = w.p_value
            sig = w.significant
        except ValueError as exc:
            warns.append(str(exc))
    else:
        warns.append("Fewer than 2 replicates in at least one group; Welch t-test skipped.")

    return WesternBlotResult(
        control_normalized=ctrl_norm,
        treatment_normalized=treat_norm,
        control_mean=ctrl_mean,
        treatment_mean=treat_mean,
        fold_change=fold,
        p_value=p_val,
        significant=sig,
        warnings=tuple(warns),
    )


def quantify_biorad_image_lanes(
    image_or_path: Union[BioRadImage, str, bytes],
    n_lanes: Optional[int] = None,
    lane_boxes: Optional[Sequence[Tuple[int, int]]] = None,
    peak_windows: Optional[Sequence[Tuple[int, int]]] = None,
    baseline_method: str = "rolling_min",
) -> BioRadImageLanesResult:
    """Extract vertical lane intensity profiles from a BioRadImage or .scn/.1sc/.tif and quantify bands."""
    if isinstance(image_or_path, BioRadImage):
        img = image_or_path
    else:
        img = BioRadParser().parse(image_or_path)

    w = int(img.width)
    h = int(img.height)
    ch = max(1, int(img.channels))
    if w <= 0 or h <= 0 or len(img.raw_pixels) < w * h * ch:
        raise ValueError("BioRadImage has missing or incomplete raw pixel matrix.")

    boxes: List[Tuple[int, int]] = []
    if lane_boxes is not None:
        if len(lane_boxes) == 0:
            raise ValueError("lane_boxes must not be empty.")
        for idx, (x0, x1) in enumerate(lane_boxes):
            if not (0 <= x0 < x1 <= w):
                raise ValueError(f"lane_boxes[{idx}]={(x0, x1)} out of bounds [0, {w}].")
            boxes.append((int(x0), int(x1)))
    else:
        lanes_count = n_lanes if n_lanes is not None else 4
        if lanes_count < 1 or lanes_count > w:
            raise ValueError(f"n_lanes must be between 1 and image width {w} (got {lanes_count}).")
        step = w / lanes_count
        for k in range(lanes_count):
            x0 = int(round(k * step))
            x1 = max(x0 + 1, int(round((k + 1) * step)))
            boxes.append((x0, min(w, x1)))

    sat_limit = float((1 << int(img.bit_depth)) - 1) if img.bit_depth in (8, 12, 16) else 65535.0
    lane_results: List[LaneDensitometryResult] = []
    any_sat = img.saturated_pixel_count > 0

    for x0, x1 in boxes:
        span = max(1, x1 - x0)
        profile: List[float] = []
        raw_sat = False
        for y in range(h):
            row_sum = 0.0
            base_row = y * w * ch
            for x in range(x0, x1):
                pval = float(img.raw_pixels[base_row + x * ch])
                if pval >= sat_limit:
                    raw_sat = True
                row_sum += pval
            profile.append(row_sum / span)
        lres = quantify_lane_bands(
            profile,
            peak_windows=peak_windows,
            baseline_method=baseline_method,
            saturation_threshold=sat_limit,
        )
        if raw_sat and not lres.saturation_warning:
            lres = LaneDensitometryResult(
                raw_profile=lres.raw_profile,
                baseline=lres.baseline,
                corrected_profile=lres.corrected_profile,
                bands=lres.bands,
                total_iod=lres.total_iod,
                saturation_warning=True,
                baseline_method=lres.baseline_method,
            )
        if lres.saturation_warning:
            any_sat = True
        lane_results.append(lres)

    return BioRadImageLanesResult(
        width=w,
        height=h,
        bit_depth=img.bit_depth,
        lanes=tuple(lane_results),
        saturated_pixel_count=img.saturated_pixel_count,
        saturation_warning=any_sat,
    )


__all__ = [
    "BandQuantification",
    "LaneDensitometryResult",
    "WesternBlotResult",
    "BioRadImageLanesResult",
    "quantify_lane_bands",
    "normalize_western_blot",
    "quantify_biorad_image_lanes",
]
