"""Zero-dependency frozen-dataclass (TEA) engine for tubes, freezer boxes, and general reagents."""

from __future__ import annotations

import csv
import datetime
import json
import math
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .molecular_weight import (
    calculate_dna_mw,
    calculate_protein_mw,
    calculate_rna_mw,
    estimate_mw_from_length,
    get_nanodrop_a260_factor,
)
from .resource_registry import (
    COMMON_REAGENT_ACRONYMS,
    LabResourceRegistry,
    _custom_fields_to_dict,
    _find_acronym_spec,
    _format_components_summary,
    _normalize_custom_fields,
    _safe_float,
    _safe_int,
    _sanitize_nullable_text,
    ReagentComponent,
    parse_aliases,
)
from .seq_utils import clean_sequence, reverse_complement, translate_dna

_LAB_SEARCH_SYNONYMS: Tuple[Tuple[str, str], ...] = (
    ("rna polymerase", "rnap"),
    ("dna polymerase", "dnap"),
)


def expand_lab_search_variants(query: str) -> Tuple[str, ...]:
    """Expand a search query into normalized lowercase forms including common enzyme/reagent shorthand."""
    q_low = re.sub(r"\s+", " ", (query or "").strip().lower())
    if not q_low:
        return ()
    variants: List[str] = [q_low]
    for long_form, short_form in _LAB_SEARCH_SYNONYMS:
        if long_form in q_low:
            v = re.sub(r"\s+", " ", q_low.replace(long_form, short_form)).strip()
            if v and v not in variants:
                variants.append(v)
        if short_form in q_low:
            v = re.sub(
                r"(?<![a-z])" + re.escape(short_form) + r"\b|\b" + re.escape(short_form) + r"\b",
                " " + long_form + " ",
                q_low,
            )
            v = re.sub(r"\s+", " ", v).strip()
            if v and v not in variants:
                variants.append(v)
    return tuple(variants)


def text_matches_lab_query(query: str, haystack: str) -> bool:
    """Match a lab search query using substring, compact alphanumeric form, all-tokens, or enzyme shorthand."""
    if not query or not query.strip():
        return True
    hay_low = (haystack or "").lower()
    if not hay_low:
        return False
    hay_compact = re.sub(r"[^a-z0-9]+", "", hay_low)
    variants = expand_lab_search_variants(query)
    for var in variants:
        if var in hay_low:
            return True
        var_compact = re.sub(r"[^a-z0-9]+", "", var)
        if len(var_compact) >= 4 and var_compact in hay_compact:
            return True
        tokens = re.findall(r"[a-z0-9]+", var)
        if tokens and all(
            (tok in hay_low) or (len(tok) >= 4 and tok in hay_compact)
            for tok in tokens
        ):
            return True
    return False


def sequence_links_match(
    seq_a: Optional[str],
    seq_b: Optional[str],
    min_overlap: int = 12,
) -> bool:
    """Check whether two biological sequences match directly, by substring, or via 6-frame translation."""
    a = clean_sequence(seq_a or "").upper()
    b = clean_sequence(seq_b or "").upper()
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_s = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= min_overlap and short in long_s:
        return True

    nt_chars = set("ATGCUN")
    a_is_nt = set(a).issubset(nt_chars) and len(a) >= 30
    b_is_nt = set(b).issubset(nt_chars) and len(b) >= 30
    if a_is_nt == b_is_nt:
        return False

    nt_seq, aa_seq = (a, b) if a_is_nt else (b, a)
    if len(aa_seq) < 10:
        return False
    dna = nt_seq.replace("U", "T")
    min_aa = min(len(aa_seq), 12)
    aa_probe = aa_seq[:min_aa]
    for strand in (dna, reverse_complement(dna)):
        for frame in (0, 1, 2):
            sub_nt = strand[frame:]
            usable = len(sub_nt) - (len(sub_nt) % 3)
            if usable < min_aa * 3:
                continue
            translated = translate_dna(sub_nt[:usable], to_stop=False)
            if aa_probe in translated or translated[:min_aa] in aa_seq:
                return True
    return False


VALID_SAMPLE_TYPES: Tuple[str, ...] = (
    "Plasmid",
    "Glycerol Stock",
    "Aptamer (RNA)",
    "Aptamer (DNA)",
    "RNA",
    "DNA / PCR",
    "Primer / Oligo",
    "Protein",
    "Enzyme",
    "Antibody",
    "Buffer",
    "Loading Buffer",
    "Loading Dye",
    "Reagent",
    "Antibiotic",
    "Detergent",
    "Reducing Agent",
    "NTP / dNTP",
    "Marker / Ladder",
    "Media",
    "Other",
)

VALID_CONCENTRATION_UNITS: Tuple[str, ...] = (
    "M",
    "mM",
    "uM",
    "nM",
    "pM",
    "ng/uL",
    "ug/uL",
    "ug/mL",
    "mg/mL",
    "g/L",
    "ng",
    "ug",
    "mg",
    "g",
    "%",
    "% w/v",
    "% v/v",
    "% w/w",
    "X",
    "U/uL",
    "U/mL",
    "Units",
    "A260",
    "OD600",
    "CFU/mL",
    "copies/uL",
)

VALID_VOLUME_UNITS: Tuple[str, ...] = ("uL", "mL", "L")

DEFAULT_FREEZER_NAME: str = "-80°C Cryo Vault"

VALID_TUBE_TYPES: Tuple[str, ...] = (
    "",
    "0.2 mL PCR",
    "0.5 mL microfuge",
    "1.5 mL microfuge",
    "2.0 mL cryovial",
    "15 mL conical",
    "50 mL conical",
    "100 mL bottle",
    "250 mL bottle",
    "500 mL bottle",
    "1 L bottle",
    "2 L bottle",
    "4 L carboy",
    "10 L carboy",
    "20 L carboy",
    "100 mL amber bottle",
    "250 mL amber bottle",
    "10 mm quartz cuvette",
    "1.0 mL cuvette",
    "3.0 mL cuvette",
    "5 mm NMR tube",
    "2 mL HPLC vial",
    "20 mL scintillation/HPLC vial",
    "20 mL scintillation vial",
    "T25 flask",
    "T75 vented culture flask",
    "T75 flask",
    "T175 flask",
    "250 mL baffled Erlenmeyer",
    "250 mL shake flask",
    "1 L shake flask",
    "Amicon spin concentrator",
    "15 mL Amicon spin concentrator",
    "FPLC SEC column",
    "SPR sensor chip",
)

VALID_PREP_SCALES: Tuple[str, ...] = (
    "",
    "Miniprep",
    "Midiprep",
    "Maxiprep",
    "Gigaprep",
    "PCR",
    "IVT",
    "Small-Scale",
    "Large-Scale",
    "Stock Prep",
    "Commercial",
)


def _csv_safe_cell(val: Any) -> str:
    """Neutralize spreadsheet formula-injection prefixes on CSV export."""
    if val is None:
        return ""
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _atomic_write_text(path: str, content: str, prefix: str = ".blc_") -> str:
    """Atomically write UTF-8 text content via tempfile + fsync + os.replace."""
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return target


def normalize_volume_unit(raw: Optional[str]) -> str:
    """Normalize common volume unit casing/micro-symbols to 'uL', 'mL', or 'L'."""
    u = _sanitize_nullable_text(raw) or "uL"
    u_low = u.lower().replace("µ", "u")
    if u_low == "ul":
        return "uL"
    if u_low == "ml":
        return "mL"
    if u_low == "l":
        return "L"
    raise ValueError(f"Unsupported volume_unit {raw!r}; expected one of {VALID_VOLUME_UNITS}")


def normalize_storage_buffer_fields(
    buffer_or_solvent: Optional[str],
    composition_summary: Optional[str],
    ph: Optional[Any],
    ph_temp_c: Optional[Any],
) -> Tuple[Optional[str], Optional[str], Optional[float], Optional[float]]:
    """Mirror single-sided buffer descriptions and validate 0-14 pH range."""
    buf = _sanitize_nullable_text(buffer_or_solvent)
    comp = _sanitize_nullable_text(composition_summary)
    if buf is not None and comp is None:
        comp = buf
    elif comp is not None and buf is None:
        buf = comp
    ph_val = _safe_float(ph)
    if ph_val is not None and (ph_val < 0.0 or ph_val > 14.0):
        raise ValueError(f"pH must be between 0 and 14, got {ph_val}")
    temp_val = _safe_float(ph_temp_c)
    return buf, comp, ph_val, temp_val


def normalize_owner_fields(
    owner: Optional[str],
    maker_id: Optional[str],
    owner_id: Optional[str],
    is_communal: Optional[Any],
    sample_type: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str], bool]:
    """Normalize maker/owner identifiers and infer default communal flag."""
    owner_clean = _sanitize_nullable_text(owner)
    maker_clean = _sanitize_nullable_text(maker_id)
    owner_id_clean = _sanitize_nullable_text(owner_id)
    if owner_id_clean is None and maker_clean is not None:
        owner_id_clean = maker_clean
    if maker_clean is None and owner_id_clean is not None:
        maker_clean = owner_id_clean
    if owner_clean is None and owner_id_clean is not None:
        owner_clean = owner_id_clean
    if is_communal is None:
        stype_low = (_sanitize_nullable_text(sample_type) or "").lower()
        comm_val = stype_low in ("buffer", "loading buffer", "reagent", "media")
    elif isinstance(is_communal, str):
        comm_val = is_communal.strip().lower() in ("1", "true", "yes", "y", "communal", "shared")
    else:
        comm_val = bool(is_communal)
    return owner_clean, maker_clean, owner_id_clean, comm_val


def _normalize_conc_unit(raw: Optional[str], acronym_spec: Optional[Dict[str, Any]] = None) -> Optional[str]:
    u = _sanitize_nullable_text(raw)
    if not u:
        return None
    u_low = u.lower().replace("µ", "u")
    mapping = {
        "m": "M",
        "mm": "mM",
        "um": "uM",
        "nm": "nM",
        "pm": "pM",
        "ng/ul": "ng/uL",
        "ug/ul": "ug/uL",
        "ug/ml": "ug/mL",
        "mg/ml": "mg/mL",
        "g/l": "g/L",
        "ng": "ng",
        "ug": "ug",
        "mg": "mg",
        "g": "g",
        "% w/v": "% w/v",
        "%w/v": "% w/v",
        "% v/v": "% v/v",
        "%v/v": "% v/v",
        "% w/w": "% w/w",
        "%w/w": "% w/w",
        "x": "X",
        "u/ul": "U/uL",
        "u/ml": "U/mL",
        "units": "Units",
        "a260": "A260",
        "od260": "A260",
        "od600": "OD600",
        "cfu/ml": "CFU/mL",
        "copies/ul": "copies/uL",
    }
    if u_low in mapping:
        return mapping[u_low]
    if u_low == "%":
        if acronym_spec and acronym_spec.get("default_unit") in ("% w/v", "% v/v", "% w/w"):
            return str(acronym_spec["default_unit"])
        return "% w/v"
    return u


_FRACTION_PATTERNS: Tuple[Tuple[str, str], ...] = (
    (r"\b(?:flow[-\s_]*through|flowthrough|ft)\b", "Flow-Through"),
    (r"\bunbound\b", "Unbound"),
    (r"\belut(?:ion|e|ed)?\b", "Elution"),
    (r"\bwash(?:es)?\b", "Wash"),
    (r"\bbound\b", "Bound"),
    (r"\binput\b", "Input"),
)


def extract_cycle_and_fraction(name: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Extract SELEX/purification cycle (e.g. 'R5') and fraction point (e.g. 'Elution', 'Flow-Through')."""
    text = _sanitize_nullable_text(name)
    if not text:
        return None, None
    cyc: Optional[str] = None
    m_cyc = re.search(r"(?<![A-Za-z0-9])(?:R|Round\s*|Cycle\s*|C)(\d{1,3})(?![A-Za-z0-9])", text, flags=re.IGNORECASE)
    if m_cyc:
        cyc = f"R{int(m_cyc.group(1))}"
    frac: Optional[str] = None
    for pat, label in _FRACTION_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            frac = label
            break
    return cyc, frac


def parse_reagent_shorthand(text: str) -> Dict[str, Any]:
    """Parse human lab shorthand such as '10% APS', '0.5 M EDTA pH 8.0', or '6X Loading Dye'."""
    raw = _sanitize_nullable_text(text)
    if not raw:
        return {
            "clean_name": "",
            "conc_value": None,
            "conc_unit": None,
            "ph": None,
            "acronym_hit": None,
            "cycle_number": None,
            "fraction_point": None,
        }

    ph_val: Optional[float] = None
    working = raw
    ph_match = re.search(r"\bpH\s*[=:]?\s*(\d+(?:\.\d+)?)\b", working, flags=re.IGNORECASE)
    if ph_match:
        ph_val = float(ph_match.group(1))
        working = (working[: ph_match.start()] + " " + working[ph_match.end() :]).strip()

    conc_val: Optional[float] = None
    conc_unit: Optional[str] = None
    clean_name = working

    # Check leading concentration + unit pattern
    m = re.match(
        r"^\s*(\d+(?:\.\d+)?)\s*(%\s*(?:w/v|v/v|w/w)|%|X|x|mM|uM|µM|nM|pM|M|ng/uL|ng/µL|ug/uL|µg/uL|ug/mL|µg/mL|mg/mL|g/L|U/uL|U/µL|U/mL|Units|A260|OD260)(?=\s|$)\s*(.+)$",
        working,
        flags=re.IGNORECASE,
    )
    if m:
        conc_val = float(m.group(1))
        raw_unit = m.group(2).strip()
        remainder = m.group(3).strip()
        acronym_hit = _find_acronym_spec(working) or _find_acronym_spec(remainder)
        conc_unit = _normalize_conc_unit(raw_unit, acronym_hit)
        # Preserve X-fold prefix on canonical multi-component buffers like '10X TBE' or '6X DNA Loading Dye'
        if conc_unit == "X" and acronym_hit is not None and str(acronym_hit.get("default_unit", "")).upper() == "X":
            clean_name = str(acronym_hit.get("name") or working)
        else:
            clean_name = remainder or working
    else:
        acronym_hit = _find_acronym_spec(working)

    if ph_val is None and acronym_hit is not None and acronym_hit.get("ph") is not None:
        ph_val = float(acronym_hit["ph"])

    cyc_num, frac_pt = extract_cycle_and_fraction(raw)

    return {
        "clean_name": clean_name,
        "conc_value": conc_val,
        "conc_unit": conc_unit,
        "ph": ph_val,
        "acronym_hit": acronym_hit,
        "cycle_number": cyc_num,
        "fraction_point": frac_pt,
    }


def _volume_to_ul(value: Optional[float], unit: str = "uL") -> Optional[float]:
    if value is None:
        return None
    u = normalize_volume_unit(unit)
    if u == "uL":
        return float(value)
    if u == "mL":
        return float(value) * 1000.0
    return float(value) * 1_000_000.0


def _ul_to_unit(volume_ul: Optional[float], unit: str = "uL") -> Optional[float]:
    if volume_ul is None:
        return None
    try:
        u = normalize_volume_unit(unit)
    except ValueError:
        return float(volume_ul)
    if u == "uL":
        return round(float(volume_ul), 4)
    if u == "mL":
        return round(float(volume_ul) / 1000.0, 6)
    return round(float(volume_ul) / 1_000_000.0, 6)


BOX_LAYOUT_PRESETS: Dict[str, Tuple[str, int, int]] = {
    "5x5": ("5x5", 5, 5),
    "8x8": ("8x8", 8, 8),
    "9x9": ("9x9", 9, 9),
    "10x10": ("10x10", 10, 10),
    # Half boxes
    "5x9": ("5x9", 5, 9),
    "9x5": ("9x5", 9, 5),
    "5x10": ("5x10", 5, 10),
    "10x5": ("10x5", 10, 5),
    "4x9": ("4x9", 4, 9),
    "9x4": ("9x4", 9, 4),
    "half": ("5x9", 5, 9),
    "half_box": ("5x9", 5, 9),
    "half-box": ("5x9", 5, 9),
    "halfbox": ("5x9", 5, 9),
    "half_9x9": ("5x9", 5, 9),
    "half_10x10": ("5x10", 5, 10),
    # Trays and multi-well plates
    "tray": ("4x6", 4, 6),
    "6-well": ("2x3", 2, 3),
    "6_well": ("2x3", 2, 3),
    "12-well": ("3x4", 3, 4),
    "12_well": ("3x4", 3, 4),
    "24-well": ("4x6", 4, 6),
    "24_well": ("4x6", 4, 6),
    "24-tray": ("4x6", 4, 6),
    "24_tray": ("4x6", 4, 6),
    "4x6": ("4x6", 4, 6),
    "48-well": ("6x8", 6, 8),
    "48_well": ("6x8", 6, 8),
    "48-tray": ("6x8", 6, 8),
    "48_tray": ("6x8", 6, 8),
    "6x8": ("6x8", 6, 8),
    "96-well": ("8x12", 8, 12),
    "96_well": ("8x12", 8, 12),
    "96-tray": ("8x12", 8, 12),
    "96_tray": ("8x12", 8, 12),
    "8x12": ("8x12", 8, 12),
    "384-well": ("16x24", 16, 24),
    "384_well": ("16x24", 16, 24),
    "384-tray": ("16x24", 16, 24),
    "384_tray": ("16x24", 16, 24),
    "16x24": ("16x24", 16, 24),
}

SLOT_CAPACITY_PRESETS: Dict[int, Tuple[str, int, int]] = {
    6: ("2x3", 2, 3),
    12: ("3x4", 3, 4),
    24: ("4x6", 4, 6),
    25: ("5x5", 5, 5),
    36: ("4x9", 4, 9),
    45: ("5x9", 5, 9),
    48: ("6x8", 6, 8),
    50: ("5x10", 5, 10),
    64: ("8x8", 8, 8),
    81: ("9x9", 9, 9),
    96: ("8x12", 8, 12),
    100: ("10x10", 10, 10),
    384: ("16x24", 16, 24),
}

_CONTAINER_BOX_TYPES = frozenset({"general_reagents", "shelf", "fridge", "cabinet"})


def resolve_box_dimensions(
    box_type: Optional[str] = None,
    rows: Optional[int] = None,
    cols: Optional[int] = None,
    slots: Optional[int] = None,
) -> Tuple[str, int, int]:
    """Resolve standard boxes, half-boxes, trays, or explicit RxC layouts into (box_type, rows, cols)."""
    b_raw = (_sanitize_nullable_text(box_type) or "").lower().replace(" ", "_")
    r_val = int(rows) if rows is not None else None
    c_val = int(cols) if cols is not None else None

    if b_raw in _CONTAINER_BOX_TYPES:
        return b_raw, max(1, r_val or 10), max(1, c_val or 10)

    if b_raw:
        if b_raw in BOX_LAYOUT_PRESETS:
            norm_t, pr, pc = BOX_LAYOUT_PRESETS[b_raw]
            eff_r = pr if (r_val is None or (r_val, c_val) == (9, 9) and (pr, pc) != (9, 9)) else r_val
            eff_c = pc if (c_val is None or (r_val, c_val) == (9, 9) and (pr, pc) != (9, 9)) else c_val
            return norm_t, eff_r, eff_c
        m = re.match(r"^(\d+)x(\d+)$", b_raw)
        if m:
            mr, mc = int(m.group(1)), int(m.group(2))
            if not (1 <= mr <= 26) or mc < 1:
                raise ValueError(f"Unsupported grid dimensions {box_type!r}; rows must be 1..26 and cols >= 1")
            eff_r = mr if (r_val is None or (r_val, c_val) == (9, 9) and (mr, mc) != (9, 9)) else r_val
            eff_c = mc if (c_val is None or (r_val, c_val) == (9, 9) and (mr, mc) != (9, 9)) else c_val
            return f"{eff_r}x{eff_c}", eff_r, eff_c

    if r_val is not None and c_val is not None and (r_val, c_val) != (9, 9):
        if not (1 <= r_val <= 26) or c_val < 1:
            raise ValueError("rows must be 1..26 and cols must be >= 1")
        return (b_raw or f"{r_val}x{c_val}"), r_val, c_val

    if slots is not None:
        s_int = int(slots)
        if s_int in SLOT_CAPACITY_PRESETS:
            return SLOT_CAPACITY_PRESETS[s_int]
        side = max(1, min(26, int(math.ceil(math.sqrt(max(1, s_int))))))
        cols_auto = max(1, int(math.ceil(s_int / side)))
        return f"{side}x{cols_auto}", side, cols_auto

    final_r = r_val if r_val is not None else 9
    final_c = c_val if c_val is not None else 9
    if not (1 <= final_r <= 26) or final_c < 1:
        raise ValueError("rows must be 1..26 and cols must be >= 1")
    return (b_raw or f"{final_r}x{final_c}"), final_r, final_c


# ---------------------------------------------------------------------------
# Frozen Domain Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FreezerBoxSpec:
    """Immutable specification of a physical freezer box or general reagent shelf/folder."""

    box_id: str
    box_label: str
    freezer_name: str
    box_type: str = "9x9"
    rows: int = 9
    cols: int = 9
    color_tag: str = "blue"
    rack_or_shelf: Optional[str] = None
    storage_temp: Optional[str] = None
    tube_type: Optional[str] = None
    description: Optional[str] = None
    default_maker_id: Optional[str] = None
    default_owner_id: Optional[str] = None
    default_communal: bool = False

    def __post_init__(self) -> None:
        bid = _sanitize_nullable_text(self.box_id) or str(uuid.uuid4())[:8]
        blabel = _sanitize_nullable_text(self.box_label)
        fname = _sanitize_nullable_text(self.freezer_name)
        if not blabel:
            raise ValueError("FreezerBoxSpec.box_label is required")
        if not fname:
            raise ValueError("FreezerBoxSpec.freezer_name is required")
        btype_raw = _sanitize_nullable_text(self.box_type) or "9x9"
        rows_raw = int(self.rows)
        cols_raw = int(self.cols)
        btype, rows, cols = resolve_box_dimensions(box_type=btype_raw, rows=rows_raw, cols=cols_raw)
        if rows <= 0 or cols <= 0 or rows > 26:
            raise ValueError("rows must be 1..26 and cols must be a positive integer")

        object.__setattr__(self, "box_id", bid)
        object.__setattr__(self, "box_label", blabel)
        object.__setattr__(self, "freezer_name", fname)
        object.__setattr__(self, "box_type", btype)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "cols", cols)
        object.__setattr__(self, "color_tag", (_sanitize_nullable_text(self.color_tag) or "blue").lower())
        object.__setattr__(self, "rack_or_shelf", _sanitize_nullable_text(self.rack_or_shelf))
        object.__setattr__(self, "storage_temp", _sanitize_nullable_text(self.storage_temp))
        object.__setattr__(self, "tube_type", _sanitize_nullable_text(self.tube_type))
        object.__setattr__(self, "description", _sanitize_nullable_text(self.description))
        dm = _sanitize_nullable_text(self.default_maker_id)
        do = _sanitize_nullable_text(self.default_owner_id) or dm
        object.__setattr__(self, "default_maker_id", dm)
        object.__setattr__(self, "default_owner_id", do)
        object.__setattr__(self, "default_communal", bool(self.default_communal))

    @classmethod
    def from_slot_count(
        cls,
        box_label: str,
        freezer_name: str,
        slots: int = 81,
        color_tag: str = "blue",
        box_id: Optional[str] = None,
        rack_or_shelf: Optional[str] = None,
        storage_temp: Optional[str] = None,
        tube_type: Optional[str] = None,
        description: Optional[str] = None,
        box_type: Optional[str] = None,
        default_maker_id: Optional[str] = None,
        default_owner_id: Optional[str] = None,
        default_communal: bool = False,
    ) -> "FreezerBoxSpec":
        btype, rows, cols = resolve_box_dimensions(box_type=box_type, slots=int(slots) if box_type is None else int(slots))
        return cls(
            box_id=box_id or f"box_{re.sub(r'[^A-Za-z0-9]+', '_', box_label.lower()).strip('_')}",
            box_label=box_label,
            freezer_name=freezer_name,
            box_type=btype,
            rows=rows,
            cols=cols,
            color_tag=color_tag,
            rack_or_shelf=rack_or_shelf,
            storage_temp=storage_temp,
            tube_type=tube_type,
            description=description,
            default_maker_id=default_maker_id,
            default_owner_id=default_owner_id,
            default_communal=default_communal,
        )

    def iter_slots(self) -> Tuple[str, ...]:
        """Return ordered slot coordinates (e.g. A1..I9 for 9x9)."""
        slots: List[str] = []
        for r in range(self.rows):
            row_letter = chr(ord("A") + r)
            for c in range(1, self.cols + 1):
                slots.append(f"{row_letter}{c}")
        return tuple(slots)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "box_id": self.box_id,
            "box_label": self.box_label,
            "freezer_name": self.freezer_name,
            "box_type": self.box_type,
            "rows": self.rows,
            "cols": self.cols,
            "color_tag": self.color_tag,
            "rack_or_shelf": self.rack_or_shelf,
            "storage_temp": self.storage_temp,
            "tube_type": self.tube_type,
            "description": self.description,
            "default_maker_id": self.default_maker_id,
            "default_owner_id": self.default_owner_id,
            "default_communal": self.default_communal,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FreezerBoxSpec":
        return cls(
            box_id=str(data.get("box_id") or ""),
            box_label=str(data.get("box_label") or data.get("name") or "Box"),
            freezer_name=str(data.get("freezer_name") or data.get("freezer") or "Freezer 1"),
            box_type=str(data.get("box_type") or "9x9"),
            rows=int(data.get("rows") or 9),
            cols=int(data.get("cols") or 9),
            color_tag=str(data.get("color_tag") or "blue"),
            rack_or_shelf=data.get("rack_or_shelf") or data.get("shelf"),
            storage_temp=data.get("storage_temp"),
            tube_type=data.get("tube_type"),
            description=data.get("description"),
            default_maker_id=data.get("default_maker_id"),
            default_owner_id=data.get("default_owner_id"),
            default_communal=bool(data.get("default_communal", False)),
        )


@dataclass(frozen=True)
class TubeRecord:
    """Immutable record for a physical laboratory tube, reagent bottle, or stock."""

    tube_id: str
    sample_name: str
    sample_type: Optional[str] = None
    alt_names: Tuple[str, ...] = ()
    sequence_ref: Optional[str] = None
    sequence: Optional[str] = None
    cycle_number: Optional[str] = None
    box_id: Optional[str] = None
    box_label: Optional[str] = None
    box_color: Optional[str] = None
    freezer_location: Optional[str] = None
    rack_or_shelf: Optional[str] = None
    slot: Optional[str] = None
    barcode: Optional[str] = None
    tube_type: Optional[str] = None
    volume_ul: Optional[float] = None
    initial_volume_ul: Optional[float] = None
    volume_unit: str = "uL"
    concentration_value: Optional[float] = None
    concentration_unit: Optional[str] = None
    mw_da: Optional[float] = None
    molecular_weight_kda: Optional[float] = None
    length_bp: Optional[int] = None
    composition_summary: Optional[str] = None
    composition_json: Optional[str] = None
    buffer_or_solvent: Optional[str] = None
    ph: Optional[float] = None
    ph_temp_c: Optional[float] = None
    protein_type: Optional[str] = None
    prep_scale: Optional[str] = None
    is_large_scale: Optional[bool] = None
    is_purified_single_band: Optional[bool] = None
    is_commercial: Optional[bool] = None
    vendor: Optional[str] = None
    reference_number: Optional[str] = None
    lot_number: Optional[str] = None
    date_made: Optional[str] = None
    expiration_date: Optional[str] = None
    freeze_thaw_cycles: int = 0
    max_freeze_thaw: Optional[int] = None
    contents: Optional[str] = None
    owner: Optional[str] = None
    maker_id: Optional[str] = None
    owner_id: Optional[str] = None
    is_communal: Optional[bool] = None
    notes: Optional[str] = None
    modifiers: Tuple[Tuple[str, Any], ...] = ()
    custom_fields: Tuple[Tuple[str, Any], ...] = ()
    status: Optional[str] = None

    def __post_init__(self) -> None:
        tid = _sanitize_nullable_text(self.tube_id) or str(uuid.uuid4())[:10]
        sname = _sanitize_nullable_text(self.sample_name)
        if not sname:
            raise ValueError("TubeRecord.sample_name is required")

        v_unit = normalize_volume_unit(self.volume_unit)

        vol_ul = _safe_float(self.volume_ul)
        init_ul = _safe_float(self.initial_volume_ul)
        if vol_ul is not None and vol_ul < 0:
            raise ValueError("volume_ul cannot be negative")
        if init_ul is not None and init_ul < 0:
            raise ValueError("initial_volume_ul cannot be negative")
        if init_ul is None and vol_ul is not None:
            init_ul = vol_ul

        conc_val = _safe_float(self.concentration_value)
        if conc_val is not None and conc_val < 0:
            raise ValueError("concentration_value cannot be negative")

        seq_raw = _sanitize_nullable_text(self.sequence)
        cleaned_seq = clean_sequence(seq_raw) if seq_raw else None
        if cleaned_seq == "":
            cleaned_seq = None

        mw_da = _safe_float(self.mw_da)
        mw_kda = _safe_float(self.molecular_weight_kda)
        if mw_da is not None and mw_da < 0:
            raise ValueError("mw_da cannot be negative")
        if mw_kda is not None and mw_kda < 0:
            raise ValueError("molecular_weight_kda cannot be negative")

        length_bp = _safe_int(self.length_bp)
        if length_bp is None and cleaned_seq:
            length_bp = len(cleaned_seq)

        ft = _safe_int(self.freeze_thaw_cycles)
        ft_val = max(0, ft or 0)
        max_ft = _safe_int(self.max_freeze_thaw)

        object.__setattr__(self, "tube_id", tid)
        object.__setattr__(self, "sample_name", sname)
        object.__setattr__(self, "sample_type", _sanitize_nullable_text(self.sample_type))
        object.__setattr__(self, "alt_names", parse_aliases(self.alt_names))
        object.__setattr__(self, "sequence_ref", _sanitize_nullable_text(self.sequence_ref))
        object.__setattr__(self, "sequence", cleaned_seq)
        object.__setattr__(self, "cycle_number", _sanitize_nullable_text(self.cycle_number))
        object.__setattr__(self, "box_id", _sanitize_nullable_text(self.box_id))
        object.__setattr__(self, "box_label", _sanitize_nullable_text(self.box_label))
        object.__setattr__(self, "box_color", _sanitize_nullable_text(self.box_color))
        object.__setattr__(self, "freezer_location", _sanitize_nullable_text(self.freezer_location))
        object.__setattr__(self, "rack_or_shelf", _sanitize_nullable_text(self.rack_or_shelf))
        object.__setattr__(self, "slot", _sanitize_nullable_text(self.slot))
        object.__setattr__(self, "barcode", _sanitize_nullable_text(self.barcode))
        object.__setattr__(self, "tube_type", _sanitize_nullable_text(self.tube_type))
        object.__setattr__(self, "volume_ul", vol_ul)
        object.__setattr__(self, "initial_volume_ul", init_ul)
        object.__setattr__(self, "volume_unit", v_unit)
        object.__setattr__(self, "concentration_value", conc_val)
        object.__setattr__(self, "concentration_unit", _normalize_conc_unit(self.concentration_unit))
        object.__setattr__(self, "mw_da", mw_da)
        object.__setattr__(self, "molecular_weight_kda", mw_kda)
        object.__setattr__(self, "length_bp", length_bp)
        norm_buf, norm_comp, norm_ph, norm_ph_temp = normalize_storage_buffer_fields(
            self.buffer_or_solvent,
            self.composition_summary,
            self.ph,
            self.ph_temp_c,
        )
        object.__setattr__(self, "composition_summary", norm_comp)
        object.__setattr__(self, "composition_json", _sanitize_nullable_text(self.composition_json))
        object.__setattr__(self, "buffer_or_solvent", norm_buf)
        object.__setattr__(self, "ph", norm_ph)
        object.__setattr__(self, "ph_temp_c", norm_ph_temp)
        object.__setattr__(self, "protein_type", _sanitize_nullable_text(self.protein_type))
        object.__setattr__(self, "prep_scale", _sanitize_nullable_text(self.prep_scale))
        object.__setattr__(
            self,
            "is_large_scale",
            bool(self.is_large_scale) if self.is_large_scale is not None else None,
        )
        object.__setattr__(
            self,
            "is_purified_single_band",
            bool(self.is_purified_single_band) if self.is_purified_single_band is not None else None,
        )
        object.__setattr__(
            self,
            "is_commercial",
            bool(self.is_commercial) if self.is_commercial is not None else None,
        )
        object.__setattr__(self, "vendor", _sanitize_nullable_text(self.vendor))
        object.__setattr__(self, "reference_number", _sanitize_nullable_text(self.reference_number))
        object.__setattr__(self, "lot_number", _sanitize_nullable_text(self.lot_number))
        object.__setattr__(self, "date_made", _sanitize_nullable_text(self.date_made))
        object.__setattr__(self, "expiration_date", _sanitize_nullable_text(self.expiration_date))
        object.__setattr__(self, "freeze_thaw_cycles", ft_val)
        object.__setattr__(self, "max_freeze_thaw", max_ft)
        object.__setattr__(self, "contents", _sanitize_nullable_text(self.contents))
        owner_clean, maker_clean, owner_id_clean, comm_val = normalize_owner_fields(
            self.owner,
            self.maker_id,
            self.owner_id,
            self.is_communal,
            self.sample_type,
        )

        object.__setattr__(self, "owner", owner_clean)
        object.__setattr__(self, "maker_id", maker_clean)
        object.__setattr__(self, "owner_id", owner_id_clean)
        object.__setattr__(self, "is_communal", comm_val)
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))
        object.__setattr__(self, "modifiers", _normalize_custom_fields(self.modifiers))
        object.__setattr__(self, "custom_fields", _normalize_custom_fields(self.custom_fields))
        object.__setattr__(self, "status", _sanitize_nullable_text(self.status))

    @property
    def volume_in_unit(self) -> Optional[float]:
        return _ul_to_unit(self.volume_ul, self.volume_unit)

    @property
    def mw_source(self) -> str:
        if self.mw_da is not None or self.molecular_weight_kda is not None:
            return "Manual"
        if self.sequence:
            return "Exact Sequence"
        for candidate in (self.sample_name, self.sequence_ref) + self.alt_names:
            if candidate:
                spec = _find_acronym_spec(candidate)
                if spec is not None and spec.get("mw_da") is not None:
                    return "Acronym / Catalog"
        if self.length_bp is not None and self.length_bp > 0:
            return "Est. Length"
        return "Unknown"

    def calculate_effective_mw_da(self, method: Optional[str] = None) -> Optional[float]:
        """Compute effective MW (Da) from manual overrides, sequence, catalog, or length."""
        if self.mw_da is not None and self.mw_da > 0:
            return float(self.mw_da)
        if self.molecular_weight_kda is not None and self.molecular_weight_kda > 0:
            return round(float(self.molecular_weight_kda) * 1000.0, 2)
        if self.sequence:
            stype = (self.sample_type or "").lower()
            if "protein" in stype or "enzyme" in stype or "antibody" in stype:
                return calculate_protein_mw(self.sequence).average_mw
            if "rna" in stype or "u" in self.sequence.upper():
                return calculate_rna_mw(self.sequence).average_mw
            is_ds = any(tok in stype for tok in ("plasmid", "dsdna", "pcr", "vector"))
            return calculate_dna_mw(self.sequence, double_stranded=is_ds).average_mw
        for candidate in (self.sample_name, self.sequence_ref) + self.alt_names:
            if candidate:
                spec = _find_acronym_spec(candidate)
                if spec is not None and spec.get("mw_da") is not None:
                    return float(spec["mw_da"])
        if self.length_bp is not None and self.length_bp > 0:
            return estimate_mw_from_length(self.length_bp, self.sample_type, method=method)
        return None

    @property
    def effective_mw_da(self) -> Optional[float]:
        return self.calculate_effective_mw_da()

    def _molar_conc_um(self) -> Optional[float]:
        val = self.concentration_value
        unit = self.concentration_unit
        if val is None or not unit:
            return None
        factors = {"m": 1e6, "mm": 1e3, "um": 1.0, "nm": 1e-3, "pm": 1e-6}
        factor = factors.get(unit.lower())
        return float(val) * factor if factor is not None else None

    def calculate_estimated_conc_ng_ul(self, method: Optional[str] = None) -> Optional[float]:
        """Convert concentration (ng/uL, mg/mL, % w/v, A260, molarity, or mass/vol) to ng/uL."""
        val = self.concentration_value
        unit = self.concentration_unit
        if val is None or not unit:
            return None
        u_low = unit.lower()
        mass_conc_factors = {
            "ng/ul": 1.0,
            "ug/ml": 1.0,
            "ug/ul": 1000.0,
            "mg/ml": 1000.0,
            "g/l": 1000.0,
            "%": 10000.0,
            "% w/v": 10000.0,
        }
        if u_low in mass_conc_factors:
            return round(float(val) * mass_conc_factors[u_low], 4)
        if u_low in ("a260", "od260"):
            return round(float(val) * get_nanodrop_a260_factor(self.sample_type), 4)
        molar_um = self._molar_conc_um()
        if molar_um is not None:
            mw = self.calculate_effective_mw_da(method=method)
            if mw is not None and mw > 0:
                return round((molar_um * mw) / 1000.0, 4)
            return None
        if self.volume_ul is not None and self.volume_ul > 0:
            abs_ng_factors = {"ng": 1.0, "ug": 1000.0, "mg": 1e6, "g": 1e9}
            if u_low in abs_ng_factors:
                return round((float(val) * abs_ng_factors[u_low]) / float(self.volume_ul), 4)
        return None

    @property
    def estimated_conc_ng_ul(self) -> Optional[float]:
        return self.calculate_estimated_conc_ng_ul()

    @property
    def total_amount_mg(self) -> Optional[float]:
        val = self.concentration_value
        unit = self.concentration_unit
        if val is None or not unit:
            return None
        u_low = unit.lower()
        abs_mg = {"mg": 1.0, "g": 1000.0, "ug": 1e-3, "ng": 1e-6}
        if u_low in abs_mg:
            res = float(val) * abs_mg[u_low]
            return round(res, 9 if u_low == "ng" else 6)
        vol_ul = self.volume_ul
        if vol_ul is None:
            return None
        conc_ng_ul = self.calculate_estimated_conc_ng_ul()
        if conc_ng_ul is not None:
            return round((conc_ng_ul * float(vol_ul)) / 1e6, 9 if u_low == "ng/ul" else 6)
        return None

    @property
    def total_amount_ug(self) -> Optional[float]:
        mg = self.total_amount_mg
        return round(mg * 1000.0, 4) if mg is not None else None

    @property
    def total_amount_ng(self) -> Optional[float]:
        mg = self.total_amount_mg
        return round(mg * 1e6, 4) if mg is not None else None

    @property
    def solute_volume_ml(self) -> Optional[float]:
        if self.concentration_value is None or self.concentration_unit != "% v/v" or self.volume_ul is None:
            return None
        return round((self.volume_ul / 1000.0) * (self.concentration_value / 100.0), 6)

    def calculate_estimated_molarity_um(self, method: Optional[str] = None) -> Optional[float]:
        """Compute molarity in uM from direct molar units, mass/vol, or A260."""
        molar_um = self._molar_conc_um()
        if molar_um is not None:
            u_low = (self.concentration_unit or "").lower()
            digits = 9 if u_low == "pm" else (6 if u_low == "nm" else 4)
            return round(molar_um, digits)
        mw = self.calculate_effective_mw_da(method=method)
        if mw is None or mw <= 0:
            return None
        conc_ng_ul = self.calculate_estimated_conc_ng_ul(method=method)
        if conc_ng_ul is not None:
            return round((conc_ng_ul / mw) * 1000.0, 4)
        return None

    @property
    def estimated_molarity_um(self) -> Optional[float]:
        return self.calculate_estimated_molarity_um()

    def calculate_total_amount_pmol(self, method: Optional[str] = None) -> Optional[float]:
        """Compute total molar amount in picomoles (pmol) across volume and concentration/MW."""
        molar_um = self.calculate_estimated_molarity_um(method=method)
        if molar_um is not None and self.volume_ul is not None:
            return round(molar_um * self.volume_ul, 4)
        ng = self.total_amount_ng
        mw = self.calculate_effective_mw_da(method=method)
        if ng is not None and mw is not None and mw > 0:
            return round((ng / mw) * 1000.0, 4)
        return None

    @property
    def total_amount_pmol(self) -> Optional[float]:
        return self.calculate_total_amount_pmol()

    def calculate_total_amount_nmol(self, method: Optional[str] = None) -> Optional[float]:
        """Compute total molar amount in nanomoles (nmol)."""
        pmol = self.calculate_total_amount_pmol(method=method)
        return round(pmol / 1000.0, 6) if pmol is not None else None

    @property
    def total_amount_nmol(self) -> Optional[float]:
        return self.calculate_total_amount_nmol()

    @property
    def total_activity_units(self) -> Optional[float]:
        if self.concentration_value is None or not self.concentration_unit:
            return None
        u = self.concentration_unit
        if u == "Units":
            return round(self.concentration_value, 4)
        if self.volume_ul is None:
            return None
        if u == "U/uL":
            return round(self.concentration_value * self.volume_ul, 4)
        if u == "U/mL":
            return round(self.concentration_value * (self.volume_ul / 1000.0), 4)
        return None

    @property
    def working_volume_1x_ml(self) -> Optional[float]:
        if self.concentration_unit != "X" or self.concentration_value is None or self.volume_ul is None:
            return None
        return round((self.volume_ul * self.concentration_value) / 1000.0, 4)

    @property
    def loading_buffer_add_per_10ul_sample_ul(self) -> Optional[float]:
        if self.concentration_unit != "X" or self.concentration_value is None or self.concentration_value <= 1.0:
            return None
        return round(10.0 / (self.concentration_value - 1.0), 3)

    @property
    def is_expired(self) -> bool:
        if not self.expiration_date:
            return False
        try:
            exp = datetime.date.fromisoformat(self.expiration_date[:10])
            return exp < datetime.date.today()
        except ValueError:
            return False

    @property
    def is_freeze_thaw_exceeded(self) -> bool:
        return self.max_freeze_thaw is not None and self.freeze_thaw_cycles >= self.max_freeze_thaw

    @property
    def effective_status(self) -> str:
        if self.status and self.status in ("Empty", "Depleted"):
            return self.status
        if self.volume_ul is not None and self.volume_ul <= 0:
            return "Depleted"
        if self.is_expired:
            return "Expired"
        if self.volume_ul is not None:
            if self.initial_volume_ul and self.initial_volume_ul > 0 and (self.volume_ul / self.initial_volume_ul) <= 0.15:
                return "Low Vol"
            if self.volume_unit == "uL" and self.volume_ul <= 5.0:
                return "Low Vol"
        return self.status or "Active"

    def custom_fields_dict(self) -> Dict[str, Any]:
        return _custom_fields_to_dict(self.custom_fields)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tube_id": self.tube_id,
            "sample_name": self.sample_name,
            "sample_type": self.sample_type,
            "alt_names": list(self.alt_names),
            "sequence_ref": self.sequence_ref,
            "sequence": self.sequence,
            "cycle_number": self.cycle_number,
            "box_id": self.box_id,
            "box_label": self.box_label,
            "box_color": self.box_color,
            "freezer_location": self.freezer_location,
            "rack_or_shelf": self.rack_or_shelf,
            "slot": self.slot,
            "barcode": self.barcode,
            "tube_type": self.tube_type,
            "volume_ul": self.volume_ul,
            "initial_volume_ul": self.initial_volume_ul,
            "volume_unit": self.volume_unit,
            "concentration_value": self.concentration_value,
            "concentration_unit": self.concentration_unit,
            "mw_da": self.mw_da,
            "molecular_weight_kda": self.molecular_weight_kda,
            "length_bp": self.length_bp,
            "composition_summary": self.composition_summary,
            "composition_json": self.composition_json,
            "buffer_or_solvent": self.buffer_or_solvent,
            "ph": self.ph,
            "ph_temp_c": self.ph_temp_c,
            "protein_type": self.protein_type,
            "prep_scale": self.prep_scale,
            "is_large_scale": self.is_large_scale,
            "is_purified_single_band": self.is_purified_single_band,
            "is_commercial": self.is_commercial,
            "vendor": self.vendor,
            "reference_number": self.reference_number,
            "lot_number": self.lot_number,
            "date_made": self.date_made,
            "expiration_date": self.expiration_date,
            "freeze_thaw_cycles": self.freeze_thaw_cycles,
            "max_freeze_thaw": self.max_freeze_thaw,
            "contents": self.contents,
            "owner": self.owner,
            "maker_id": self.maker_id,
            "owner_id": self.owner_id,
            "is_communal": self.is_communal,
            "notes": self.notes,
            "modifiers": _custom_fields_to_dict(self.modifiers),
            "custom_fields": _custom_fields_to_dict(self.custom_fields),
            "status": self.effective_status,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TubeRecord":
        v_unit = _sanitize_nullable_text(data.get("volume_unit")) or "uL"
        vol_ul = _safe_float(data.get("volume_ul"))
        if vol_ul is None and data.get("volume") is not None:
            vol_ul = _volume_to_ul(_safe_float(data.get("volume")), v_unit)
        return cls(
            tube_id=str(data.get("tube_id") or ""),
            sample_name=str(data.get("sample_name") or data.get("name") or ""),
            sample_type=data.get("sample_type"),
            alt_names=parse_aliases(data.get("alt_names") or data.get("alt_name")),
            sequence_ref=data.get("sequence_ref"),
            sequence=data.get("sequence"),
            cycle_number=data.get("cycle_number"),
            box_id=data.get("box_id"),
            box_label=data.get("box_label"),
            box_color=data.get("box_color"),
            freezer_location=data.get("freezer_location"),
            rack_or_shelf=data.get("rack_or_shelf"),
            slot=data.get("slot"),
            barcode=data.get("barcode"),
            tube_type=data.get("tube_type"),
            volume_ul=vol_ul,
            initial_volume_ul=_safe_float(data.get("initial_volume_ul")),
            volume_unit=v_unit,
            concentration_value=_safe_float(data.get("concentration_value")),
            concentration_unit=data.get("concentration_unit"),
            mw_da=_safe_float(data.get("mw_da")),
            molecular_weight_kda=_safe_float(data.get("molecular_weight_kda")),
            length_bp=_safe_int(data.get("length_bp")),
            composition_summary=data.get("composition_summary"),
            composition_json=data.get("composition_json"),
            buffer_or_solvent=data.get("buffer_or_solvent"),
            ph=_safe_float(data.get("ph")),
            ph_temp_c=_safe_float(data.get("ph_temp_c")),
            protein_type=data.get("protein_type"),
            prep_scale=data.get("prep_scale"),
            is_large_scale=data.get("is_large_scale"),
            is_purified_single_band=data.get("is_purified_single_band"),
            is_commercial=data.get("is_commercial"),
            vendor=data.get("vendor"),
            reference_number=data.get("reference_number"),
            lot_number=data.get("lot_number"),
            date_made=data.get("date_made"),
            expiration_date=data.get("expiration_date"),
            freeze_thaw_cycles=_safe_int(data.get("freeze_thaw_cycles")) or 0,
            max_freeze_thaw=_safe_int(data.get("max_freeze_thaw")),
            contents=data.get("contents"),
            owner=data.get("owner"),
            maker_id=data.get("maker_id"),
            owner_id=data.get("owner_id"),
            is_communal=data.get("is_communal"),
            notes=data.get("notes"),
            modifiers=_normalize_custom_fields(data.get("modifiers")),
            custom_fields=_normalize_custom_fields(data.get("custom_fields")),
            status=data.get("status"),
        )


def enrich_from_registry(
    tube: TubeRecord,
    registry: Optional[LabResourceRegistry] = None,
) -> TubeRecord:
    """Enrich a TubeRecord with shorthand parsing, acronym MWs, and SQLite catalog metadata."""
    updates: Dict[str, Any] = {}
    parsed = parse_reagent_shorthand(tube.sample_name)

    if tube.concentration_value is None and parsed.get("conc_value") is not None:
        updates["concentration_value"] = parsed["conc_value"]
        updates["concentration_unit"] = parsed["conc_unit"]
    if tube.ph is None and parsed.get("ph") is not None:
        updates["ph"] = parsed["ph"]

    hit: Optional[Dict[str, Any]] = None
    candidates = [
        tube.sequence_ref,
        parsed.get("clean_name"),
        tube.sample_name,
    ] + list(tube.alt_names)

    for cand in candidates:
        c = _sanitize_nullable_text(cand)
        if not c:
            continue
        if registry is not None:
            hit = registry.lookup_by_name(c, fallback_acronyms=True)
        else:
            spec = _find_acronym_spec(c)
            if spec is not None:
                comps = [
                    ReagentComponent(
                        component_name=cp["component_name"],
                        component_acronym=cp.get("component_acronym"),
                        conc_value=cp.get("conc_value"),
                        conc_unit=cp.get("conc_unit"),
                        mw_da=cp.get("mw_da"),
                    )
                    for cp in spec.get("components", ())
                ]
                hit = {
                    "name": spec.get("name") or c,
                    "acronym": spec.get("acronym"),
                    "alt_names": list(spec.get("alt_names", ())),
                    "category": spec.get("category"),
                    "mw_da": spec.get("mw_da"),
                    "mw_kda": round(spec["mw_da"] / 1000.0, 3) if spec.get("mw_da") else None,
                    "length": None,
                    "sequence": None,
                    "composition_summary": _format_components_summary(comps),
                    "ph": spec.get("ph"),
                    "vendor": None,
                    "reference_number": None,
                    "protein_type": None,
                }
        if hit is not None:
            break

    if hit is not None:
        if tube.mw_da is None and hit.get("mw_da") is not None:
            updates["mw_da"] = hit["mw_da"]
        if tube.molecular_weight_kda is None and hit.get("mw_kda") is not None:
            updates["molecular_weight_kda"] = hit["mw_kda"]
        if tube.length_bp is None and hit.get("length") is not None:
            updates["length_bp"] = hit["length"]
        if tube.sequence is None and hit.get("sequence"):
            updates["sequence"] = hit["sequence"]
        if tube.composition_summary is None and hit.get("composition_summary"):
            updates["composition_summary"] = hit["composition_summary"]
        if tube.buffer_or_solvent is None and (hit.get("composition_summary") or tube.composition_summary):
            updates["buffer_or_solvent"] = hit.get("composition_summary") or tube.composition_summary
        if tube.ph is None and hit.get("ph") is not None:
            updates["ph"] = hit["ph"]
        if tube.vendor is None and hit.get("vendor"):
            updates["vendor"] = hit["vendor"]
        if tube.reference_number is None and hit.get("reference_number"):
            updates["reference_number"] = hit["reference_number"]
        if tube.protein_type is None and hit.get("protein_type"):
            updates["protein_type"] = hit["protein_type"]

        merged_aliases = list(tube.alt_names)
        for cand_alias in [hit.get("name"), hit.get("acronym")] + list(hit.get("alt_names") or []):
            if cand_alias and str(cand_alias).lower() != tube.sample_name.lower():
                merged_aliases.append(str(cand_alias))
        new_aliases = parse_aliases(merged_aliases)
        if new_aliases != tube.alt_names:
            updates["alt_names"] = new_aliases

    return replace(tube, **updates) if updates else tube


# ---------------------------------------------------------------------------
# Immutable TubeInventory Container
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TubeInventory:
    """Immutable TEA container of FreezerBoxSpec and TubeRecord collections."""

    boxes: Tuple[FreezerBoxSpec, ...] = ()
    tubes: Tuple[TubeRecord, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "boxes", tuple(self.boxes or ()))
        object.__setattr__(self, "tubes", tuple(self.tubes or ()))

    def get_box(self, box_id_or_label: str) -> Optional[FreezerBoxSpec]:
        q = (box_id_or_label or "").strip().lower()
        for b in self.boxes:
            if b.box_id.lower() == q or b.box_label.lower() == q:
                return b
        return None

    def get_tube(self, tube_id: str) -> Optional[TubeRecord]:
        for t in self.tubes:
            if t.tube_id == tube_id:
                return t
        return None

    def add_box(self, box: FreezerBoxSpec) -> "TubeInventory":
        updated = [b for b in self.boxes if b.box_id != box.box_id]
        updated.append(box)
        return replace(self, boxes=tuple(updated))

    def add_tube(self, tube: TubeRecord) -> "TubeInventory":
        box = self.get_box(tube.box_id or tube.box_label or "")
        if box is not None:
            eff_maker = tube.maker_id or box.default_maker_id
            eff_owner = tube.owner_id or box.default_owner_id or eff_maker
            eff_comm = tube.is_communal or box.default_communal
            tube = replace(
                tube,
                box_id=tube.box_id or box.box_id,
                box_label=tube.box_label or box.box_label,
                box_color=tube.box_color or box.color_tag,
                freezer_location=tube.freezer_location or box.freezer_name,
                rack_or_shelf=tube.rack_or_shelf or box.rack_or_shelf,
                maker_id=eff_maker,
                owner_id=eff_owner,
                is_communal=eff_comm,
            )
        updated = [t for t in self.tubes if t.tube_id != tube.tube_id]
        updated.append(tube)
        return replace(self, tubes=tuple(updated))

    def place_aliquots(
        self,
        base_tube: TubeRecord,
        box_id: str,
        slots: Sequence[str],
        volume_each_ul: Optional[float] = None,
    ) -> "TubeInventory":
        if not slots:
            raise ValueError("slots must be non-empty")
        box = self.get_box(box_id)
        inv = self
        for idx, slot in enumerate(slots, start=1):
            aliquot_id = f"{base_tube.tube_id}_aliquot_{idx}"
            t = replace(
                base_tube,
                tube_id=aliquot_id,
                box_id=box.box_id if box else box_id,
                box_label=(box.box_label if box else base_tube.box_label),
                box_color=(box.color_tag if box else base_tube.box_color),
                freezer_location=(box.freezer_name if box else base_tube.freezer_location),
                rack_or_shelf=(box.rack_or_shelf if box else base_tube.rack_or_shelf),
                slot=slot,
                volume_ul=volume_each_ul if volume_each_ul is not None else base_tube.volume_ul,
                initial_volume_ul=(
                    volume_each_ul if volume_each_ul is not None else base_tube.initial_volume_ul
                ),
            )
            inv = inv.add_tube(t)
        return inv

    def consume_volume(
        self,
        tube_id: str,
        volume_ul: float,
        increment_freeze_thaw: bool = True,
    ) -> "TubeInventory":
        consume = float(volume_ul)
        if consume < 0:
            raise ValueError("Cannot consume a negative volume")
        target = self.get_tube(tube_id)
        if target is None:
            raise KeyError(f"Tube '{tube_id}' not found")
        current = target.volume_ul if target.volume_ul is not None else 0.0
        remaining = max(0.0, round(current - consume, 4))
        ft = target.freeze_thaw_cycles + (1 if increment_freeze_thaw else 0)
        new_status = "Depleted" if remaining <= 0.0 else None
        updated = replace(
            target,
            volume_ul=remaining,
            freeze_thaw_cycles=ft,
            status=new_status,
        )
        return self.add_tube(updated)

    def move_tube(
        self,
        tube_id: str,
        target_box_id: str,
        target_slot: str,
        target_freezer: Optional[str] = None,
    ) -> "TubeInventory":
        target = self.get_tube(tube_id)
        if target is None:
            raise KeyError(f"Tube '{tube_id}' not found")
        box = self.get_box(target_box_id)
        updated = replace(
            target,
            box_id=box.box_id if box else target_box_id,
            box_label=box.box_label if box else target.box_label,
            box_color=box.color_tag if box else target.box_color,
            freezer_location=target_freezer or (box.freezer_name if box else target.freezer_location),
            rack_or_shelf=box.rack_or_shelf if box else target.rack_or_shelf,
            slot=target_slot,
        )
        return self.add_tube(updated)

    def merge_tubes(
        self,
        incoming_tubes: Sequence[TubeRecord],
        conflict_policy: str = "upsert",
    ) -> Tuple["TubeInventory", Dict[str, int]]:
        """Merge imported tubes into inventory under conflict_policy ('upsert', 'skip', 'error')."""
        policy = conflict_policy.lower().strip()
        if policy not in ("upsert", "skip", "error"):
            raise ValueError(f"Invalid conflict_policy {conflict_policy!r}")

        inv = self
        stats = {"inserted": 0, "updated": 0, "skipped": 0}
        slot_index = {
            (cand.box_id, cand.slot): cand
            for cand in inv.tubes
            if cand.box_id and cand.slot
        }
        for tube in incoming_tubes:
            existing = inv.get_tube(tube.tube_id)
            if existing is None and tube.box_id and tube.slot:
                existing = slot_index.get((tube.box_id, tube.slot))
            if existing is not None:
                if policy == "error":
                    raise ValueError(
                        f"Conflict on tube_id={tube.tube_id} / box={tube.box_id} slot={tube.slot}"
                    )
                if policy == "skip":
                    stats["skipped"] += 1
                    continue
                tube = replace(tube, tube_id=existing.tube_id)
                inv = inv.add_tube(tube)
                stats["updated"] += 1
            else:
                inv = inv.add_tube(tube)
                stats["inserted"] += 1
        return inv, stats

    def filter_tubes(
        self,
        query: str = "",
        sample_type: Optional[str] = None,
        protein_type: Optional[str] = None,
        cycle_number: Optional[str] = None,
        box_id: Optional[str] = None,
        box_label: Optional[str] = None,
        freezer_location: Optional[str] = None,
        status: Optional[str] = None,
        sequence_query: Optional[str] = None,
        registry: Optional[LabResourceRegistry] = None,
    ) -> Tuple[TubeRecord, ...]:
        """Search tubes across name, aliases, cycle, composition, custom fields, ref #, sequence, and linked registry entries."""
        q = (query or "").strip()
        seq_q = clean_sequence(sequence_query).lower() if sequence_query else ""
        st_q = (sample_type or "").strip().lower()
        pt_q = (protein_type or "").strip().lower()
        cyc_q = (cycle_number or "").strip().lower()
        bid_q = (box_id or "").strip().lower()
        blab_q = (box_label or "").strip().lower()
        frz_q = (freezer_location or "").strip().lower()
        stat_q = (status or "").strip().lower()

        catalog_items: List[Dict[str, Any]] = []
        matched_cat_seqs: List[str] = []
        matched_cat_names: set = set()
        if registry is not None:
            catalog_items = registry.search_catalog(query="", category=None, include_sequence_match=True)
            for item in catalog_items:
                item_hay = " ".join(
                    str(p)
                    for p in (
                        item.get("name"),
                        item.get("acronym"),
                        " ".join(item.get("alt_names") or []),
                        item.get("category"),
                        item.get("protein_type"),
                        item.get("notes"),
                        item.get("reference_number"),
                        item.get("sequence"),
                    )
                    if p
                )
                q_hit = (not q) or text_matches_lab_query(q, item_hay)
                s_hit = (not seq_q) or (
                    bool(item.get("sequence"))
                    and (
                        seq_q in clean_sequence(str(item["sequence"])).lower()
                        or sequence_links_match(seq_q, str(item["sequence"]))
                    )
                )
                if q_hit and s_hit and (q or seq_q):
                    if item.get("name"):
                        matched_cat_names.add(str(item["name"]).strip().lower())
                    if item.get("acronym"):
                        matched_cat_names.add(str(item["acronym"]).strip().lower())
                    for al in item.get("alt_names") or []:
                        if al:
                            matched_cat_names.add(str(al).strip().lower())
                    if item.get("sequence"):
                        matched_cat_seqs.append(str(item["sequence"]))

        matched: List[TubeRecord] = []
        for t in self.tubes:
            if st_q and (t.sample_type or "").lower() != st_q:
                continue
            if pt_q and pt_q not in (t.protein_type or "").lower():
                continue
            if cyc_q and (t.cycle_number or "").lower() != cyc_q:
                continue
            if bid_q and (t.box_id or "").lower() != bid_q:
                continue
            if blab_q and blab_q not in (t.box_label or "").lower():
                continue
            if frz_q and frz_q not in (t.freezer_location or "").lower():
                continue
            if stat_q and t.effective_status.lower() != stat_q:
                continue

            linked_texts: List[str] = []
            tube_refs = {
                str(x).strip().lower()
                for x in (
                    t.sample_name,
                    t.sequence_ref,
                    t.custom_fields_dict().get("construct_id"),
                    *t.alt_names,
                )
                if x and str(x).strip()
            }
            for item in catalog_items:
                item_keys = {
                    str(k).strip().lower()
                    for k in [item.get("name"), item.get("acronym")] + list(item.get("alt_names") or [])
                    if k and str(k).strip()
                }
                if (tube_refs & item_keys) or (t.sequence and item.get("sequence") and sequence_links_match(t.sequence, str(item["sequence"]))):
                    linked_texts.extend(
                        str(x)
                        for x in (
                            item.get("name"),
                            item.get("acronym"),
                            " ".join(item.get("alt_names") or []),
                            item.get("category"),
                            item.get("protein_type"),
                            item.get("notes"),
                            item.get("sequence"),
                        )
                        if x
                    )

            if seq_q:
                seq_matched = bool(
                    t.sequence and (
                        seq_q in clean_sequence(t.sequence).lower()
                        or sequence_links_match(seq_q, t.sequence)
                    )
                ) or any(seq_q in clean_sequence(lt).lower() for lt in linked_texts)
                if not seq_matched:
                    continue

            if q:
                custom_kv = " ".join(f"{k} {v}" for k, v in t.custom_fields)
                haystack = " ".join(
                    str(x)
                    for x in (
                        t.tube_id,
                        t.sample_name,
                        t.sample_type,
                        t.protein_type,
                        " ".join(t.alt_names),
                        t.barcode,
                        t.reference_number,
                        t.lot_number,
                        t.vendor,
                        t.contents,
                        t.composition_summary,
                        t.buffer_or_solvent,
                        t.sequence_ref,
                        t.sequence,
                        t.owner_id,
                        t.maker_id,
                        t.owner,
                        t.cycle_number,
                        t.box_label,
                        t.freezer_location,
                        t.slot,
                        t.notes,
                        custom_kv,
                        " ".join(linked_texts),
                    )
                    if x
                )
                name_or_seq_linked = bool(tube_refs & matched_cat_names) or (
                    bool(t.sequence) and any(sequence_links_match(t.sequence, cs) for cs in matched_cat_seqs)
                )
                if not name_or_seq_linked and not text_matches_lab_query(q, haystack):
                    continue
            matched.append(t)
        return tuple(matched)

    def next_free_slot(self, box_id_or_label: str) -> Optional[str]:
        """Scan row-major coordinates of a box and return its first empty slot."""
        box = self.get_box(box_id_or_label)
        if box is None:
            return None
        occupied = {
            t.slot.upper()
            for t in self.tubes
            if t.box_id == box.box_id and t.slot
        }
        for slot in box.iter_slots():
            if slot.upper() not in occupied:
                return slot
        return None

    def clone_tube(
        self,
        tube_id: str,
        new_slot: Optional[str] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Tuple["TubeInventory", TubeRecord]:
        """Duplicate an existing tube into a new slot with optional metadata overrides."""
        source = self.get_tube(tube_id)
        if source is None:
            raise KeyError(f"Tube '{tube_id}' not found")
        target_box_id = (overrides or {}).get("box_id") or source.box_id
        chosen_slot = new_slot
        if not chosen_slot and target_box_id:
            chosen_slot = self.next_free_slot(target_box_id)
        existing_ids = {t.tube_id for t in self.tubes}
        idx = 1
        cand_id = f"{source.tube_id}_copy_{idx}"
        while cand_id in existing_ids:
            idx += 1
            cand_id = f"{source.tube_id}_copy_{idx}"

        fields: Dict[str, Any] = {
            "tube_id": cand_id,
            "slot": chosen_slot.upper() if chosen_slot else source.slot,
            "freeze_thaw_cycles": 0,
        }
        if overrides:
            fields.update(overrides)
        cloned = replace(source, **fields)
        return self.add_tube(cloned), cloned

    def detect_alerts(
        self,
        low_volume_threshold_ul: float = 15.0,
        expiring_within_days: int = 30,
        user_db_path: Optional[str] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Identify expired, expiring soon, low-volume, freeze-thaw, duplicate, and alumni handoff alerts."""
        alerts: Dict[str, List[Dict[str, Any]]] = {
            "expired": [],
            "expiring_soon": [],
            "low_volume": [],
            "freeze_thaw_warning": [],
            "storage_buffer_warning": [],
            "duplicate_names_across_boxes": [],
            "alumni_non_communal_tubes": [],
        }
        box_map = {b.box_id: b for b in self.boxes if b.box_id}
        today = datetime.date.today()
        soon_cutoff = today + datetime.timedelta(days=max(0, int(expiring_within_days)))

        # Load lab_users only if explicit path provided or default SQLite exists
        alumni_users: Dict[str, Any] = {}
        try:
            from .lab_users import list_users
            from .resource_registry import get_default_registry_db_path

            check_db = user_db_path or get_default_registry_db_path()
            if check_db and "\n" not in check_db and len(check_db) < 255 and Path(check_db).is_file():
                for u in list_users(db_path=check_db, alumni_only=True):
                    alumni_users[u.user_id.lower()] = u
        except Exception:
            alumni_users = {}

        name_boxes: Dict[str, List[TubeRecord]] = {}
        for t in self.tubes:
            base_info = {
                "tube_id": t.tube_id,
                "sample_name": t.sample_name,
                "box_label": t.box_label,
                "slot": t.slot,
                "volume_ul": t.volume_ul,
                "owner_id": t.owner_id or t.maker_id,
                "is_communal": t.is_communal,
            }
            if t.is_expired:
                alerts["expired"].append({**base_info, "expiration_date": t.expiration_date})
            elif t.expiration_date:
                try:
                    exp_d = datetime.date.fromisoformat(t.expiration_date[:10])
                    if today <= exp_d <= soon_cutoff:
                        alerts["expiring_soon"].append(
                            {
                                **base_info,
                                "expiration_date": t.expiration_date,
                                "days_remaining": (exp_d - today).days,
                            }
                        )
                except ValueError:
                    pass

            if t.volume_ul is not None:
                is_pct_low = bool(
                    t.initial_volume_ul
                    and t.initial_volume_ul > 0
                    and (t.volume_ul / t.initial_volume_ul) <= 0.15
                )
                if t.volume_ul <= 0 or t.volume_ul <= low_volume_threshold_ul or is_pct_low:
                    alerts["low_volume"].append({**base_info, "status": t.effective_status})

            if t.is_freeze_thaw_exceeded or (
                t.max_freeze_thaw is not None and t.freeze_thaw_cycles >= max(1, t.max_freeze_thaw - 1)
            ):
                alerts["freeze_thaw_warning"].append(
                    {
                        **base_info,
                        "freeze_thaw_cycles": t.freeze_thaw_cycles,
                        "max_freeze_thaw": t.max_freeze_thaw,
                    }
                )

            buf_text = (t.buffer_or_solvent or t.composition_summary or "").strip()
            buf_low = buf_text.lower()
            box_obj = box_map.get(t.box_id or "")
            temp_hint = ((box_obj.storage_temp if box_obj else None) or t.freezer_location or "").lower()
            is_subzero = "-80" in temp_hint or "-20" in temp_hint
            stype_low = (t.sample_type or "").lower()
            buf_reasons: List[str] = []
            if is_subzero and any(tok in stype_low for tok in ("protein", "enzyme", "antibody")):
                has_cryo = any(c in buf_low for c in ("glycerol", "dmso", "ethylene glycol", "sucrose", "trehalose", "peg"))
                has_aq_buf = not buf_low or any(b in buf_low for b in ("tris", "pbs", "hepes", "mops", "water", "h2o", "buffer"))
                if has_aq_buf and not has_cryo and t.max_freeze_thaw is None:
                    buf_reasons.append("Sub-zero biomolecule storage without documented cryoprotectant (glycerol/DMSO) or freeze-thaw limit")
            if "tris" in buf_low and t.ph is not None and t.ph_temp_c is None:
                buf_reasons.append("Tris buffer pH shifts strongly with temperature (~0.028 pH/C); record ph_temp_c")
            if t.ph is not None and any(tok in stype_low for tok in ("protein", "enzyme", "antibody", "rna", "aptamer")):
                if t.ph < 4.5 or t.ph > 9.5:
                    buf_reasons.append(f"Extreme storage pH ({t.ph}) for {t.sample_type or 'biomolecule'}")
            if "azide" in buf_low or "nan3" in buf_low:
                buf_reasons.append("Contains toxic sodium azide (NaN3); incompatible with HRP and live cells")
            if any(tok in buf_low for tok in ("dtt", "bme", "beta-mercaptoethanol", "2-mercaptoethanol")) and not is_subzero and temp_hint:
                buf_reasons.append("Thiol reducing agent (DTT/BME) oxidizes rapidly unless stored frozen")
            if buf_reasons:
                alerts["storage_buffer_warning"].append(
                    {
                        **base_info,
                        "buffer_or_solvent": t.buffer_or_solvent,
                        "ph": t.ph,
                        "ph_temp_c": t.ph_temp_c,
                        "reasons": buf_reasons,
                    }
                )

            key_name = t.sample_name.strip().lower()
            name_boxes.setdefault(key_name, []).append(t)

            eff_owner = (t.owner_id or t.maker_id or "").strip().lower()
            if not t.is_communal and eff_owner and eff_owner in alumni_users:
                u = alumni_users[eff_owner]
                alerts["alumni_non_communal_tubes"].append(
                    {
                        **base_info,
                        "owner_name": u.full_name,
                        "left_lab_date": u.left_lab_date,
                        "successor_user_id": u.successor_user_id,
                    }
                )

        for _, group in sorted(name_boxes.items()):
            distinct_boxes = {
                (t.box_id or t.box_label or "").strip().lower()
                for t in group
                if (t.box_id or t.box_label)
            }
            if len(distinct_boxes) > 1:
                alerts["duplicate_names_across_boxes"].append(
                    {
                        "sample_name": group[0].sample_name,
                        "box_count": len(distinct_boxes),
                        "boxes": sorted(
                            {(t.box_label or t.box_id or "") for t in group}
                        ),
                        "tube_ids": [t.tube_id for t in group],
                    }
                )

        return alerts

    def summary_stats(self) -> Dict[str, Any]:
        by_type: Dict[str, int] = {}
        by_status: Dict[str, int] = {}
        total_vol_ul = 0.0
        for t in self.tubes:
            st = t.sample_type or "Unspecified"
            by_type[st] = by_type.get(st, 0) + 1
            eff = t.effective_status
            by_status[eff] = by_status.get(eff, 0) + 1
            if t.volume_ul is not None:
                total_vol_ul += t.volume_ul
        return {
            "total_boxes": len(self.boxes),
            "total_tubes": len(self.tubes),
            "total_volume_ul": round(total_vol_ul, 2),
            "by_sample_type": by_type,
            "by_status": by_status,
        }

    def to_json(self, path: str) -> str:
        payload = {
            "boxes": [b.to_dict() for b in self.boxes],
            "tubes": [t.to_dict() for t in self.tubes],
        }
        return _atomic_write_text(path, json.dumps(payload, indent=2), prefix=".blc_inv_")

    @classmethod
    def from_json(cls, path: str) -> "TubeInventory":
        if not path or "\n" in path or len(path) >= 255:
            raise ValueError("Invalid JSON inventory path")
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"Inventory JSON not found: {path}")
        raw = json.loads(p.read_text(encoding="utf-8"))
        boxes = tuple(FreezerBoxSpec.from_dict(b) for b in raw.get("boxes", []))
        tubes = tuple(TubeRecord.from_dict(t) for t in raw.get("tubes", []))
        return cls(boxes=boxes, tubes=tubes)

    def to_csv(self, path: str) -> str:
        custom_keys: List[str] = []
        for t in self.tubes:
            for k, _ in t.custom_fields:
                if k not in custom_keys:
                    custom_keys.append(k)

        base_cols = [
            "tube_id",
            "sample_name",
            "alt_names",
            "sample_type",
            "cycle_number",
            "sequence",
            "freezer_location",
            "rack_or_shelf",
            "box_id",
            "box_label",
            "box_color",
            "slot",
            "tube_type",
            "volume_ul",
            "volume_unit",
            "concentration_value",
            "concentration_unit",
            "mw_da",
            "buffer_or_solvent",
            "composition_summary",
            "ph",
            "ph_temp_c",
            "maker_id",
            "owner_id",
            "is_communal",
            "prep_scale",
            "is_large_scale",
            "is_purified_single_band",
            "vendor",
            "reference_number",
            "date_made",
            "expiration_date",
            "freeze_thaw_cycles",
            "contents",
            "status",
            "notes",
        ] + custom_keys

        target = os.path.abspath(path)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".blc_inv_", suffix=".csv", dir=parent or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=base_cols)
                writer.writeheader()
                for t in self.tubes:
                    cf = t.custom_fields_dict()
                    row = {
                        "tube_id": _csv_safe_cell(t.tube_id),
                        "sample_name": _csv_safe_cell(t.sample_name),
                        "alt_names": _csv_safe_cell(" | ".join(t.alt_names)),
                        "sample_type": _csv_safe_cell(t.sample_type),
                        "cycle_number": _csv_safe_cell(t.cycle_number),
                        "sequence": _csv_safe_cell(t.sequence),
                        "freezer_location": _csv_safe_cell(t.freezer_location),
                        "rack_or_shelf": _csv_safe_cell(t.rack_or_shelf),
                        "box_id": _csv_safe_cell(t.box_id),
                        "box_label": _csv_safe_cell(t.box_label),
                        "box_color": _csv_safe_cell(t.box_color),
                        "slot": _csv_safe_cell(t.slot),
                        "tube_type": _csv_safe_cell(t.tube_type),
                        "volume_ul": t.volume_ul if t.volume_ul is not None else "",
                        "volume_unit": _csv_safe_cell(t.volume_unit),
                        "concentration_value": t.concentration_value if t.concentration_value is not None else "",
                        "concentration_unit": _csv_safe_cell(t.concentration_unit),
                        "mw_da": t.mw_da if t.mw_da is not None else "",
                        "buffer_or_solvent": _csv_safe_cell(t.buffer_or_solvent),
                        "composition_summary": _csv_safe_cell(t.composition_summary),
                        "ph": t.ph if t.ph is not None else "",
                        "ph_temp_c": t.ph_temp_c if t.ph_temp_c is not None else "",
                        "maker_id": _csv_safe_cell(t.maker_id),
                        "owner_id": _csv_safe_cell(t.owner_id),
                        "is_communal": "Yes" if t.is_communal else "No",
                        "prep_scale": _csv_safe_cell(t.prep_scale),
                        "is_large_scale": "" if t.is_large_scale is None else str(t.is_large_scale),
                        "is_purified_single_band": "" if t.is_purified_single_band is None else str(t.is_purified_single_band),
                        "vendor": _csv_safe_cell(t.vendor),
                        "reference_number": _csv_safe_cell(t.reference_number),
                        "date_made": _csv_safe_cell(t.date_made),
                        "expiration_date": _csv_safe_cell(t.expiration_date),
                        "freeze_thaw_cycles": t.freeze_thaw_cycles,
                        "contents": _csv_safe_cell(t.contents),
                        "status": _csv_safe_cell(t.effective_status),
                        "notes": _csv_safe_cell(t.notes),
                    }
                    for ck in custom_keys:
                        row[ck] = _csv_safe_cell(cf.get(ck))
                    writer.writerow(row)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
        return target

    @classmethod
    def from_csv(cls, path: str) -> "TubeInventory":
        if not path or "\n" in path or len(path) >= 255:
            raise ValueError("Invalid CSV inventory path")
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"Inventory CSV not found: {path}")

        known = {
            "tube_id",
            "sample_name",
            "alt_names",
            "sample_type",
            "cycle_number",
            "sequence",
            "freezer_location",
            "rack_or_shelf",
            "box_id",
            "box_label",
            "box_color",
            "slot",
            "tube_type",
            "volume_ul",
            "volume_unit",
            "concentration_value",
            "concentration_unit",
            "mw_da",
            "buffer_or_solvent",
            "composition_summary",
            "ph",
            "ph_temp_c",
            "maker_id",
            "owner_id",
            "is_communal",
            "prep_scale",
            "is_large_scale",
            "is_purified_single_band",
            "vendor",
            "reference_number",
            "date_made",
            "expiration_date",
            "freeze_thaw_cycles",
            "contents",
            "status",
            "notes",
        }

        tubes: List[TubeRecord] = []
        with p.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for raw in reader:
                cleaned = {
                    k: (v[1:] if isinstance(v, str) and v.startswith("'") and len(v) > 1 and v[1] in ("=", "+", "-", "@") else v)
                    for k, v in raw.items()
                }
                if not _sanitize_nullable_text(cleaned.get("sample_name")):
                    continue
                custom: Dict[str, Any] = {}
                for k, v in cleaned.items():
                    if k and k not in known and _sanitize_nullable_text(v) is not None:
                        custom[k] = v
                cleaned["custom_fields"] = custom
                for bkey in ("is_large_scale", "is_purified_single_band", "is_communal"):
                    val = _sanitize_nullable_text(cleaned.get(bkey))
                    if val is None:
                        cleaned[bkey] = None
                    else:
                        cleaned[bkey] = val.lower() in ("true", "1", "yes", "y", "communal", "shared")
                tubes.append(TubeRecord.from_dict(cleaned))
        return cls(tubes=tuple(tubes))
