"""Pure-Python zero-dependency visual inventory engine and dynamic SVG renderer."""

from __future__ import annotations

import datetime
import html
import math
import os
import re
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .lab_profiles import VALID_QUANTITY_MODES
from .tube_inventory import (
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
    VALID_TUBE_TYPES,
    text_matches_lab_query,
)

# ---------------------------------------------------------------------------
# Constants, Themes & Physical Labware Lookup Tables
# ---------------------------------------------------------------------------

VALID_VISUAL_THEMES: Tuple[str, ...] = (
    "minimal-light",
    "minimal-slate",
    "bench-paper",
    "colorblind-safe",
)

# Maps every tube_type in VALID_TUBE_TYPES (plus "" default) to:
#   (vessel_svg_filename, nominal_capacity_ul, dead_volume_ul, low_volume_floor_ul)
VESSEL_ASSET_MAP: Dict[str, Tuple[str, float, float, float]] = {
    "": ("vessel_15ml_microfuge_half_50.svg", 1500.0, 15.0, 25.0),
    "0.2 mL PCR": ("vessel_02ml_pcr_half_50.svg", 200.0, 2.0, 10.0),
    "0.5 mL microfuge": ("vessel_05ml_microfuge_half_50.svg", 500.0, 5.0, 15.0),
    "1.5 mL microfuge": ("vessel_15ml_microfuge_half_50.svg", 1500.0, 15.0, 25.0),
    "2.0 mL cryovial": ("vessel_20ml_cryovial_half_50.svg", 2000.0, 20.0, 50.0),
    "15 mL conical": ("vessel_15ml_conical_half_50.svg", 15000.0, 100.0, 1000.0),
    "50 mL conical": ("vessel_50ml_conical_half_50.svg", 50000.0, 250.0, 2500.0),
    "100 mL bottle": ("vessel_100ml_bottle_half_50.svg", 100000.0, 2000.0, 10000.0),
    "250 mL bottle": ("vessel_100ml_bottle_half_50.svg", 250000.0, 3000.0, 25000.0),
    "500 mL bottle": ("vessel_1l_bottle_half_50.svg", 500000.0, 5000.0, 50000.0),
    "1 L bottle": ("vessel_1l_bottle_half_50.svg", 1000000.0, 10000.0, 100000.0),
    "2 L bottle": ("vessel_1l_bottle_half_50.svg", 2000000.0, 15000.0, 200000.0),
    "4 L carboy": ("vessel_carboy_half_50.svg", 4000000.0, 30000.0, 400000.0),
    "10 L carboy": ("vessel_carboy_half_50.svg", 10000000.0, 50000.0, 1000000.0),
    "20 L carboy": ("vessel_carboy_half_50.svg", 20000000.0, 100000.0, 2000000.0),
    # v3.0.0 expanded scientific vessel families (15 families total)
    "100 mL amber bottle": ("vessel_amber_bottle_half_50.svg", 100000.0, 200.0, 10000.0),
    "250 mL amber bottle": ("vessel_amber_bottle_half_50.svg", 250000.0, 500.0, 25000.0),
    "10 mm quartz cuvette": ("vessel_glass_cuvette_half_50.svg", 3000.0, 100.0, 300.0),
    "1.0 mL cuvette": ("vessel_glass_cuvette_half_50.svg", 1000.0, 50.0, 150.0),
    "3.0 mL cuvette": ("vessel_glass_cuvette_half_50.svg", 3000.0, 100.0, 300.0),
    "5 mm NMR tube": ("vessel_nmr_tube_half_50.svg", 600.0, 50.0, 100.0),
    "2 mL HPLC vial": ("vessel_scintillation_vial_half_50.svg", 2000.0, 50.0, 200.0),
    "20 mL scintillation/HPLC vial": ("vessel_scintillation_vial_half_50.svg", 20000.0, 200.0, 2000.0),
    "20 mL scintillation vial": ("vessel_scintillation_vial_half_50.svg", 20000.0, 200.0, 2000.0),
    "T75 vented culture flask": ("vessel_culture_flask_t75_half_50.svg", 75000.0, 1000.0, 5000.0),
    "T25 flask": ("vessel_culture_flask_t75_half_50.svg", 25000.0, 500.0, 2500.0),
    "T75 flask": ("vessel_culture_flask_t75_half_50.svg", 75000.0, 1000.0, 5000.0),
    "T175 flask": ("vessel_culture_flask_t75_half_50.svg", 175000.0, 2000.0, 15000.0),
    "250 mL baffled Erlenmeyer": ("vessel_erlenmeyer_shaker_half_50.svg", 250000.0, 2000.0, 25000.0),
    "250 mL shake flask": ("vessel_erlenmeyer_shaker_half_50.svg", 250000.0, 2000.0, 25000.0),
    "1 L shake flask": ("vessel_erlenmeyer_shaker_half_50.svg", 1000000.0, 5000.0, 100000.0),
    # v3.1.0 specialized structural & chromatography vessels
    "Amicon spin concentrator": ("amicon_spin_concentrator.svg", 15000.0, 200.0, 500.0),
    "15 mL Amicon spin concentrator": ("amicon_spin_concentrator.svg", 15000.0, 200.0, 500.0),
    "FPLC SEC column": ("fplc_sec_column.svg", 24000.0, 500.0, 2000.0),
    "SPR sensor chip": ("spr_sensor_chip.svg", 200.0, 10.0, 20.0),
}

CONTAINER_ASSET_MAP: Dict[str, str] = {
    "9x9": "box_cryo_9x9_blue.svg",
    "10x10": "box_cryo_10x10_slate.svg",
    "5x9": "box_half_5x9.svg",
    "8x12": "plate_96_well.svg",
    "16x24": "plate_384_well.svg",
    "Cryo-EM UniPuck": "container_cryo_puck_16.svg",
    "cryo_puck_16": "container_cryo_puck_16.svg",
    "cryo_unipuck_16slot": "cryo_unipuck_16slot.svg",
    "Cryo-EM UniPuck 16-slot": "cryo_unipuck_16slot.svg",
    "cryo_autogrid_box_4slot": "cryo_autogrid_box_4slot.svg",
    "Cryo-EM AutoGrid Box": "cryo_autogrid_box_4slot.svg",
    "qpcr_optical_plate_96": "qpcr_optical_plate_96.svg",
    "96-well qPCR plate": "qpcr_optical_plate_96.svg",
    "crystal_sitting_drop_tray": "crystal_sitting_drop_tray.svg",
    "Crystallization tray": "crystal_sitting_drop_tray.svg",
    "90 mm Petri dish": "container_petri_dish_agar.svg",
    "96-well deep-well block": "container_deepwell_96.svg",
    "25-slide box": "container_slide_box_25.svg",
    "ln2_cane": "rack_chest_vertical_cane.svg",
    "general_reagents": "rack_conical_15_50.svg",
    "freeform_shelf": "rack_conical_15_50.svg",
}

# Maps canonical storage temperatures / unit types to (unit_svg_filename, accent_hex)
UNIT_ASSET_MAP: Dict[str, Tuple[str, str]] = {
    "-80C": ("unit_minus80_ult_upright.svg", "#0284C7"),
    "-20C": ("unit_minus20_upright.svg", "#2563EB"),
    "4C": ("unit_4c_glass_fridge.svg", "#059669"),
    "LN2": ("unit_ln2_dewar_tank.svg", "#7C3AED"),
    "ambient": ("unit_ambient_reagent_shelf.svg", "#D97706"),
    "desiccator": ("desiccator_cabinet.svg", "#B45309"),
}

# Maps semantic alert / status / governance badge keys to packaged badge SVG filenames (v3.1.0)
BADGE_ASSET_MAP: Dict[str, str] = {
    "dmso_hygroscopic": "badge_dmso_hygroscopic.svg",
    "ft_warning": "badge_ft_warning.svg",
    "ft_critical": "badge_ft_critical.svg",
    "qc_purified_pass": "badge_qc_purified_pass.svg",
    "sync_online": "badge_sync_online.svg",
    "sync_offline_pending": "badge_sync_offline_pending.svg",
    "sync_error": "badge_sync_error.svg",
    "qr_cryo_label": "badge_qr_cryo_label.svg",
    "readonly_safe": "badge_readonly_safe.svg",
    "write_mode_live": "badge_write_mode_live.svg",
    "communal_stock": "badge_communal_stock.svg",
    "personal_tube": "badge_personal_tube.svg",
    "alumni_handoff": "badge_alumni_handoff.svg",
    "audit_verified": "badge_audit_verified.svg",
    "dry_run_preview": "badge_dry_run_preview.svg",
    "beginner_tooltip_help": "badge_beginner_tooltip_help.svg",
}

SAMPLE_TYPE_PALETTE: Dict[str, str] = {
    "Aptamer (RNA)": "#7C3AED",
    "Aptamer (DNA)": "#2563EB",
    "SELEX Pool (RNA)": "#9333EA",
    "SELEX Pool (DNA)": "#3B82F6",
    "Plasmid": "#0284C7",
    "PCR Product": "#0EA5E9",
    "IVT Template": "#06B6D4",
    "RNA": "#8B5CF6",
    "mRNA": "#A855F7",
    "Primer / Oligo": "#14B8A6",
    "gDNA": "#1D4ED8",
    "Protein": "#059669",
    "Enzyme": "#10B981",
    "Antibody": "#16A34A",
    "Glycerol Stock": "#65A30D",
    "Buffer": "#64748B",
    "Loading Buffer": "#D97706",
    "Loading Dye": "#EA580C",
    "NTP / dNTP": "#4F46E5",
    "Reagent": "#475569",
    "Dye / Fluorophore": "#EC4899",
    "Antibiotic": "#DC2626",
    "Media": "#B45309",
    "Cell Culture": "#0D9488",
    "Cryo Grid": "#0284C7",
    "Small Molecule": "#DB2777",
    "Other": "#6B7280",
}

# Okabe-Ito colorblind-safe palette
OKABE_ITO_SAMPLE_PALETTE: Dict[str, str] = {
    "Aptamer (RNA)": "#CC79A7",
    "Aptamer (DNA)": "#0072B2",
    "SELEX Pool (RNA)": "#CC79A7",
    "SELEX Pool (DNA)": "#56B4E9",
    "Plasmid": "#0072B2",
    "PCR Product": "#56B4E9",
    "IVT Template": "#56B4E9",
    "RNA": "#CC79A7",
    "mRNA": "#CC79A7",
    "Primer / Oligo": "#009E73",
    "gDNA": "#0072B2",
    "Protein": "#009E73",
    "Enzyme": "#009E73",
    "Antibody": "#009E73",
    "Glycerol Stock": "#F0E442",
    "Buffer": "#64748B",
    "Loading Buffer": "#E69F00",
    "Loading Dye": "#D55E00",
    "NTP / dNTP": "#0072B2",
    "Reagent": "#64748B",
    "Dye / Fluorophore": "#D55E00",
    "Antibiotic": "#D55E00",
    "Media": "#E69F00",
    "Cell Culture": "#009E73",
    "Cryo Grid": "#56B4E9",
    "Small Molecule": "#CC79A7",
    "Other": "#64748B",
}

_VOLUME_STATE_COLORS: Dict[str, str] = {
    "empty_0": "#94A3B8",
    "critical_10": "#EF4444",
    "low_25": "#F59E0B",
    "half_50": "#3B82F6",
    "high_75": "#2563EB",
    "full_95": "#0EA5E9",
}

_SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", _SVG_NS)


# ---------------------------------------------------------------------------
# Immutable TEA Visual Domain Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TubeVolumeGauge:
    """Immutable per-tube volume & status gauge summary."""

    tube_id: str
    sample_name: str
    sample_type: Optional[str] = None
    slot: Optional[str] = None
    tube_type: str = "1.5 mL microfuge"
    vessel_asset: str = "vessel_15ml_microfuge_half_50.svg"
    volume_state: str = "half_50"
    volume_ul: Optional[float] = None
    reference_capacity_ul: float = 1500.0
    dead_volume_ul: float = 15.0
    low_volume_floor_ul: float = 25.0
    fill_fraction: float = 0.0
    usable_volume_ul: float = 0.0
    status_flags: Tuple[str, ...] = ()
    freeze_thaw_cycles: int = 0
    max_freeze_thaw: Optional[int] = None
    freeze_thaw_risk: str = "ok"
    concentration_display: str = ""
    owner_id: Optional[str] = None
    is_communal: bool = False
    is_search_match: bool = False
    box_id: Optional[str] = None
    quantity_mode: str = "volume_ul"
    quantity_display: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "status_flags", tuple(self.status_flags or ()))


@dataclass(frozen=True)
class BoxVisualSummary:
    """Immutable visual summary of a Cryo/Freezer Box or Bottle Shelf."""

    box_id: str
    box_label: str
    box_type: str = "9x9"
    rows: int = 9
    cols: int = 9
    color_tag: str = "blue"
    storage_temp: str = "-80C"
    freezer_name: str = "Freezer 1"
    rack_or_shelf: Optional[str] = None
    container_asset: str = "box_cryo_9x9_blue.svg"
    occupied_slots: int = 0
    total_slots: int = 81
    occupancy_pct: float = 0.0
    low_vol_count: int = 0
    expired_count: int = 0
    depleted_count: int = 0
    total_volume_ul: float = 0.0
    matching_count: int = 0
    matching_tube_ids: Tuple[str, ...] = ()
    gauges: Tuple[TubeVolumeGauge, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "matching_tube_ids", tuple(self.matching_tube_ids or ()))
        object.__setattr__(self, "gauges", tuple(self.gauges or ()))


@dataclass(frozen=True)
class RackVisualSummary:
    """Immutable shelf-ordered rack grouping of BoxVisualSummary nodes."""

    rack_id: str
    name: str
    shelf_level: int = 1
    boxes: Tuple[BoxVisualSummary, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "boxes", tuple(self.boxes or ()))


@dataclass(frozen=True)
class UnitVisualSummary:
    """Immutable spatial cold-chain appliance / storage unit visual rollup."""

    unit_id: str
    room_id: str
    room_name: str
    name: str
    unit_type: str
    unit_asset: str
    accent_hex: str = "#0284C7"
    rack_count: int = 0
    box_count: int = 0
    occupied_slots: int = 0
    total_slots: int = 0
    occupancy_pct: float = 0.0
    total_volume_ul: float = 0.0
    low_vol_count: int = 0
    expired_count: int = 0
    depleted_count: int = 0
    alumni_count: int = 0
    matching_count: int = 0
    matching_tube_ids: Tuple[str, ...] = ()
    boxes: Tuple[BoxVisualSummary, ...] = ()
    racks: Tuple[RackVisualSummary, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "matching_tube_ids", tuple(self.matching_tube_ids or ()))
        racks_tuple = tuple(self.racks or ())
        boxes_tuple = tuple(self.boxes or ())
        if not boxes_tuple and racks_tuple:
            boxes_tuple = tuple(b for rk in racks_tuple for b in rk.boxes)
        object.__setattr__(self, "boxes", boxes_tuple)
        object.__setattr__(self, "racks", racks_tuple)


@dataclass(frozen=True)
class InventoryVisualSnapshot:
    """Immutable top-level snapshot for offline SVG/HTML visual rendering."""

    generated_at: str
    theme: str = "minimal-light"
    query: str = ""
    total_units: int = 0
    total_boxes: int = 0
    total_tubes: int = 0
    total_alerts: int = 0
    units: Tuple[UnitVisualSummary, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "units", tuple(self.units or ()))


# ---------------------------------------------------------------------------
# Asset Path & Spec Resolution Helpers
# ---------------------------------------------------------------------------


def _get_inventory_assets_root() -> Path:
    """Return path to packaged static inventory SVG directory."""
    return Path(__file__).resolve().parent / "eln" / "web" / "static" / "assets" / "inventory"


def _safe_is_file(candidate: str) -> bool:
    if not candidate or "\n" in candidate or len(candidate) > 255:
        return False
    try:
        return Path(candidate).is_file()
    except OSError:
        return False


def _atomic_write_text(path: str, content: str, prefix: str = ".blc_viz_") -> str:
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return target


def normalize_unit_type(storage_temp: Optional[str]) -> str:
    """Map freeform temperature labels (-80C, -20C, 4C, LN2, RT/ambient) to canonical key."""
    raw = (storage_temp or "").strip()
    if not raw:
        return "-80C"
    low = raw.lower().replace("°", "").replace(" ", "")
    if "ln2" in low or "liquidn2" in low or "dewar" in low or "-196" in low or "-190" in low or "cryo" in low:
        return "LN2"
    if "-80" in low or "-70" in low or "ult" in low:
        return "-80C"
    if "-20" in low or "-15" in low:
        return "-20C"
    if "4c" in low or "+4" in low or "fridge" in low or "cold" in low:
        return "4C"
    if "rt" in low or "ambient" in low or "22c" in low or "25c" in low or "room" in low:
        return "ambient"
    if "desiccator" in low or "drycabinet" in low or "drybox" in low or "rh" in low:
        return "desiccator"
    return "-80C"


def resolve_unit_asset(storage_temp: Optional[str]) -> Tuple[str, str]:
    """Return (unit_svg_filename, accent_hex) for a storage temperature / unit type."""
    key = normalize_unit_type(storage_temp)
    return UNIT_ASSET_MAP.get(key, UNIT_ASSET_MAP["-80C"])


def resolve_badge_asset(badge_key: Optional[str]) -> str:
    """Return packaged badge SVG filename for status/safety/governance indicator keys."""
    raw = (badge_key or "").strip().lower()
    if raw in BADGE_ASSET_MAP:
        return BADGE_ASSET_MAP[raw]
    for k, fname in BADGE_ASSET_MAP.items():
        if raw in k or k in raw:
            return fname
    return "badge_beginner_tooltip_help.svg"


def resolve_container_asset(container_type: Optional[str]) -> str:
    """Return packaged container SVG filename for cryo boxes, plates, UniPucks, Petri dishes, deep-well blocks, or slide boxes."""
    raw = (container_type or "").strip()
    if raw in CONTAINER_ASSET_MAP:
        return CONTAINER_ASSET_MAP[raw]
    low = raw.lower()
    for k, fname in CONTAINER_ASSET_MAP.items():
        if k.lower() == low:
            return fname
    if "autogrid" in low:
        return "cryo_autogrid_box_4slot.svg"
    if "unipuck" in low or "puck" in low:
        return "container_cryo_puck_16.svg"
    if "qpcr" in low:
        return "qpcr_optical_plate_96.svg"
    if "sitting" in low or "crystal" in low:
        return "crystal_sitting_drop_tray.svg"
    if "petri" in low or "agar" in low:
        return "container_petri_dish_agar.svg"
    if "deep" in low and "well" in low:
        return "container_deepwell_96.svg"
    if "slide" in low:
        return "container_slide_box_25.svg"
    return "box_cryo_9x9_blue.svg"


def resolve_vessel_spec(tube_type: Optional[str]) -> Tuple[str, float, float, float]:
    """Return (asset_filename, nominal_capacity_ul, dead_volume_ul, low_volume_floor_ul)."""
    raw = (tube_type or "").strip()
    if raw in VESSEL_ASSET_MAP:
        return VESSEL_ASSET_MAP[raw]
    low = raw.lower()
    for key, spec in VESSEL_ASSET_MAP.items():
        if key and key.lower() == low:
            return spec
    # Fuzzy match for common lab shorthand ("cuvette", "nmr", "scintillation", "flask", "erlenmeyer", etc.)
    if "cuvette" in low or "quartz" in low:
        return VESSEL_ASSET_MAP["10 mm quartz cuvette"]
    if "nmr" in low:
        return VESSEL_ASSET_MAP["5 mm NMR tube"]
    if "scintillation" in low or "hplc" in low:
        return VESSEL_ASSET_MAP["20 mL scintillation/HPLC vial"]
    if "t75" in low or "t25" in low or "t175" in low or "culture flask" in low:
        return VESSEL_ASSET_MAP["T75 vented culture flask"]
    if "erlenmeyer" in low or "baffled" in low or "shake flask" in low:
        return VESSEL_ASSET_MAP["250 mL baffled Erlenmeyer"]
    if "amber" in low or "light" in low:
        return ("vessel_amber_bottle_half_50.svg", 100000.0, 200.0, 10000.0)
    if "carboy" in low:
        return VESSEL_ASSET_MAP["10 L carboy"]
    if "50" in low and "conical" in low:
        return VESSEL_ASSET_MAP["50 mL conical"]
    if "15" in low and "conical" in low:
        return VESSEL_ASSET_MAP["15 mL conical"]
    if "cryo" in low or "2.0" in low or "2ml" in low:
        return VESSEL_ASSET_MAP["2.0 mL cryovial"]
    if "0.5" in low:
        return VESSEL_ASSET_MAP["0.5 mL microfuge"]
    if "amicon" in low or "concentrator" in low or "spin filter" in low:
        return VESSEL_ASSET_MAP["Amicon spin concentrator"]
    if "fplc" in low or "sec" in low or "column" in low:
        return VESSEL_ASSET_MAP["FPLC SEC column"]
    if "spr" in low or "sensor chip" in low:
        return VESSEL_ASSET_MAP["SPR sensor chip"]
    if "0.2" in low or "pcr" in low:
        return VESSEL_ASSET_MAP["0.2 mL PCR"]
    return VESSEL_ASSET_MAP[""]


def estimate_volume_state(fill_fraction: float) -> str:
    """Map continuous fill fraction [0.0, 1.0] to one of the 6 discrete asset state slugs."""
    if fill_fraction <= 0.0:
        return "empty_0"
    if fill_fraction <= 0.15:
        return "critical_10"
    if fill_fraction <= 0.35:
        return "low_25"
    if fill_fraction <= 0.62:
        return "half_50"
    if fill_fraction <= 0.85:
        return "high_75"
    return "full_95"


def _vessel_state_filename(base_asset: str, state_slug: str) -> str:
    if not re.search(r"_(empty_0|critical_10|low_25|half_50|high_75|full_95)\.svg$", base_asset):
        return base_asset
    stem = re.sub(r"_(empty_0|critical_10|low_25|half_50|high_75|full_95)\.svg$", "", base_asset)
    return f"{stem}_{state_slug}.svg"


def compute_remaining_reactions(
    volume_ul: Optional[float],
    dead_volume_ul: float,
    rxn_volume_ul: float,
) -> int:
    """Compute floor((max(0, volume_ul - dead_volume_ul)) / rxn_volume_ul).

    Raises ValueError for non-positive, NaN, or Inf rxn_volume_ul, or non-finite inputs.
    """
    if not isinstance(rxn_volume_ul, (int, float)) or isinstance(rxn_volume_ul, bool):
        raise ValueError("rxn_volume_ul must be a finite positive number")
    rxn = float(rxn_volume_ul)
    if not math.isfinite(rxn) or rxn <= 0.0:
        raise ValueError("rxn_volume_ul must be strictly > 0 and finite")

    dead = float(dead_volume_ul)
    if not math.isfinite(dead) or dead < 0.0:
        raise ValueError("dead_volume_ul must be finite and >= 0")

    if volume_ul is None:
        return 0
    vol = float(volume_ul)
    if not math.isfinite(vol):
        raise ValueError("volume_ul must be finite")
    if vol <= dead:
        return 0
    usable = vol - dead
    return int(math.floor((usable + 1e-12) / rxn))


def _format_conc_display(tube: TubeRecord) -> str:
    if tube.concentration_value is None:
        return ""
    unit = tube.concentration_unit or ""
    val = tube.concentration_value
    if float(val).is_integer():
        return f"{int(val)} {unit}".strip()
    return f"{val:g} {unit}".strip()


def _infer_freeze_thaw_risk(ft_cycles: int, max_ft: Optional[int], sample_type: Optional[str]) -> Tuple[str, int]:
    if max_ft is not None and max_ft > 0:
        limit = int(max_ft)
    else:
        st = (sample_type or "").lower()
        limit = 3 if ("rna" in st or "aptamer" in st or "enzyme" in st or "antibody" in st or "protein" in st) else 10
    ratio = float(ft_cycles) / float(limit)
    if ft_cycles >= limit:
        return "critical", limit
    if ratio >= 0.7:
        return "warn", limit
    return "ok", limit


def _tube_matches_query(tube: TubeRecord, query: str) -> bool:
    if not query or not query.strip():
        return False
    hay = " ".join(
        str(p)
        for p in (
            tube.tube_id,
            tube.sample_name,
            " ".join(tube.alt_names),
            tube.sample_type,
            tube.sequence_ref,
            tube.cycle_number,
            tube.box_label,
            tube.freezer_location,
            tube.slot,
            tube.vendor,
            tube.reference_number,
            tube.owner_id,
            tube.maker_id,
            tube.notes,
        )
        if p
    )
    return text_matches_lab_query(query, hay)


def _format_quantity_display(
    tube: TubeRecord,
    fill_frac: float,
    quantity_mode: str,
) -> str:
    mode = quantity_mode if quantity_mode in VALID_QUANTITY_MODES else "volume_ul"
    cf_dict = dict(tube.custom_fields) if tube.custom_fields else {}
    if mode == "qualitative_only":
        return "In Stock" if (tube.volume_ul or 0.0) > 0.0 else "Empty"
    if mode == "aliquot_count":
        cnt = cf_dict.get("aliquot_count")
        if cnt is not None:
            return f"{cnt} aliquots"
        return f"{int(round(fill_frac * 100))}% stock"
    if mode == "mass_mg":
        mass_val = cf_dict.get("mass_mg")
        if mass_val is not None:
            return f"{mass_val} mg"
        if tube.concentration_value is not None and tube.volume_ul is not None:
            u = (tube.concentration_unit or "").strip().lower()
            if u == "mg/ml":
                mg = float(tube.concentration_value) * (float(tube.volume_ul) / 1000.0)
                return f"{mg:.3g} mg"
    if mode == "activity_units":
        u_val = cf_dict.get("activity_units")
        if u_val is not None:
            return f"{u_val} U"
        if tube.concentration_value is not None and tube.volume_ul is not None:
            cu = (tube.concentration_unit or "").strip().lower()
            if cu in ("u/ul", "u/µl"):
                return f"{float(tube.concentration_value) * float(tube.volume_ul):.4g} U"
    if mode == "cell_count":
        cells = cf_dict.get("cell_count")
        if cells is not None:
            return f"{cells} cells"
    return f"{tube.volume_ul:g} uL" if tube.volume_ul is not None else "volume unknown"


def compute_tube_volume_gauge(
    tube: TubeRecord,
    low_vol_threshold_ul: Optional[float] = None,
    query: str = "",
    quantity_mode: str = "volume_ul",
) -> TubeVolumeGauge:
    """Compute pure TEA TubeVolumeGauge state for a single TubeRecord."""
    if quantity_mode not in VALID_QUANTITY_MODES:
        raise ValueError(f"Unsupported quantity_mode {quantity_mode!r}; expected one of {VALID_QUANTITY_MODES}")
    base_asset, nominal_ul, dead_ul, default_low_ul = resolve_vessel_spec(tube.tube_type)
    low_floor = float(low_vol_threshold_ul) if low_vol_threshold_ul is not None else default_low_ul

    if tube.initial_volume_ul is not None and math.isfinite(tube.initial_volume_ul) and tube.initial_volume_ul > 0.0:
        ref_cap = float(tube.initial_volume_ul)
    else:
        ref_cap = nominal_ul

    cur_vol = tube.volume_ul
    if cur_vol is None or not math.isfinite(cur_vol):
        fill_frac = 0.0
        usable_ul = 0.0
    else:
        safe_vol = max(0.0, float(cur_vol))
        fill_frac = max(0.0, min(1.0, safe_vol / ref_cap)) if ref_cap > 0.0 else 0.0
        usable_ul = max(0.0, safe_vol - dead_ul)

    state_slug = estimate_volume_state(fill_frac)
    asset_name = _vessel_state_filename(base_asset, state_slug)

    ft_risk, eff_max_ft = _infer_freeze_thaw_risk(tube.freeze_thaw_cycles, tube.max_freeze_thaw, tube.sample_type)

    flags: List[str] = []
    if cur_vol is not None and cur_vol <= 0.0:
        flags.append("DEPLETED")
    elif tube.effective_status == "Depleted":
        flags.append("DEPLETED")
    elif cur_vol is not None and (cur_vol <= low_floor or fill_frac <= 0.15):
        flags.append("LOW_VOL")

    if tube.is_expired:
        flags.append("EXPIRED")
    if ft_risk == "critical":
        flags.append("FT_CRITICAL")
    elif ft_risk == "warn":
        flags.append("FT_WARN")
    if tube.is_communal:
        flags.append("COMMUNAL")
    if tube.sequence or tube.sequence_ref:
        flags.append("SEQ_LINKED")

    return TubeVolumeGauge(
        tube_id=tube.tube_id,
        sample_name=tube.sample_name,
        sample_type=tube.sample_type,
        slot=tube.slot,
        tube_type=tube.tube_type or "1.5 mL microfuge",
        vessel_asset=asset_name,
        volume_state=state_slug,
        volume_ul=cur_vol,
        reference_capacity_ul=round(ref_cap, 4),
        dead_volume_ul=round(dead_ul, 4),
        low_volume_floor_ul=round(low_floor, 4),
        fill_fraction=round(fill_frac, 6),
        usable_volume_ul=round(usable_ul, 4),
        status_flags=tuple(flags),
        freeze_thaw_cycles=tube.freeze_thaw_cycles,
        max_freeze_thaw=eff_max_ft,
        freeze_thaw_risk=ft_risk,
        concentration_display=_format_conc_display(tube),
        owner_id=tube.owner_id,
        is_communal=tube.is_communal,
        is_search_match=_tube_matches_query(tube, query),
        box_id=tube.box_id,
        quantity_mode=quantity_mode,
        quantity_display=_format_quantity_display(tube, fill_frac, quantity_mode),
    )


def build_visual_snapshot(
    inventory: TubeInventory,
    theme: str = "minimal-light",
    query: str = "",
) -> InventoryVisualSnapshot:
    """Aggregate an immutable InventoryVisualSnapshot across Freezers, Boxes, and Tubes."""
    eff_theme = theme if theme in VALID_VISUAL_THEMES else "minimal-light"

    # Build box lookup + synthetic box for unassigned tubes if any
    boxes_by_id: Dict[str, FreezerBoxSpec] = {b.box_id: b for b in inventory.boxes}
    tubes_by_box: Dict[str, List[TubeRecord]] = {b.box_id: [] for b in inventory.boxes}
    orphan_tubes: List[TubeRecord] = []

    for tube in inventory.tubes:
        if tube.box_id and tube.box_id in tubes_by_box:
            tubes_by_box[tube.box_id].append(tube)
        else:
            matched_box = inventory.get_box(tube.box_id or tube.box_label or "")
            if matched_box is not None and matched_box.box_id in tubes_by_box:
                tubes_by_box[matched_box.box_id].append(tube)
            else:
                orphan_tubes.append(tube)

    all_box_specs: List[FreezerBoxSpec] = list(inventory.boxes)
    if orphan_tubes:
        unassigned = FreezerBoxSpec(
            box_id="_unassigned",
            box_label="Unassigned Tubes",
            freezer_name=orphan_tubes[0].freezer_location or "Benchtop / Unassigned",
            box_type="general_reagents",
            rows=max(1, len(orphan_tubes)),
            cols=1,
            storage_temp="-80C",
        )
        all_box_specs.append(unassigned)
        tubes_by_box["_unassigned"] = orphan_tubes

    # Group boxes by (freezer_name, normalized storage_temp)
    alumni_owner_ids = set()
    try:
        from .lab_users import list_users
        from .resource_registry import get_default_registry_db_path

        dbp = get_default_registry_db_path()
        if dbp and _safe_is_file(dbp):
            for usr in list_users(db_path=dbp, alumni_only=True):
                if getattr(usr, "user_id", None):
                    alumni_owner_ids.add(str(usr.user_id).strip().lower())
    except Exception:
        alumni_owner_ids = set()

    def _is_alumni_tube(t: TubeRecord) -> bool:
        cf = dict(t.custom_fields) if t.custom_fields else {}
        if cf.get("owner_has_left_lab"):
            return True
        oid = (t.owner_id or t.maker_id or "").strip().lower()
        return bool(oid and oid in alumni_owner_ids)

    unit_groups: Dict[Tuple[str, str], List[BoxVisualSummary]] = {}
    unit_racks: Dict[Tuple[str, str], set] = {}
    unit_alumni_counts: Dict[Tuple[str, str], int] = {}

    for box in all_box_specs:
        unit_name = box.freezer_name or "Freezer 1"
        unit_temp = normalize_unit_type(box.storage_temp)
        ukey = (unit_name, unit_temp)
        unit_racks.setdefault(ukey, set())
        if box.rack_or_shelf:
            unit_racks[ukey].add(box.rack_or_shelf)

        btubes = tubes_by_box.get(box.box_id, [])
        gauges: List[TubeVolumeGauge] = [
            compute_tube_volume_gauge(t, query=query) for t in btubes
        ]
        total_slots = box.rows * box.cols
        occupied = len(gauges)
        occ_pct = round((occupied / float(total_slots)) * 100.0, 2) if total_slots > 0 else 0.0
        low_c = sum(1 for g in gauges if "LOW_VOL" in g.status_flags)
        exp_c = sum(1 for g in gauges if "EXPIRED" in g.status_flags)
        dep_c = sum(1 for g in gauges if "DEPLETED" in g.status_flags)
        tot_vol = round(sum(g.volume_ul for g in gauges if g.volume_ul and g.volume_ul > 0), 3)
        match_ids = tuple(g.tube_id for g in gauges if g.is_search_match)
        match_c = len(match_ids)
        unit_alumni_counts[ukey] = unit_alumni_counts.get(ukey, 0) + sum(1 for t in btubes if _is_alumni_tube(t))

        bsum = BoxVisualSummary(
            box_id=box.box_id,
            box_label=box.box_label,
            box_type=box.box_type,
            rows=box.rows,
            cols=box.cols,
            color_tag=box.color_tag,
            storage_temp=unit_temp,
            freezer_name=unit_name,
            rack_or_shelf=box.rack_or_shelf,
            container_asset=resolve_container_asset(box.box_type),
            occupied_slots=occupied,
            total_slots=total_slots,
            occupancy_pct=occ_pct,
            low_vol_count=low_c,
            expired_count=exp_c,
            depleted_count=dep_c,
            total_volume_ul=tot_vol,
            matching_count=match_c,
            matching_tube_ids=match_ids,
            gauges=tuple(gauges),
        )
        unit_groups.setdefault(ukey, []).append(bsum)

    unit_summaries: List[UnitVisualSummary] = []
    total_alerts = 0
    for idx, ((uname, utemp), bsums) in enumerate(sorted(unit_groups.items()), start=1):
        unit_svg, accent = resolve_unit_asset(utemp)
        occ_slots = sum(b.occupied_slots for b in bsums)
        tot_slots = sum(b.total_slots for b in bsums)
        occ_pct = round((occ_slots / float(tot_slots)) * 100.0, 2) if tot_slots > 0 else 0.0
        low_c = sum(b.low_vol_count for b in bsums)
        exp_c = sum(b.expired_count for b in bsums)
        dep_c = sum(b.depleted_count for b in bsums)
        tot_vol = round(sum(b.total_volume_ul for b in bsums), 3)
        u_match_ids = tuple(tid for b in bsums for tid in b.matching_tube_ids)
        match_c = len(u_match_ids)
        total_alerts += low_c + exp_c + dep_c

        racks = unit_racks.get((uname, utemp), set())
        name_slug = re.sub(r"[^a-z0-9]+", "_", uname.lower()).strip("_") or str(idx)
        temp_slug = re.sub(r"[^a-z0-9]+", "", utemp.lower().replace("-", "minus")) or "std"
        uid = f"unit_{name_slug}_{temp_slug}"

        rack_buckets: Dict[str, List[BoxVisualSummary]] = {}
        for b in bsums:
            rk_name = b.rack_or_shelf or "Shelf 1"
            rack_buckets.setdefault(rk_name, []).append(b)
        rsums: List[RackVisualSummary] = []
        for r_idx, (rk_name, rk_boxes) in enumerate(rack_buckets.items(), start=1):
            lvl_match = re.search(r"(\d+)", rk_name)
            shelf_lvl = int(lvl_match.group(1)) if lvl_match else r_idx
            rk_slug = re.sub(r"[^a-z0-9]+", "_", rk_name.lower()).strip("_") or f"shelf_{r_idx}"
            rsums.append(
                RackVisualSummary(
                    rack_id=f"{uid}_{rk_slug}",
                    name=rk_name,
                    shelf_level=shelf_lvl,
                    boxes=tuple(rk_boxes),
                )
            )
        rsums.sort(key=lambda r: (r.shelf_level, r.name))

        unit_summaries.append(
            UnitVisualSummary(
                unit_id=uid,
                room_id="room_main",
                room_name="Main Lab",
                name=uname,
                unit_type=utemp,
                unit_asset=unit_svg,
                accent_hex=accent,
                rack_count=len(racks) if racks else (1 if bsums else 0),
                box_count=len(bsums),
                occupied_slots=occ_slots,
                total_slots=tot_slots,
                occupancy_pct=occ_pct,
                total_volume_ul=tot_vol,
                low_vol_count=low_c,
                expired_count=exp_c,
                depleted_count=dep_c,
                alumni_count=unit_alumni_counts.get((uname, utemp), 0),
                matching_count=match_c,
                matching_tube_ids=u_match_ids,
                boxes=tuple(bsums),
                racks=tuple(rsums),
            )
        )

    return InventoryVisualSnapshot(
        generated_at=datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        theme=eff_theme,
        query=query,
        total_units=len(unit_summaries),
        total_boxes=sum(u.box_count for u in unit_summaries),
        total_tubes=len(inventory.tubes),
        total_alerts=total_alerts,
        units=tuple(unit_summaries),
    )


# ---------------------------------------------------------------------------
# Pure-Stdlib Dynamic SVG & Offline HTML Rendering
# ---------------------------------------------------------------------------


def _sample_color_hex(gauge: TubeVolumeGauge, colorblind_safe: bool = False) -> str:
    palette = OKABE_ITO_SAMPLE_PALETTE if colorblind_safe else SAMPLE_TYPE_PALETTE
    if gauge.sample_type and gauge.sample_type in palette:
        return palette[gauge.sample_type]
    if colorblind_safe:
        if gauge.volume_state in ("critical_10", "empty_0"):
            return "#D55E00"
        if gauge.volume_state == "low_25":
            return "#E69F00"
        return "#0072B2"
    return _VOLUME_STATE_COLORS.get(gauge.volume_state, "#3B82F6")


def _load_packaged_svg(rel_subdir: str, filename: str) -> str:
    root = _get_inventory_assets_root()
    clean_name = os.path.basename(filename)
    path = root / rel_subdir / clean_name
    if _safe_is_file(str(path)):
        return path.read_text(encoding="utf-8")
    return ""


def render_tube_svg(gauge: TubeVolumeGauge, colorblind_safe: bool = False) -> str:
    """Render a calibrated vessel SVG dynamically scaled to gauge.fill_fraction."""
    raw_svg = _load_packaged_svg("vessels", gauge.vessel_asset)
    if not raw_svg:
        # Fallback to canonical half_50 base asset for the tube_type
        base_asset, _, _, _ = resolve_vessel_spec(gauge.tube_type)
        raw_svg = _load_packaged_svg("vessels", base_asset)

    std_hex = _sample_color_hex(gauge, colorblind_safe=False)
    cb_hex = _sample_color_hex(gauge, colorblind_safe=True)
    fill_hex = cb_hex if colorblind_safe else std_hex
    style_vars = f"--blc-std:{std_hex};--blc-cb:{cb_hex};fill:var(--blc-liquid-fill, {fill_hex});"
    pct = int(round(max(0.0, min(1.0, gauge.fill_fraction)) * 100.0))
    raw_name = gauge.sample_name or gauge.tube_id or "Sample"
    vol_str = f"{gauge.volume_ul:g} uL" if gauge.volume_ul is not None else "volume unknown"
    conc_str = f", {gauge.concentration_display}" if gauge.concentration_display else ""
    raw_aria_text = f"{raw_name} ({gauge.tube_type}, {pct}%, {vol_str}{conc_str})"
    esc_aria_text = html.escape(raw_aria_text, quote=True)

    if not raw_svg:
        # Ultra-safe minimalist pure-stdlib fallback SVG if assets dir unavailable
        y_empty = 97.0
        y_full = 28.0
        y_top = y_empty - max(0.0, min(1.0, gauge.fill_fraction)) * (y_empty - y_full)
        h = max(0.0, y_empty - y_top)
        return (
            f'<svg xmlns="{_SVG_NS}" viewBox="0 0 80 112" role="img" aria-label="{esc_aria_text}" '
            f'data-vessel="fallback" data-volume-state="{html.escape(gauge.volume_state, quote=True)}" '
            f'data-fill-pct="{pct}" data-fill-y-empty="{y_empty}" data-fill-y-full="{y_full}">'
            f"<title>{esc_aria_text}</title>"
            f'<rect x="24" y="24" width="32" height="76" rx="8" fill="#F8FAFC" stroke="#1E293B" stroke-width="1.5"/>'
            f'<g class="liquid-layer">'
            f'<rect class="liquid-body blc-sample-liquid" x="25" y="{y_top:.2f}" width="30" height="{h:.2f}" fill="{fill_hex}" data-std-fill="{std_hex}" data-cb-fill="{cb_hex}" style="{style_vars}" fill-opacity="0.85"/>'
            f'<ellipse class="liquid-meniscus blc-sample-liquid" cx="40.0" cy="{y_top:.2f}" rx="15.0" ry="2.0" fill="{fill_hex}" data-std-fill="{std_hex}" data-cb-fill="{cb_hex}" style="{style_vars}"/>'
            f"</g></svg>"
        )

    root = ET.fromstring(raw_svg)
    y_empty = float(root.attrib.get("data-fill-y-empty", "97.0"))
    y_full = float(root.attrib.get("data-fill-y-full", "28.0"))
    frac = max(0.0, min(1.0, gauge.fill_fraction))
    y_top = y_empty - frac * (y_empty - y_full)

    root.attrib["aria-label"] = raw_aria_text
    root.attrib["data-fill-pct"] = str(pct)
    root.attrib["data-volume-state"] = gauge.volume_state
    root.attrib["data-tube-id"] = gauge.tube_id

    for elem in root.iter():
        tag_local = elem.tag.split("}", 1)[1] if "}" in elem.tag else elem.tag
        if tag_local == "title":
            elem.text = raw_aria_text
        cls_list = elem.attrib.get("class", "").split()
        if "liquid-layer" in cls_list:
            if frac <= 0.0:
                elem.attrib["style"] = "display:none"
            elif "style" in elem.attrib:
                del elem.attrib["style"]
        elif "liquid-body" in cls_list:
            if frac <= 0.0:
                elem.attrib["y"] = f"{y_empty:.2f}"
                elem.attrib["height"] = "0.00"
            else:
                elem.attrib["y"] = f"{y_top:.2f}"
                elem.attrib["height"] = f"{max(0.0, (y_empty - y_top) + 8.0):.2f}"
            if "blc-sample-liquid" not in cls_list:
                cls_list.append("blc-sample-liquid")
                elem.attrib["class"] = " ".join(cls_list)
            elem.attrib["fill"] = fill_hex
            elem.attrib["data-std-fill"] = std_hex
            elem.attrib["data-cb-fill"] = cb_hex
            elem.attrib["style"] = style_vars
        elif "liquid-meniscus" in cls_list or "liquid-meniscus-back" in cls_list:
            elem.attrib["cy"] = f"{y_top:.2f}"
            if "blc-sample-liquid" not in cls_list:
                cls_list.append("blc-sample-liquid")
                elem.attrib["class"] = " ".join(cls_list)
            elem.attrib["fill"] = fill_hex
            elem.attrib["data-std-fill"] = std_hex
            elem.attrib["data-cb-fill"] = cb_hex
            elem.attrib["style"] = style_vars

    return ET.tostring(root, encoding="unicode")


def _load_theme_css() -> str:
    css_path = _get_inventory_assets_root().parent.parent / "theme_tokens.css"
    if _safe_is_file(str(css_path)):
        return css_path.read_text(encoding="utf-8")
    return """
:root, [data-theme="minimal-light"] {
  --bg: #FFFFFF; --surface: #F8FAFC; --ink: #0F172A; --ink-muted: #64748B;
  --hairline: #E2E8F0; --accent: #1D4ED8; --danger: #DC2626; --ok: #16A34A;
}
[data-theme="minimal-slate"] {
  --bg: #0F172A; --surface: #1E293B; --ink: #F8FAFC; --ink-muted: #94A3B8;
  --hairline: #334155; --accent: #38BDF8; --danger: #EF4444; --ok: #22C55E;
}
[data-theme="bench-paper"] {
  --bg: #FAF9F6; --surface: #F3F0E6; --ink: #1C1917; --ink-muted: #78716C;
  --hairline: #E7E5E4; --accent: #166534; --danger: #B91C1C; --ok: #15803D;
}
[data-theme="colorblind-safe"] {
  --bg: #FFFFFF; --surface: #F0F4F8; --ink: #111111; --ink-muted: #555555;
  --hairline: #D0D7DE; --accent: #D55E00; --danger: #CC79A7; --ok: #009E73;
}
@media print { .no-print { display: none !important; } body { background: #FFFFFF !important; color: #000000 !important; } }
"""


def render_inventory_workbench_html(
    snapshot: InventoryVisualSnapshot,
    theme: str = "minimal-light",
) -> str:
    """Render a 100% self-contained offline HTML5 spatial inventory workbench."""
    eff_theme = theme if theme in VALID_VISUAL_THEMES else (snapshot.theme or "minimal-light")
    cb_safe = eff_theme == "colorblind-safe"
    theme_css = _load_theme_css()

    unit_cards_html: List[str] = []
    for unit in snapshot.units:
        unit_svg = _load_packaged_svg("units", unit.unit_asset)
        box_sections: List[str] = []
        for box in unit.boxes:
            tube_cards: List[str] = []
            for gauge in box.gauges:
                svg_markup = render_tube_svg(gauge, colorblind_safe=cb_safe)
                vol_lbl = f"{gauge.volume_ul:g} uL" if gauge.volume_ul is not None else "—"
                conc_lbl = html.escape(gauge.concentration_display) if gauge.concentration_display else "—"
                search_hay = html.escape(
                    " ".join(
                        p
                        for p in (
                            gauge.tube_id,
                            gauge.sample_name,
                            gauge.sample_type or "",
                            gauge.slot or "",
                            box.box_label,
                            unit.name,
                        )
                        if p
                    ).lower(),
                    quote=True,
                )
                flags_html = "".join(
                    f'<span class="blc-flag">{html.escape(flag)}</span>'
                    for flag in gauge.status_flags[:3]
                )
                tube_cards.append(
                    f'<article class="blc-tube-card" data-search="{search_hay}">'
                    f'<div class="blc-tube-svg">{svg_markup}</div>'
                    f'<div class="blc-tube-meta">'
                    f'<strong>{html.escape(gauge.slot or "—")} · {html.escape(gauge.sample_name)}</strong>'
                    f'<span>{vol_lbl} / {gauge.reference_capacity_ul:g} uL ({int(round(gauge.fill_fraction * 100))}%)</span>'
                    f'<span>{conc_lbl}</span>'
                    f'<div class="blc-flags">{flags_html}</div>'
                    f"</div></article>"
                )

            container_svg = _load_packaged_svg("containers", box.container_asset or resolve_container_asset(box.box_type))
            box_sections.append(
                f'<section class="blc-box-card" data-box-id="{html.escape(box.box_id, quote=True)}" data-container-asset="{html.escape(box.container_asset, quote=True)}">'
                f'<header class="blc-box-hdr">'
                f'<span class="blc-box-title-wrap"><span class="blc-container-icon">{container_svg}</span>'
                f'<h3>{html.escape(box.box_label)} ({html.escape(box.box_type)})</h3></span>'
                f'<span>{box.occupied_slots}/{box.total_slots} slots ({box.occupancy_pct:.1f}%)</span>'
                f"</header>"
                f'<div class="blc-tube-grid">{"".join(tube_cards) or "<p class=muted>No tubes logged</p>"}</div>'
                f"</section>"
            )

        unit_cards_html.append(
            f'<section class="blc-unit-card" data-unit-id="{html.escape(unit.unit_id, quote=True)}">'
            f'<div class="blc-unit-header">'
            f'<div class="blc-unit-icon">{unit_svg}</div>'
            f'<div><h2>{html.escape(unit.name)} ({html.escape(unit.unit_type)})</h2>'
            f'<p>{unit.box_count} boxes · {unit.occupied_slots}/{unit.total_slots} occupied ({unit.occupancy_pct:.1f}%)'
            f' · Low: {unit.low_vol_count} · Expired: {unit.expired_count}</p></div>'
            f"</div>"
            f'<div class="blc-boxes-wrap">{"".join(box_sections)}</div>'
            f"</section>"
        )

    body_content = "".join(unit_cards_html) or '<p class="muted">No freezer boxes or tubes recorded.</p>'

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="{html.escape(eff_theme, quote=True)}">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>BioLabCalc Visual Cold-Chain Inventory ({html.escape(snapshot.generated_at)})</title>
<style>
{theme_css}
body {{ font-family: var(--font-sans, sans-serif); background: var(--bg); color: var(--ink); margin: 0; padding: 20px; }}
.blc-toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
  padding: 12px 16px; border: 1px solid var(--hairline); background: var(--surface); border-radius: 6px; margin-bottom: 16px; }}
.blc-toolbar input, .blc-toolbar select, .blc-toolbar button {{
  min-height: 44px; padding: 8px 12px; border: 1px solid var(--hairline); border-radius: 4px;
  background: var(--bg); color: var(--ink); font-size: 14px; cursor: pointer; }}
.blc-unit-card {{ border: 1px solid var(--hairline); border-radius: 6px; padding: 16px; margin-bottom: 18px; background: var(--surface); }}
.blc-unit-header {{ display: flex; gap: 16px; align-items: center; border-bottom: 1px solid var(--hairline); padding-bottom: 12px; margin-bottom: 12px; }}
.blc-unit-icon svg {{ width: 64px; height: auto; display: block; }}
.blc-box-card {{ border: 1px solid var(--hairline); border-radius: 6px; padding: 12px; background: var(--bg); margin-bottom: 12px; }}
.blc-box-hdr {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 1px solid var(--hairline); padding-bottom: 6px; margin-bottom: 10px; }}
.blc-box-title-wrap {{ display: inline-flex; align-items: center; gap: 8px; }}
.blc-container-icon svg {{ width: 24px; height: 24px; display: block; }}
.blc-sample-liquid {{ --blc-liquid-fill: var(--blc-std); }}
[data-theme="colorblind-safe"] .blc-sample-liquid {{ --blc-liquid-fill: var(--blc-cb) !important; }}
.blc-tube-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 10px; }}
.blc-tube-card {{ display: flex; gap: 10px; align-items: center; border: 1px solid var(--hairline); border-radius: 4px; padding: 8px; background: var(--surface); }}
.blc-tube-svg svg {{ width: 44px; height: 62px; display: block; }}
.blc-tube-meta {{ display: flex; flex-direction: column; gap: 2px; font-size: 12px; min-width: 0; }}
.blc-tube-meta strong {{ font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.blc-flags {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: 2px; }}
.blc-flag {{ font-size: 10px; padding: 1px 5px; border: 1px solid var(--hairline); border-radius: 3px; }}
.muted {{ color: var(--ink-muted); font-size: 13px; }}
</style>
</head>
<body>
<header class="blc-toolbar no-print">
  <div>
    <strong>BioLabCalc Visual Cold-Chain Map</strong>
    <span class="muted"> · {snapshot.total_units} units · {snapshot.total_boxes} boxes · {snapshot.total_tubes} tubes</span>
  </div>
  <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
    <input id="blcSearch" type="search" placeholder="Filter sample, slot, unit..." value="{html.escape(snapshot.query, quote=True)}" oninput="filterTubes(this.value)" />
    <select id="blcTheme" onchange="document.documentElement.setAttribute('data-theme', this.value)" aria-label="Theme">
      <option value="minimal-light"{" selected" if eff_theme == "minimal-light" else ""}>Minimal Light</option>
      <option value="minimal-slate"{" selected" if eff_theme == "minimal-slate" else ""}>Minimal Slate</option>
      <option value="bench-paper"{" selected" if eff_theme == "bench-paper" else ""}>Bench Paper</option>
      <option value="colorblind-safe"{" selected" if eff_theme == "colorblind-safe" else ""}>Colorblind Safe (Okabe-Ito)</option>
    </select>
    <button type="button" onclick="toggleOkabeIto()">Okabe-Ito Toggle</button>
    <button type="button" onclick="window.print()">Print Freezer Map</button>
  </div>
</header>
<main id="blcFacilityRoot">
{body_content}
</main>
<script>
function filterTubes(q) {{
  var needle = (q || '').trim().toLowerCase();
  var cards = document.querySelectorAll('.blc-tube-card');
  for (var i = 0; i < cards.length; i++) {{
    var hay = cards[i].getAttribute('data-search') || '';
    cards[i].style.display = (!needle || hay.indexOf(needle) !== -1) ? '' : 'none';
  }}
}}
function applySampleThemePalette(themeName) {{
  var isCb = (themeName === 'colorblind-safe');
  var nodes = document.querySelectorAll('.blc-sample-liquid');
  for (var i = 0; i < nodes.length; i++) {{
    var col = isCb ? nodes[i].getAttribute('data-cb-fill') : nodes[i].getAttribute('data-std-fill');
    if (col) {{
      nodes[i].setAttribute('fill', col);
      nodes[i].style.setProperty('--blc-liquid-fill', col);
    }}
  }}
}}
function toggleOkabeIto() {{
  var cur = document.documentElement.getAttribute('data-theme');
  var nxt = (cur === 'colorblind-safe') ? 'minimal-light' : 'colorblind-safe';
  document.documentElement.setAttribute('data-theme', nxt);
  var sel = document.getElementById('blcTheme');
  if (sel) sel.value = nxt;
  applySampleThemePalette(nxt);
}}
(function() {{
  var sel = document.getElementById('blcTheme');
  if (sel) sel.addEventListener('change', function() {{ applySampleThemePalette(this.value); }});
}})();
</script>
</body>
</html>
"""


def save_interactive_inventory_html(
    inventory: TubeInventory,
    output_path: str,
    theme: str = "minimal-light",
    query: str = "",
) -> str:
    """Render an offline visual inventory HTML workbench and write it atomically."""
    snapshot = build_visual_snapshot(inventory, theme=theme, query=query)
    html_text = render_inventory_workbench_html(snapshot, theme=theme)
    return _atomic_write_text(output_path, html_text)


def _row_index_to_alpha(idx: int) -> str:
    """Convert 0-based row index to Excel-style alpha label (0->A, 25->Z, 26->AA)."""
    n = int(idx)
    if n < 0:
        return "A"
    out: List[str] = []
    while True:
        n, rem = divmod(n, 26)
        out.append(chr(65 + rem))
        if n == 0:
            break
        n -= 1
    return "".join(reversed(out))


def _normalize_slot_coord(slot: Optional[str]) -> str:
    clean = (slot or "").strip().upper()
    return re.sub(r"^([A-Z]+)0+(\d+)$", r"\1\2", clean)


def export_box_map_png(
    box_summary: BoxVisualSummary,
    output_path: str,
    colorblind_safe: bool = False,
) -> str:
    """Render a static high-DPI freezer-door PNG heatmap for a single box (optional [viz] extra)."""
    try:
        import matplotlib  # type: ignore
        matplotlib.use("Agg", force=False)
        import matplotlib.pyplot as plt  # type: ignore
        import matplotlib.patches as patches  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "Static PNG export requires optional extras: pip install 'biolabcalc[viz]'"
        ) from exc

    rows = max(1, int(box_summary.rows))
    cols = max(1, int(box_summary.cols))
    gauges_by_slot: Dict[str, TubeVolumeGauge] = {
        _normalize_slot_coord(g.slot): g for g in box_summary.gauges if g.slot
    }

    target = os.path.abspath(output_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    fig = plt.figure(figsize=(max(6.0, cols * 0.72), max(5.5, rows * 0.72)), dpi=180)
    try:
        ax = fig.add_subplot(111)
        ax.set_xlim(0, cols)
        ax.set_ylim(0, rows)
        ax.invert_yaxis()
        ax.set_aspect("equal")
        ax.set_xticks([c + 0.5 for c in range(cols)])
        ax.set_xticklabels([str(c + 1) for c in range(cols)], fontsize=8)
        ax.set_yticks([r + 0.5 for r in range(rows)])
        ax.set_yticklabels([_row_index_to_alpha(r) for r in range(rows)], fontsize=8)
        ax.set_title(
            f"{box_summary.box_label} ({box_summary.box_type}) · {box_summary.occupied_slots}/{box_summary.total_slots} wells",
            fontsize=11,
            fontweight="bold",
        )

        for r in range(rows):
            row_ch = _row_index_to_alpha(r)
            for c in range(cols):
                coord = f"{row_ch}{c + 1}"
                g = gauges_by_slot.get(_normalize_slot_coord(coord))
                if g is not None:
                    fill_hex = _sample_color_hex(g, colorblind_safe=colorblind_safe)
                    alpha = 0.35 + 0.55 * max(0.0, min(1.0, g.fill_fraction))
                    rect = patches.Rectangle(
                        (c + 0.06, r + 0.06),
                        0.88,
                        0.88,
                        facecolor=fill_hex,
                        edgecolor="#0F172A",
                        linewidth=0.8,
                        alpha=alpha,
                    )
                    ax.add_patch(rect)
                    raw_label = g.sample_name or coord
                    wrapped = textwrap.wrap(raw_label, width=12, max_lines=2, placeholder="...")
                    label_txt = "\n".join(wrapped) if wrapped else coord
                    name_fs = 5.0 if (cols > 12 or len(wrapped) > 1) else 6.0
                    ax.text(c + 0.5, r + 0.42, label_txt, ha="center", va="center", fontsize=name_fs, color="#0F172A")
                    ax.text(
                        c + 0.5,
                        r + 0.78,
                        f"{int(round(g.fill_fraction * 100))}%",
                        ha="center",
                        va="center",
                        fontsize=5.2,
                        color="#1E293B",
                    )
                else:
                    rect = patches.Rectangle(
                        (c + 0.06, r + 0.06),
                        0.88,
                        0.88,
                        facecolor="#F8FAFC",
                        edgecolor="#CBD5E1",
                        linewidth=0.6,
                    )
                    ax.add_patch(rect)
                    ax.text(c + 0.5, r + 0.5, coord, ha="center", va="center", fontsize=6, color="#94A3B8")

        fig.tight_layout()
        fd, tmp_png = tempfile.mkstemp(prefix=".blc_box_", suffix=".png", dir=parent or ".")
        try:
            with os.fdopen(fd, "wb") as handle:
                fig.savefig(handle, format="png", dpi=180)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_png, target)
        except Exception:
            if os.path.exists(tmp_png):
                try:
                    os.remove(tmp_png)
                except OSError:
                    pass
            raise
    finally:
        plt.close(fig)
    return target


def export_facility_overview_png(
    snapshot: InventoryVisualSnapshot,
    output_path: str,
    colorblind_safe: bool = False,
) -> str:
    """Render a static cold-chain unit occupancy overview PNG (optional [viz] extra)."""
    try:
        import matplotlib  # type: ignore
        matplotlib.use("Agg", force=False)
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "Static PNG export requires optional extras: pip install 'biolabcalc[viz]'"
        ) from exc

    target = os.path.abspath(output_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    labels = [f"{u.name} ({u.unit_type})" for u in snapshot.units] or ["No Units"]
    occ_vals = [u.occupancy_pct for u in snapshot.units] or [0.0]
    colors = [
        ("#0072B2" if colorblind_safe else (u.accent_hex or "#1D4ED8"))
        for u in snapshot.units
    ] or ["#64748B"]

    fig = plt.figure(figsize=(8.0, max(3.5, len(labels) * 0.65 + 1.4)), dpi=180)
    try:
        ax = fig.add_subplot(111)
        y_pos = list(range(len(labels)))
        ax.barh(y_pos, occ_vals, color=colors, edgecolor="#0F172A", linewidth=0.8)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels, fontsize=9)
        ax.set_xlim(0, 100)
        ax.set_xlabel("Slot Occupancy (%)")
        ax.set_title(
            f"BioLabCalc Cold-Chain Overview ({snapshot.total_units} units, {snapshot.total_tubes} tubes)",
            fontsize=11,
            fontweight="bold",
        )
        fig.tight_layout()
        fig.savefig(target, format="png", dpi=180)
    finally:
        plt.close(fig)
    return target
