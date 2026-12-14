"""Offline SQLite Sequence, Protein, Buffer Composition & General Reagent Registry."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .molecular_weight import calculate_dna_mw, calculate_protein_mw, calculate_rna_mw
from .seq_utils import calculate_gc_content, clean_sequence


def get_default_registry_db_path() -> str:
    """Return the configured or default git-ignored offline SQLite registry path."""
    override = os.environ.get("BIOLABCALC_REGISTRY_DB", "").strip()
    if override:
        return override
    return os.path.join(os.getcwd(), ".biolabcalc_data", "lab_registry.sqlite3")


def _sanitize_nullable_text(value: Any) -> Optional[str]:
    """Normalize None, blank strings, and literal 'None' tokens to None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("none", "null"):
        return None
    return text


def _safe_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s or s.lower() in ("none", "null", "na", "n/a"):
            return None
        value = s
    num = float(value)
    if math.isnan(num) or math.isinf(num):
        raise ValueError(f"Numeric value must be finite, got {value!r}")
    return num


def _safe_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s or s.lower() in ("none", "null"):
            return None
        return int(float(s))
    return int(value)


def parse_aliases(raw: Optional[Union[str, Sequence[str]]]) -> Tuple[str, ...]:
    """Parse aliases from delimited string (|, ;, ,) or sequence into a deduplicated tuple."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        tokens = re.split(r"[|;,]", raw)
    else:
        tokens = []
        for item in raw:
            if item is None:
                continue
            tokens.extend(re.split(r"[|;,]", str(item)))

    seen: set = set()
    cleaned: List[str] = []
    for tok in tokens:
        s = tok.strip()
        if not s or s.lower() in ("none", "null"):
            continue
        key = s.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(s)
    return tuple(cleaned)


def format_aliases(aliases: Sequence[str]) -> Optional[str]:
    """Format an alias sequence as a pipe-separated string, or None when empty."""
    cleaned = parse_aliases(list(aliases))
    if not cleaned:
        return None
    return " | ".join(cleaned)


def _normalize_custom_fields(
    raw: Optional[Union[Dict[str, Any], Sequence[Tuple[str, Any]]]]
) -> Tuple[Tuple[str, Any], ...]:
    if raw is None:
        return ()
    items: Iterable[Tuple[str, Any]]
    if isinstance(raw, dict):
        items = raw.items()
    else:
        items = raw
    result: Dict[str, Any] = {}
    for k, v in items:
        key = _sanitize_nullable_text(k)
        if not key:
            continue
        if isinstance(v, str):
            val: Any = _sanitize_nullable_text(v)
        else:
            val = v
        if val is not None:
            result[key] = val
    return tuple(result.items())


def _custom_fields_to_dict(
    fields: Optional[Union[Dict[str, Any], Sequence[Tuple[str, Any]], str]]
) -> Dict[str, Any]:
    if fields is None:
        return {}
    if isinstance(fields, str):
        s = _sanitize_nullable_text(fields)
        if not s:
            return {}
        try:
            loaded = json.loads(s)
            return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}
    if isinstance(fields, dict):
        return dict(fields)
    return {str(k): v for k, v in fields}


# ---------------------------------------------------------------------------
# Built-in Offline Acronym & Standard Buffer Knowledge Base
# ---------------------------------------------------------------------------

COMMON_REAGENT_ACRONYMS: Dict[str, Dict[str, Any]] = {
    "APS": {
        "name": "Ammonium Persulfate",
        "acronym": "APS",
        "alt_names": ("Ammonium persulfate", "Ammonium peroxydisulfate"),
        "category": "reagent",
        "mw_da": 228.20,
        "default_conc": 10.0,
        "default_unit": "% w/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "4C",
        "notes": "Free-radical initiator for PAGE polymerization; prepare fresh or aliquot at -20C.",
    },
    "EDTA": {
        "name": "Ethylenediaminetetraacetic acid",
        "acronym": "EDTA",
        "alt_names": ("EDTA free acid", "EDTA-Na2·2H2O (372.24 Da)", "Disodium EDTA"),
        "category": "chelator",
        "mw_da": 292.24,
        "default_conc": 0.5,
        "default_unit": "M",
        "ph": 8.0,
        "solvent": "H2O",
        "storage_temp": "RT",
        "notes": "Divalent cation chelator; requires NaOH titration to pH 8.0 to dissolve.",
    },
    "SDS": {
        "name": "Sodium Dodecyl Sulfate",
        "acronym": "SDS",
        "alt_names": ("Sodium lauryl sulfate", "SLS"),
        "category": "detergent",
        "mw_da": 288.38,
        "default_conc": 10.0,
        "default_unit": "% w/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
        "notes": "Anionic denaturing detergent.",
    },
    "TEMED": {
        "name": "N,N,N',N'-Tetramethylethylenediamine",
        "acronym": "TEMED",
        "alt_names": ("Tetramethylethylenediamine",),
        "category": "reagent",
        "mw_da": 116.20,
        "default_conc": 100.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "Neat",
        "storage_temp": "4C",
        "notes": "Catalyst for APS-initiated acrylamide polymerization.",
    },
    "DTT": {
        "name": "Dithiothreitol",
        "acronym": "DTT",
        "alt_names": ("Cleland's reagent",),
        "category": "reducing_agent",
        "mw_da": 154.25,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "-20C",
        "notes": "Disulfide reducing agent.",
    },
    "TCEP": {
        "name": "Tris(2-carboxyethyl)phosphine",
        "acronym": "TCEP",
        "alt_names": ("TCEP-HCl",),
        "category": "reducing_agent",
        "mw_da": 286.65,
        "default_conc": 0.5,
        "default_unit": "M",
        "ph": 7.0,
        "solvent": "H2O",
        "storage_temp": "-20C",
        "notes": "Odorless, non-thiol disulfide reducing agent.",
    },
    "BME": {
        "name": "2-Mercaptoethanol",
        "acronym": "BME",
        "alt_names": ("beta-Mercaptoethanol", "2-ME"),
        "category": "reducing_agent",
        "mw_da": 78.13,
        "default_conc": 100.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "Neat",
        "storage_temp": "4C",
        "notes": "Volatile thiol reducing agent (~14.3 M neat).",
    },
    "IPTG": {
        "name": "Isopropyl beta-D-1-thiogalactopyranoside",
        "acronym": "IPTG",
        "alt_names": ("Isopropyl-beta-D-thiogalactoside",),
        "category": "reagent",
        "mw_da": 238.30,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "-20C",
        "notes": "lac operon inducer; sterile-filter 0.22 um.",
    },
    "PMSF": {
        "name": "Phenylmethylsulfonyl fluoride",
        "acronym": "PMSF",
        "alt_names": ("Phenylmethanesulfonyl fluoride",),
        "category": "reagent",
        "mw_da": 174.19,
        "default_conc": 100.0,
        "default_unit": "mM",
        "ph": None,
        "solvent": "Isopropanol",
        "storage_temp": "-20C",
        "notes": "Serine protease inhibitor; unstable in aqueous solution.",
    },
    "Tris": {
        "name": "Tris(hydroxymethyl)aminomethane",
        "acronym": "Tris",
        "alt_names": ("Tris base", "Trizma", "Tris-HCl"),
        "category": "buffer",
        "mw_da": 121.14,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": 8.0,
        "solvent": "H2O",
        "storage_temp": "RT",
        "notes": "Standard biological buffer (pKa ~8.06 at 25C).",
    },
    "HEPES": {
        "name": "4-(2-hydroxyethyl)-1-piperazineethanesulfonic acid",
        "acronym": "HEPES",
        "alt_names": ("HEPES free acid",),
        "category": "buffer",
        "mw_da": 238.30,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": 7.4,
        "solvent": "H2O",
        "storage_temp": "4C",
        "notes": "Good's zwitterionic buffer (pKa ~7.48 at 25C).",
    },
    "MES": {
        "name": "2-(N-morpholino)ethanesulfonic acid",
        "acronym": "MES",
        "alt_names": ("MES monohydrate",),
        "category": "buffer",
        "mw_da": 195.24,
        "default_conc": 0.5,
        "default_unit": "M",
        "ph": 6.0,
        "solvent": "H2O",
        "storage_temp": "4C",
    },
    "MOPS": {
        "name": "3-(N-morpholino)propanesulfonic acid",
        "acronym": "MOPS",
        "alt_names": ("MOPS free acid",),
        "category": "buffer",
        "mw_da": 209.26,
        "default_conc": 0.5,
        "default_unit": "M",
        "ph": 7.0,
        "solvent": "H2O",
        "storage_temp": "4C",
    },
    "NaCl": {
        "name": "Sodium Chloride",
        "acronym": "NaCl",
        "alt_names": ("Sodium chloride",),
        "category": "reagent",
        "mw_da": 58.44,
        "default_conc": 5.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "MgCl2": {
        "name": "Magnesium Chloride",
        "acronym": "MgCl2",
        "alt_names": ("MgCl2·6H2O (203.30 Da)", "Magnesium chloride"),
        "category": "reagent",
        "mw_da": 95.21,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "KCl": {
        "name": "Potassium Chloride",
        "acronym": "KCl",
        "alt_names": ("Potassium chloride",),
        "category": "reagent",
        "mw_da": 74.55,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "CaCl2": {
        "name": "Calcium Chloride",
        "acronym": "CaCl2",
        "alt_names": ("Calcium chloride",),
        "category": "reagent",
        "mw_da": 110.98,
        "default_conc": 1.0,
        "default_unit": "M",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Glycerol": {
        "name": "Glycerol",
        "acronym": "Glycerol",
        "alt_names": ("Glycerin",),
        "category": "reagent",
        "mw_da": 92.09,
        "default_conc": 50.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "BSA": {
        "name": "Bovine Serum Albumin",
        "acronym": "BSA",
        "alt_names": ("Albumin bovine",),
        "category": "protein",
        "mw_da": 66430.0,
        "default_conc": 10.0,
        "default_unit": "mg/mL",
        "ph": None,
        "solvent": "PBS",
        "storage_temp": "-20C",
    },
    "DMSO": {
        "name": "Dimethyl Sulfoxide",
        "acronym": "DMSO",
        "alt_names": ("Dimethyl sulfoxide",),
        "category": "reagent",
        "mw_da": 78.13,
        "default_conc": 100.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "Neat",
        "storage_temp": "RT",
    },
    "EtOH": {
        "name": "Ethanol",
        "acronym": "EtOH",
        "alt_names": ("Ethyl alcohol",),
        "category": "reagent",
        "mw_da": 46.07,
        "default_conc": 70.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "MeOH": {
        "name": "Methanol",
        "acronym": "MeOH",
        "alt_names": ("Methyl alcohol",),
        "category": "reagent",
        "mw_da": 32.04,
        "default_conc": 100.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "Neat",
        "storage_temp": "RT",
    },
    "PEG-8000": {
        "name": "Polyethylene Glycol 8000",
        "acronym": "PEG-8000",
        "alt_names": ("PEG 8000", "PEG8000"),
        "category": "reagent",
        "mw_da": 8000.0,
        "default_conc": 50.0,
        "default_unit": "% w/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Amp": {
        "name": "Ampicillin",
        "acronym": "Amp",
        "alt_names": ("Ampicillin sodium", "Amp100"),
        "category": "antibiotic",
        "mw_da": 349.41,
        "default_conc": 100.0,
        "default_unit": "mg/mL",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "-20C",
    },
    "Kan": {
        "name": "Kanamycin",
        "acronym": "Kan",
        "alt_names": ("Kanamycin sulfate", "Kan50"),
        "category": "antibiotic",
        "mw_da": 484.50,
        "default_conc": 50.0,
        "default_unit": "mg/mL",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "-20C",
    },
    "Cm": {
        "name": "Chloramphenicol",
        "acronym": "Cm",
        "alt_names": ("Chloramphenicol 34", "Cam"),
        "category": "antibiotic",
        "mw_da": 323.13,
        "default_conc": 34.0,
        "default_unit": "mg/mL",
        "ph": None,
        "solvent": "EtOH",
        "storage_temp": "-20C",
    },
    "Spec": {
        "name": "Spectinomycin",
        "acronym": "Spec",
        "alt_names": ("Spectinomycin dihydrochloride",),
        "category": "antibiotic",
        "mw_da": 332.35,
        "default_conc": 50.0,
        "default_unit": "mg/mL",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "-20C",
    },
    "NTP": {
        "name": "Ribonucleoside Triphosphate Mix",
        "acronym": "NTP",
        "alt_names": ("rNTP mix", "NTP mix"),
        "category": "nucleotide",
        "mw_da": 505.0,
        "default_conc": 100.0,
        "default_unit": "mM",
        "ph": 7.5,
        "solvent": "H2O",
        "storage_temp": "-20C",
    },
    "dNTP": {
        "name": "Deoxynucleoside Triphosphate Mix",
        "acronym": "dNTP",
        "alt_names": ("dNTP mix",),
        "category": "nucleotide",
        "mw_da": 487.0,
        "default_conc": 10.0,
        "default_unit": "mM",
        "ph": 7.5,
        "solvent": "H2O",
        "storage_temp": "-20C",
    },
    "Boric Acid": {
        "name": "Boric Acid",
        "acronym": "H3BO3",
        "alt_names": ("Orthoboric acid",),
        "category": "buffer",
        "mw_da": 61.83,
        "default_conc": None,
        "default_unit": None,
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Acetic Acid": {
        "name": "Acetic Acid (Glacial)",
        "acronym": "AcOH",
        "alt_names": ("Glacial acetic acid",),
        "category": "buffer",
        "mw_da": 60.05,
        "default_conc": None,
        "default_unit": None,
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Na2HPO4": {
        "name": "Disodium Hydrogen Phosphate",
        "acronym": "Na2HPO4",
        "alt_names": ("Sodium phosphate dibasic",),
        "category": "buffer",
        "mw_da": 141.96,
        "default_conc": None,
        "default_unit": None,
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "KH2PO4": {
        "name": "Potassium Dihydrogen Phosphate",
        "acronym": "KH2PO4",
        "alt_names": ("Potassium phosphate monobasic",),
        "category": "buffer",
        "mw_da": 136.09,
        "default_conc": None,
        "default_unit": None,
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Bromophenol Blue": {
        "name": "Bromophenol Blue",
        "acronym": "BPB",
        "alt_names": ("Bromphenol blue",),
        "category": "reagent",
        "mw_da": 669.96,
        "default_conc": 0.25,
        "default_unit": "% w/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Xylene Cyanol FF": {
        "name": "Xylene Cyanol FF",
        "acronym": "XCFF",
        "alt_names": ("Xylene cyanol",),
        "category": "reagent",
        "mw_da": 538.61,
        "default_conc": 0.25,
        "default_unit": "% w/v",
        "ph": None,
        "solvent": "H2O",
        "storage_temp": "RT",
    },
    "Formamide": {
        "name": "Formamide",
        "acronym": "Formamide",
        "alt_names": ("Methanamide",),
        "category": "reagent",
        "mw_da": 45.04,
        "default_conc": 100.0,
        "default_unit": "% v/v",
        "ph": None,
        "solvent": "Neat",
        "storage_temp": "4C",
    },
    "10X TBE": {
        "name": "10X TBE",
        "acronym": "10X TBE",
        "alt_names": ("TBE 10X", "10X Tris-Borate-EDTA"),
        "category": "buffer",
        "mw_da": None,
        "default_conc": 10.0,
        "default_unit": "X",
        "ph": 8.3,
        "solvent": "H2O",
        "storage_temp": "RT",
        "default_batch_volume_ml": 1000.0,
        "components": (
            {"component_name": "Tris", "component_acronym": "Tris", "conc_value": 890.0, "conc_unit": "mM", "mw_da": 121.14},
            {"component_name": "Boric Acid", "component_acronym": "H3BO3", "conc_value": 890.0, "conc_unit": "mM", "mw_da": 61.83},
            {"component_name": "EDTA", "component_acronym": "EDTA", "conc_value": 20.0, "conc_unit": "mM", "mw_da": 292.24},
        ),
        "notes": "Electrophoresis running buffer; dilute 1:10 to 1X.",
    },
    "50X TAE": {
        "name": "50X TAE",
        "acronym": "50X TAE",
        "alt_names": ("TAE 50X", "50X Tris-Acetate-EDTA"),
        "category": "buffer",
        "mw_da": None,
        "default_conc": 50.0,
        "default_unit": "X",
        "ph": 8.3,
        "solvent": "H2O",
        "storage_temp": "RT",
        "default_batch_volume_ml": 1000.0,
        "components": (
            {"component_name": "Tris", "component_acronym": "Tris", "conc_value": 2.0, "conc_unit": "M", "mw_da": 121.14},
            {"component_name": "Acetic Acid", "component_acronym": "AcOH", "conc_value": 1.0, "conc_unit": "M", "mw_da": 60.05},
            {"component_name": "EDTA", "component_acronym": "EDTA", "conc_value": 50.0, "conc_unit": "mM", "mw_da": 292.24},
        ),
        "notes": "Agarose gel electrophoresis buffer; dilute 1:50 to 1X.",
    },
    "10X PBS": {
        "name": "10X PBS",
        "acronym": "10X PBS",
        "alt_names": ("PBS 10X", "10X Phosphate-Buffered Saline"),
        "category": "buffer",
        "mw_da": None,
        "default_conc": 10.0,
        "default_unit": "X",
        "ph": 7.4,
        "solvent": "H2O",
        "storage_temp": "RT",
        "default_batch_volume_ml": 1000.0,
        "components": (
            {"component_name": "NaCl", "component_acronym": "NaCl", "conc_value": 1.37, "conc_unit": "M", "mw_da": 58.44},
            {"component_name": "KCl", "component_acronym": "KCl", "conc_value": 27.0, "conc_unit": "mM", "mw_da": 74.55},
            {"component_name": "Na2HPO4", "component_acronym": "Na2HPO4", "conc_value": 100.0, "conc_unit": "mM", "mw_da": 141.96},
            {"component_name": "KH2PO4", "component_acronym": "KH2PO4", "conc_value": 18.0, "conc_unit": "mM", "mw_da": 136.09},
        ),
        "notes": "Isotonic phosphate buffer; pH ~7.4 after 1X dilution.",
    },
    "10X TBS": {
        "name": "10X TBS",
        "acronym": "10X TBS",
        "alt_names": ("TBS 10X", "10X Tris-Buffered Saline"),
        "category": "buffer",
        "mw_da": None,
        "default_conc": 10.0,
        "default_unit": "X",
        "ph": 7.6,
        "solvent": "H2O",
        "storage_temp": "RT",
        "default_batch_volume_ml": 1000.0,
        "components": (
            {"component_name": "Tris", "component_acronym": "Tris", "conc_value": 200.0, "conc_unit": "mM", "mw_da": 121.14},
            {"component_name": "NaCl", "component_acronym": "NaCl", "conc_value": 1.5, "conc_unit": "M", "mw_da": 58.44},
        ),
        "notes": "Tris-buffered saline stock for Western blotting; add Tween-20 for TBST.",
    },
    "6X DNA Loading Dye": {
        "name": "6X DNA Loading Dye",
        "acronym": "6X Loading Dye",
        "alt_names": ("6X DNA Loading Buffer", "6X Gel Loading Dye"),
        "category": "loading_buffer",
        "mw_da": None,
        "default_conc": 6.0,
        "default_unit": "X",
        "ph": 8.0,
        "solvent": "H2O",
        "storage_temp": "4C",
        "default_batch_volume_ml": 50.0,
        "components": (
            {"component_name": "Glycerol", "component_acronym": "Glycerol", "conc_value": 30.0, "conc_unit": "% v/v", "mw_da": 92.09},
            {"component_name": "Bromophenol Blue", "component_acronym": "BPB", "conc_value": 0.25, "conc_unit": "% w/v", "mw_da": 669.96},
            {"component_name": "Xylene Cyanol FF", "component_acronym": "XCFF", "conc_value": 0.25, "conc_unit": "% w/v", "mw_da": 538.61},
            {"component_name": "EDTA", "component_acronym": "EDTA", "conc_value": 60.0, "conc_unit": "mM", "mw_da": 292.24},
        ),
        "notes": "Add 2.0 uL per 10 uL DNA sample (final 1X).",
    },
    "4X Laemmli SDS Loading Buffer": {
        "name": "4X Laemmli SDS Loading Buffer",
        "acronym": "4X Laemmli",
        "alt_names": ("4X SDS Sample Buffer", "4X Laemmli Buffer", "4X SDS Loading Dye"),
        "category": "loading_buffer",
        "mw_da": None,
        "default_conc": 4.0,
        "default_unit": "X",
        "ph": 6.8,
        "solvent": "H2O",
        "storage_temp": "-20C",
        "default_batch_volume_ml": 50.0,
        "components": (
            {"component_name": "Tris", "component_acronym": "Tris", "conc_value": 250.0, "conc_unit": "mM", "mw_da": 121.14},
            {"component_name": "SDS", "component_acronym": "SDS", "conc_value": 8.0, "conc_unit": "% w/v", "mw_da": 288.38},
            {"component_name": "Glycerol", "component_acronym": "Glycerol", "conc_value": 40.0, "conc_unit": "% v/v", "mw_da": 92.09},
            {"component_name": "Bromophenol Blue", "component_acronym": "BPB", "conc_value": 0.02, "conc_unit": "% w/v", "mw_da": 669.96},
            {"component_name": "DTT", "component_acronym": "DTT", "conc_value": 200.0, "conc_unit": "mM", "mw_da": 154.25},
        ),
        "notes": "Add 3.33 uL per 10 uL protein sample (or 1:3 v/v).",
    },
    "2X RNA Loading Dye": {
        "name": "2X RNA Loading Dye",
        "acronym": "2X RNA Dye",
        "alt_names": ("2X RNA Loading Buffer", "2X Formamide Loading Dye"),
        "category": "loading_buffer",
        "mw_da": None,
        "default_conc": 2.0,
        "default_unit": "X",
        "ph": None,
        "solvent": "Formamide",
        "storage_temp": "-20C",
        "default_batch_volume_ml": 50.0,
        "components": (
            {"component_name": "Formamide", "component_acronym": "Formamide", "conc_value": 95.0, "conc_unit": "% v/v", "mw_da": 45.04},
            {"component_name": "EDTA", "component_acronym": "EDTA", "conc_value": 18.0, "conc_unit": "mM", "mw_da": 292.24},
            {"component_name": "SDS", "component_acronym": "SDS", "conc_value": 0.025, "conc_unit": "% w/v", "mw_da": 288.38},
            {"component_name": "Bromophenol Blue", "component_acronym": "BPB", "conc_value": 0.025, "conc_unit": "% w/v", "mw_da": 669.96},
            {"component_name": "Xylene Cyanol FF", "component_acronym": "XCFF", "conc_value": 0.025, "conc_unit": "% w/v", "mw_da": 538.61},
        ),
        "notes": "Mix 1:1 (10 uL per 10 uL RNA sample) for denaturing urea-PAGE.",
    },
}


def get_effective_reagent_acronyms(txt_path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Return built-in reagent specs merged with any user-edited buffer_recipes.txt entries."""
    from .buffer_txt import load_buffer_overrides_from_txt

    merged: Dict[str, Dict[str, Any]] = dict(COMMON_REAGENT_ACRONYMS)
    txt_reagents, _ = load_buffer_overrides_from_txt(txt_path)
    for k, spec in txt_reagents.items():
        merged[k] = spec
    return merged


def _find_acronym_spec(name_or_alias: str) -> Optional[Dict[str, Any]]:
    """Match a token or prefixed shorthand (e.g. '10% APS', '0.5 M EDTA') against effective reagent specs."""
    q = _sanitize_nullable_text(name_or_alias)
    if not q:
        return None
    q_low = q.lower()
    catalog = get_effective_reagent_acronyms()

    # 1. Direct key, canonical name, acronym, or alt_name match
    for key, spec in catalog.items():
        if key.lower() == q_low:
            return spec
        if str(spec.get("name", "")).lower() == q_low:
            return spec
        if str(spec.get("acronym", "")).lower() == q_low:
            return spec
        for alt in spec.get("alt_names", ()):
            if str(alt).lower() == q_low:
                return spec

    # 2. Strip common leading concentration/pH prefixes (e.g. '10% APS', '0.5 M EDTA pH 8.0')
    stripped = re.sub(r"\bpH\s*[=:]?\s*\d+(?:\.\d+)?", "", q, flags=re.IGNORECASE).strip()
    stripped = re.sub(
        r"^\d+(?:\.\d+)?\s*(?:%?\s*(?:w/v|v/v|w/w)|%|X|x|mM|uM|µM|nM|pM|M|mg/mL|ug/uL|ng/uL|g/L|U/uL|Units)(?=\s|$)\s*",
        "",
        stripped,
        flags=re.IGNORECASE,
    ).strip()
    if stripped and stripped.lower() != q_low:
        return _find_acronym_spec(stripped)

    # 3. Token boundary match inside longer strings (longest key first so '10X TBE' beats 'TBE')
    for key in sorted(catalog.keys(), key=len, reverse=True):
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", q, flags=re.IGNORECASE):
            return catalog[key]
    return None


def _format_components_summary(components: Sequence["ReagentComponent"]) -> Optional[str]:
    if not components:
        return None
    parts: List[str] = []
    for comp in components:
        if comp.conc_value is not None and comp.conc_unit:
            val_txt = f"{comp.conc_value:g}"
            parts.append(f"{val_txt} {comp.conc_unit} {comp.component_name}")
        else:
            parts.append(comp.component_name)
    return " + ".join(parts) if parts else None


# ---------------------------------------------------------------------------
# Frozen Domain Dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReagentComponent:
    """Single chemical component inside a multi-component buffer or loading dye."""

    component_name: str
    component_acronym: Optional[str] = None
    conc_value: Optional[float] = None
    conc_unit: Optional[str] = None
    mw_da: Optional[float] = None
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        name = _sanitize_nullable_text(self.component_name)
        if not name:
            raise ValueError("component_name is required")
        object.__setattr__(self, "component_name", name)
        acro = _sanitize_nullable_text(self.component_acronym)
        mw = _safe_float(self.mw_da)
        spec = _find_acronym_spec(acro or name)
        if spec is not None:
            if not acro:
                acro = _sanitize_nullable_text(spec.get("acronym"))
            if mw is None:
                mw = _safe_float(spec.get("mw_da"))
        object.__setattr__(self, "component_acronym", acro)
        object.__setattr__(self, "conc_value", _safe_float(self.conc_value))
        object.__setattr__(self, "conc_unit", _sanitize_nullable_text(self.conc_unit))
        object.__setattr__(self, "mw_da", mw)
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "component_name": self.component_name,
            "component_acronym": self.component_acronym,
            "conc_value": self.conc_value,
            "conc_unit": self.conc_unit,
            "mw_da": self.mw_da,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class SequenceEntry:
    """Immutable biological sequence entry for the offline SQLite registry."""

    name: str
    alt_names: Tuple[str, ...] = ()
    biomolecule_type: str = "DNA"
    cycle_number: Optional[str] = None
    sequence: Optional[str] = None
    length_nt: Optional[int] = None
    mw_da: Optional[float] = None
    gc_percent: Optional[float] = None
    dot_bracket: Optional[str] = None
    secondary_struct: Optional[str] = None
    tertiary_struct: Optional[str] = None
    complexes: Optional[str] = None
    author_name: Optional[str] = None
    out_dir: Optional[str] = None
    is_commercial: bool = False
    vendor: Optional[str] = None
    reference_number: Optional[str] = None
    custom_fields: Tuple[Tuple[str, Any], ...] = ()
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        clean_name = _sanitize_nullable_text(self.name)
        if not clean_name:
            raise ValueError("SequenceEntry.name is required")
        object.__setattr__(self, "name", clean_name)
        object.__setattr__(self, "alt_names", parse_aliases(self.alt_names))
        btype = _sanitize_nullable_text(self.biomolecule_type) or "DNA"
        object.__setattr__(self, "biomolecule_type", btype)
        object.__setattr__(self, "cycle_number", _sanitize_nullable_text(self.cycle_number))

        raw_seq = _sanitize_nullable_text(self.sequence)
        cleaned_seq = clean_sequence(raw_seq) if raw_seq else None
        if cleaned_seq == "":
            cleaned_seq = None
        object.__setattr__(self, "sequence", cleaned_seq)

        length_nt = _safe_int(self.length_nt)
        mw_da = _safe_float(self.mw_da)
        gc_pct = _safe_float(self.gc_percent)

        if cleaned_seq:
            if length_nt is None:
                length_nt = len(cleaned_seq)
            if mw_da is None:
                bt_low = btype.lower()
                if "rna" in bt_low:
                    mw_da = calculate_rna_mw(cleaned_seq).average_mw
                elif "prot" in bt_low or "peptide" in bt_low or "aa" in bt_low:
                    mw_da = calculate_protein_mw(cleaned_seq).average_mw
                else:
                    is_ds = any(tok in bt_low for tok in ("plasmid", "dsdna", "vector", "pcr"))
                    mw_da = calculate_dna_mw(cleaned_seq, double_stranded=is_ds).average_mw
            if gc_pct is None and "prot" not in btype.lower():
                gc_pct = calculate_gc_content(cleaned_seq)

        object.__setattr__(self, "length_nt", length_nt)
        object.__setattr__(self, "mw_da", mw_da)
        object.__setattr__(self, "gc_percent", gc_pct)
        object.__setattr__(self, "dot_bracket", _sanitize_nullable_text(self.dot_bracket))
        object.__setattr__(self, "secondary_struct", _sanitize_nullable_text(self.secondary_struct))
        object.__setattr__(self, "tertiary_struct", _sanitize_nullable_text(self.tertiary_struct))
        object.__setattr__(self, "complexes", _sanitize_nullable_text(self.complexes))
        object.__setattr__(self, "author_name", _sanitize_nullable_text(self.author_name))
        object.__setattr__(self, "out_dir", _sanitize_nullable_text(self.out_dir))
        object.__setattr__(self, "is_commercial", bool(self.is_commercial))
        object.__setattr__(self, "vendor", _sanitize_nullable_text(self.vendor))
        object.__setattr__(self, "reference_number", _sanitize_nullable_text(self.reference_number))
        object.__setattr__(self, "custom_fields", _normalize_custom_fields(self.custom_fields))
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))


@dataclass(frozen=True)
class ProteinEntry:
    """Immutable protein/enzyme/antibody entry for the offline SQLite registry."""

    name: str
    alt_names: Tuple[str, ...] = ()
    protein_type: Optional[str] = None
    sequence: Optional[str] = None
    mw_kda: Optional[float] = None
    mw_da: Optional[float] = None
    default_conc_value: Optional[float] = None
    default_conc_unit: Optional[str] = None
    is_commercial: bool = False
    vendor: Optional[str] = None
    reference_number: Optional[str] = None
    lot_number: Optional[str] = None
    ph: Optional[float] = None
    ph_temp_c: Optional[float] = None
    buffer_composition: Optional[str] = None
    modifiers: Tuple[Tuple[str, Any], ...] = ()
    custom_fields: Tuple[Tuple[str, Any], ...] = ()
    storage_temp: Optional[str] = None
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        clean_name = _sanitize_nullable_text(self.name)
        if not clean_name:
            raise ValueError("ProteinEntry.name is required")
        object.__setattr__(self, "name", clean_name)
        object.__setattr__(self, "alt_names", parse_aliases(self.alt_names))
        object.__setattr__(self, "protein_type", _sanitize_nullable_text(self.protein_type))

        raw_seq = _sanitize_nullable_text(self.sequence)
        cleaned_seq = clean_sequence(raw_seq).replace("*", "") if raw_seq else None
        if cleaned_seq == "":
            cleaned_seq = None
        object.__setattr__(self, "sequence", cleaned_seq)

        mw_da = _safe_float(self.mw_da)
        mw_kda = _safe_float(self.mw_kda)
        if mw_da is None and mw_kda is not None:
            mw_da = round(mw_kda * 1000.0, 2)
        if mw_da is None and cleaned_seq:
            mw_da = calculate_protein_mw(cleaned_seq).average_mw
        if mw_kda is None and mw_da is not None:
            mw_kda = round(mw_da / 1000.0, 3)

        object.__setattr__(self, "mw_da", mw_da)
        object.__setattr__(self, "mw_kda", mw_kda)
        object.__setattr__(self, "default_conc_value", _safe_float(self.default_conc_value))
        object.__setattr__(self, "default_conc_unit", _sanitize_nullable_text(self.default_conc_unit))
        object.__setattr__(self, "is_commercial", bool(self.is_commercial))
        object.__setattr__(self, "vendor", _sanitize_nullable_text(self.vendor))
        object.__setattr__(self, "reference_number", _sanitize_nullable_text(self.reference_number))
        object.__setattr__(self, "lot_number", _sanitize_nullable_text(self.lot_number))
        object.__setattr__(self, "ph", _safe_float(self.ph))
        object.__setattr__(self, "ph_temp_c", _safe_float(self.ph_temp_c))
        object.__setattr__(self, "buffer_composition", _sanitize_nullable_text(self.buffer_composition))
        object.__setattr__(self, "modifiers", _normalize_custom_fields(self.modifiers))
        object.__setattr__(self, "custom_fields", _normalize_custom_fields(self.custom_fields))
        object.__setattr__(self, "storage_temp", _sanitize_nullable_text(self.storage_temp))
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))


@dataclass(frozen=True)
class LabResourceEntry:
    """Immutable general reagent, buffer, loading dye, or antibiotic entry."""

    name: str
    acronym: Optional[str] = None
    alt_names: Tuple[str, ...] = ()
    category: str = "reagent"
    concentration_value: Optional[float] = None
    concentration_unit: Optional[str] = None
    mw_da: Optional[float] = None
    ph: Optional[float] = None
    ph_temp_c: Optional[float] = None
    solvent: str = "H2O"
    default_batch_volume_ml: Optional[float] = None
    components: Tuple[ReagentComponent, ...] = ()
    composition_summary: Optional[str] = None
    modifiers: Tuple[Tuple[str, Any], ...] = ()
    custom_fields: Tuple[Tuple[str, Any], ...] = ()
    is_commercial: bool = False
    vendor: Optional[str] = None
    reference_number: Optional[str] = None
    lot_number: Optional[str] = None
    storage_temp: Optional[str] = None
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        clean_name = _sanitize_nullable_text(self.name)
        if not clean_name:
            raise ValueError("LabResourceEntry.name is required")
        object.__setattr__(self, "name", clean_name)
        object.__setattr__(self, "acronym", _sanitize_nullable_text(self.acronym))
        object.__setattr__(self, "alt_names", parse_aliases(self.alt_names))
        object.__setattr__(self, "category", _sanitize_nullable_text(self.category) or "reagent")
        object.__setattr__(self, "concentration_value", _safe_float(self.concentration_value))
        object.__setattr__(self, "concentration_unit", _sanitize_nullable_text(self.concentration_unit))
        object.__setattr__(self, "mw_da", _safe_float(self.mw_da))
        object.__setattr__(self, "ph", _safe_float(self.ph))
        object.__setattr__(self, "ph_temp_c", _safe_float(self.ph_temp_c))
        object.__setattr__(self, "solvent", _sanitize_nullable_text(self.solvent) or "H2O")
        object.__setattr__(self, "default_batch_volume_ml", _safe_float(self.default_batch_volume_ml))

        coerced_comps: List[ReagentComponent] = []
        for comp in self.components or ():
            if isinstance(comp, ReagentComponent):
                coerced_comps.append(comp)
            elif isinstance(comp, dict):
                coerced_comps.append(ReagentComponent(**comp))
        comp_tuple = tuple(coerced_comps)
        object.__setattr__(self, "components", comp_tuple)

        summary = _sanitize_nullable_text(self.composition_summary)
        if not summary and comp_tuple:
            summary = _format_components_summary(comp_tuple)
        object.__setattr__(self, "composition_summary", summary)
        object.__setattr__(self, "modifiers", _normalize_custom_fields(self.modifiers))
        object.__setattr__(self, "custom_fields", _normalize_custom_fields(self.custom_fields))
        object.__setattr__(self, "is_commercial", bool(self.is_commercial))
        object.__setattr__(self, "vendor", _sanitize_nullable_text(self.vendor))
        object.__setattr__(self, "reference_number", _sanitize_nullable_text(self.reference_number))
        object.__setattr__(self, "lot_number", _sanitize_nullable_text(self.lot_number))
        object.__setattr__(self, "storage_temp", _sanitize_nullable_text(self.storage_temp))
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))


# ---------------------------------------------------------------------------
# SQLite Schema Migration & Sanitization
# ---------------------------------------------------------------------------

def _ensure_columns(
    cur: sqlite3.Cursor,
    table_name: str,
    col_defs: Sequence[Tuple[str, str]],
) -> None:
    """Idempotently add missing columns to an existing SQLite table."""
    existing = {row[1] for row in cur.execute(f'PRAGMA table_info("{table_name}")').fetchall()}
    for col_name, col_type in col_defs:
        if col_name not in existing:
            cur.execute(f'ALTER TABLE "{table_name}" ADD COLUMN "{col_name}" {col_type}')


def _sanitize_none_literals(cur: sqlite3.Cursor, table_name: str) -> None:
    """Convert literal 'None' strings to SQL NULL across nullable text columns."""
    cols = cur.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    for _, col_name, col_type, notnull, _, pk in cols:
        if pk or notnull:
            continue
        if "TEXT" in (col_type or "").upper() or not col_type:
            cur.execute(
                f'UPDATE "{table_name}" SET "{col_name}" = NULL '
                f'WHERE "{col_name}" IN (\'None\', \'none\', \'NULL\', \'null\')'
            )


def ensure_database_schema(cur: sqlite3.Cursor) -> None:
    """Create or migrate all unified registry and legacy aptamer tables cleanly."""
    cur.execute("PRAGMA foreign_keys = ON;")

    # 1. Sequences table
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS sequences (
            name TEXT PRIMARY KEY,
            alt_name TEXT,
            alt_names_json TEXT,
            biomolecule_type TEXT DEFAULT 'DNA',
            cycle_number TEXT,
            sequence TEXT,
            length_nt INTEGER,
            mw_da REAL,
            gc_percent REAL,
            dot_bracket TEXT,
            secondary_struct TEXT,
            tertiary_struct TEXT,
            complexes TEXT,
            author_name TEXT,
            out_dir TEXT,
            is_commercial INTEGER DEFAULT 0,
            vendor TEXT,
            reference_number TEXT,
            custom_fields_json TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # 2. Proteins table
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS proteins (
            name TEXT PRIMARY KEY,
            alt_name TEXT,
            alt_names_json TEXT,
            protein_type TEXT,
            sequence TEXT,
            mw_kda REAL,
            mw_da REAL,
            default_conc_value REAL,
            default_conc_unit TEXT,
            is_commercial INTEGER DEFAULT 0,
            vendor TEXT,
            reference_number TEXT,
            lot_number TEXT,
            ph REAL,
            ph_temp_c REAL,
            buffer_composition TEXT,
            modifiers_json TEXT,
            custom_fields_json TEXT,
            storage_temp TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # 3. General lab resources / buffers / loading dyes
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS lab_resources (
            name TEXT PRIMARY KEY,
            acronym TEXT,
            alt_name TEXT,
            alt_names_json TEXT,
            category TEXT DEFAULT 'reagent',
            concentration_value REAL,
            concentration_unit TEXT,
            mw_da REAL,
            ph REAL,
            ph_temp_c REAL,
            solvent TEXT DEFAULT 'H2O',
            default_batch_volume_ml REAL,
            composition_summary TEXT,
            composition_json TEXT,
            modifiers_json TEXT,
            custom_fields_json TEXT,
            is_commercial INTEGER DEFAULT 0,
            vendor TEXT,
            reference_number TEXT,
            lot_number TEXT,
            storage_temp TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # 4. Normalized buffer / reagent composition ingredients
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS reagent_components (
            resource_name TEXT NOT NULL,
            component_name TEXT NOT NULL,
            component_acronym TEXT,
            conc_value REAL,
            conc_unit TEXT,
            mw_da REAL,
            notes TEXT,
            PRIMARY KEY (resource_name, component_name),
            FOREIGN KEY (resource_name) REFERENCES lab_resources(name) ON DELETE CASCADE
        );
        """
    )

    # 5. Legacy aptamer tables (verbatim schema compatibility)
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS aptamers (
            name TEXT PRIMARY KEY,
            alt_name TEXT,
            sequence TEXT,
            length_nt INTEGER,
            mw_da REAL,
            gc_percent REAL,
            dot_bracket TEXT,
            secondary_struct TEXT,
            tertiary_struct TEXT,
            complexes TEXT,
            author_name TEXT,
            out_dir TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            aptamer_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            path TEXT,
            metadata_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (aptamer_name) REFERENCES aptamers(name) ON DELETE CASCADE
        );
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS profile_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS pdb_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            aptamer_name TEXT NOT NULL,
            chain_id TEXT,
            residue_index INTEGER,
            contact_atom TEXT,
            distance_angstrom REAL,
            FOREIGN KEY (aptamer_name) REFERENCES aptamers(name) ON DELETE CASCADE
        );
        """
    )

    # 6. Lab Users / Owners / Alumni directory table
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS lab_users (
            user_id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            initials TEXT,
            email TEXT,
            role TEXT,
            default_communal INTEGER DEFAULT 0,
            has_left_lab INTEGER DEFAULT 0,
            left_lab_date TEXT,
            successor_user_id TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # Idempotent migrations for older DBs
    _ensure_columns(
        cur,
        "sequences",
        [
            ("alt_name", "TEXT"),
            ("alt_names_json", "TEXT"),
            ("biomolecule_type", "TEXT DEFAULT 'DNA'"),
            ("cycle_number", "TEXT"),
            ("custom_fields_json", "TEXT"),
            ("is_commercial", "INTEGER DEFAULT 0"),
            ("vendor", "TEXT"),
            ("reference_number", "TEXT"),
        ],
    )
    _ensure_columns(
        cur,
        "proteins",
        [
            ("alt_name", "TEXT"),
            ("alt_names_json", "TEXT"),
            ("custom_fields_json", "TEXT"),
            ("ph_temp_c", "REAL"),
            ("modifiers_json", "TEXT"),
        ],
    )
    _ensure_columns(
        cur,
        "lab_resources",
        [
            ("acronym", "TEXT"),
            ("alt_name", "TEXT"),
            ("alt_names_json", "TEXT"),
            ("default_batch_volume_ml", "REAL"),
            ("composition_summary", "TEXT"),
            ("composition_json", "TEXT"),
            ("modifiers_json", "TEXT"),
            ("custom_fields_json", "TEXT"),
        ],
    )

    _ensure_columns(
        cur,
        "lab_users",
        [
            ("initials", "TEXT"),
            ("email", "TEXT"),
            ("role", "TEXT"),
            ("default_communal", "INTEGER DEFAULT 0"),
            ("has_left_lab", "INTEGER DEFAULT 0"),
            ("left_lab_date", "TEXT"),
            ("successor_user_id", "TEXT"),
            ("notes", "TEXT"),
        ],
    )

    for tbl in ("sequences", "proteins", "lab_resources", "reagent_components", "aptamers", "lab_users"):
        _sanitize_none_literals(cur, tbl)

    # Deduplicate legacy assets on (aptamer_name, kind) keeping latest row id
    cur.execute(
        """
        DELETE FROM assets
        WHERE id NOT IN (
            SELECT MAX(id) FROM assets GROUP BY aptamer_name, kind
        );
        """
    )
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_assets_aptamer_kind ON assets(aptamer_name, kind);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_resources_acronym ON lab_resources(acronym);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_sequences_alt_name ON sequences(alt_name);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_proteins_alt_name ON proteins(alt_name);"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_lab_users_initials ON lab_users(initials);"
    )
    cur.execute(
        """
        CREATE VIEW IF NOT EXISTS v_users_directory AS
        SELECT
            u.user_id,
            u.full_name,
            u.initials,
            u.email,
            u.role,
            u.default_communal,
            u.has_left_lab,
            u.left_lab_date,
            u.successor_user_id,
            s.full_name AS successor_name,
            CASE
                WHEN u.has_left_lab = 1 AND u.left_lab_date IS NOT NULL AND u.left_lab_date != ''
                    THEN 'Alumni — Left ' || u.left_lab_date
                WHEN u.has_left_lab = 1 THEN 'Alumni'
                ELSE 'Active'
            END AS live_status,
            u.notes
        FROM lab_users u
        LEFT JOIN lab_users s ON u.successor_user_id = s.user_id;
        """
    )
    cur.execute(
        """
        CREATE VIEW IF NOT EXISTS v_catalog_unified AS
        SELECT
            'sequence' AS source_table,
            s.name AS name,
            NULL AS acronym,
            s.alt_names_json AS alt_names_json,
            s.biomolecule_type AS category,
            s.cycle_number AS cycle_number,
            s.sequence AS sequence,
            s.mw_da AS mw_da,
            NULL AS concentration_value,
            NULL AS concentration_unit,
            NULL AS ph,
            NULL AS composition_summary,
            s.reference_number AS reference_number,
            s.author_name AS owner_id,
            u.full_name AS owner_name,
            u.initials AS owner_initials,
            COALESCE(u.has_left_lab, 0) AS owner_has_left_lab,
            s.notes AS notes
        FROM sequences s
        LEFT JOIN lab_users u ON LOWER(s.author_name) IN (LOWER(u.user_id), LOWER(u.full_name), LOWER(u.initials))
        UNION ALL
        SELECT
            'protein' AS source_table,
            p.name AS name,
            NULL AS acronym,
            p.alt_names_json AS alt_names_json,
            COALESCE(p.protein_type, 'Protein') AS category,
            NULL AS cycle_number,
            p.sequence AS sequence,
            p.mw_da AS mw_da,
            p.default_conc_value AS concentration_value,
            p.default_conc_unit AS concentration_unit,
            p.ph AS ph,
            p.buffer_composition AS composition_summary,
            p.reference_number AS reference_number,
            NULL AS owner_id,
            NULL AS owner_name,
            NULL AS owner_initials,
            0 AS owner_has_left_lab,
            p.notes AS notes
        FROM proteins p
        UNION ALL
        SELECT
            'lab_resource' AS source_table,
            r.name AS name,
            r.acronym AS acronym,
            r.alt_names_json AS alt_names_json,
            r.category AS category,
            NULL AS cycle_number,
            NULL AS sequence,
            r.mw_da AS mw_da,
            r.concentration_value AS concentration_value,
            r.concentration_unit AS concentration_unit,
            r.ph AS ph,
            r.composition_summary AS composition_summary,
            r.reference_number AS reference_number,
            NULL AS owner_id,
            NULL AS owner_name,
            NULL AS owner_initials,
            0 AS owner_has_left_lab,
            r.notes AS notes
        FROM lab_resources r;
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_resources_alt_name ON lab_resources(alt_name);"
    )


# ---------------------------------------------------------------------------
# Offline SQLite Registry Manager
# ---------------------------------------------------------------------------

class LabResourceRegistry:
    """Offline SQLite manager for sequences, proteins, general reagents, and buffer recipes."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or get_default_registry_db_path()
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000;")
        use_wal = os.environ.get("BIOLABCALC_SQLITE_WAL", "").strip().lower() in ("1", "true", "yes")
        conn.execute(f"PRAGMA journal_mode = {'WAL' if use_wal else 'DELETE'};")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        conn = self._connect()
        try:
            cur = conn.cursor()
            row = cur.execute("PRAGMA user_version").fetchone()
            schema_ver = int(row[0]) if row else 0
            if schema_ver < 2:
                ensure_database_schema(cur)
                cur.execute("PRAGMA user_version = 2;")
                conn.commit()
        finally:
            conn.close()

    def upsert_sequence(self, entry: SequenceEntry) -> SequenceEntry:
        alt_primary = entry.alt_names[0] if entry.alt_names else None
        alt_json = json.dumps(list(entry.alt_names)) if entry.alt_names else None
        custom_dict = _custom_fields_to_dict(entry.custom_fields)
        custom_json = json.dumps(custom_dict) if custom_dict else None

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO sequences (
                    name, alt_name, alt_names_json, biomolecule_type, cycle_number,
                    sequence, length_nt, mw_da, gc_percent, dot_bracket,
                    secondary_struct, tertiary_struct, complexes, author_name, out_dir,
                    is_commercial, vendor, reference_number, custom_fields_json, notes,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(name) DO UPDATE SET
                    alt_name = excluded.alt_name,
                    alt_names_json = excluded.alt_names_json,
                    biomolecule_type = excluded.biomolecule_type,
                    cycle_number = excluded.cycle_number,
                    sequence = excluded.sequence,
                    length_nt = excluded.length_nt,
                    mw_da = excluded.mw_da,
                    gc_percent = excluded.gc_percent,
                    dot_bracket = excluded.dot_bracket,
                    secondary_struct = excluded.secondary_struct,
                    tertiary_struct = excluded.tertiary_struct,
                    complexes = excluded.complexes,
                    author_name = excluded.author_name,
                    out_dir = excluded.out_dir,
                    is_commercial = excluded.is_commercial,
                    vendor = excluded.vendor,
                    reference_number = excluded.reference_number,
                    custom_fields_json = excluded.custom_fields_json,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    entry.name,
                    alt_primary,
                    alt_json,
                    entry.biomolecule_type,
                    entry.cycle_number,
                    entry.sequence,
                    entry.length_nt,
                    entry.mw_da,
                    entry.gc_percent,
                    entry.dot_bracket,
                    entry.secondary_struct,
                    entry.tertiary_struct,
                    entry.complexes,
                    entry.author_name,
                    entry.out_dir,
                    1 if entry.is_commercial else 0,
                    entry.vendor,
                    entry.reference_number,
                    custom_json,
                    entry.notes,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return entry

    def upsert_protein(self, entry: ProteinEntry) -> ProteinEntry:
        alt_primary = entry.alt_names[0] if entry.alt_names else None
        alt_json = json.dumps(list(entry.alt_names)) if entry.alt_names else None
        mod_dict = _custom_fields_to_dict(entry.modifiers)
        mod_json = json.dumps(mod_dict) if mod_dict else None
        custom_dict = _custom_fields_to_dict(entry.custom_fields)
        custom_json = json.dumps(custom_dict) if custom_dict else None

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO proteins (
                    name, alt_name, alt_names_json, protein_type, sequence,
                    mw_kda, mw_da, default_conc_value, default_conc_unit,
                    is_commercial, vendor, reference_number, lot_number,
                    ph, ph_temp_c, buffer_composition, modifiers_json,
                    custom_fields_json, storage_temp, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(name) DO UPDATE SET
                    alt_name = excluded.alt_name,
                    alt_names_json = excluded.alt_names_json,
                    protein_type = excluded.protein_type,
                    sequence = excluded.sequence,
                    mw_kda = excluded.mw_kda,
                    mw_da = excluded.mw_da,
                    default_conc_value = excluded.default_conc_value,
                    default_conc_unit = excluded.default_conc_unit,
                    is_commercial = excluded.is_commercial,
                    vendor = excluded.vendor,
                    reference_number = excluded.reference_number,
                    lot_number = excluded.lot_number,
                    ph = excluded.ph,
                    ph_temp_c = excluded.ph_temp_c,
                    buffer_composition = excluded.buffer_composition,
                    modifiers_json = excluded.modifiers_json,
                    custom_fields_json = excluded.custom_fields_json,
                    storage_temp = excluded.storage_temp,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    entry.name,
                    alt_primary,
                    alt_json,
                    entry.protein_type,
                    entry.sequence,
                    entry.mw_kda,
                    entry.mw_da,
                    entry.default_conc_value,
                    entry.default_conc_unit,
                    1 if entry.is_commercial else 0,
                    entry.vendor,
                    entry.reference_number,
                    entry.lot_number,
                    entry.ph,
                    entry.ph_temp_c,
                    entry.buffer_composition,
                    mod_json,
                    custom_json,
                    entry.storage_temp,
                    entry.notes,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return entry

    def upsert_resource(self, entry: LabResourceEntry) -> LabResourceEntry:
        alt_primary = entry.alt_names[0] if entry.alt_names else None
        alt_json = json.dumps(list(entry.alt_names)) if entry.alt_names else None
        comp_list = [c.to_dict() for c in entry.components]
        comp_json = json.dumps(comp_list) if comp_list else None
        mod_dict = _custom_fields_to_dict(entry.modifiers)
        mod_json = json.dumps(mod_dict) if mod_dict else None
        custom_dict = _custom_fields_to_dict(entry.custom_fields)
        custom_json = json.dumps(custom_dict) if custom_dict else None

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO lab_resources (
                    name, acronym, alt_name, alt_names_json, category,
                    concentration_value, concentration_unit, mw_da, ph, ph_temp_c,
                    solvent, default_batch_volume_ml, composition_summary, composition_json,
                    modifiers_json, custom_fields_json, is_commercial, vendor,
                    reference_number, lot_number, storage_temp, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(name) DO UPDATE SET
                    acronym = excluded.acronym,
                    alt_name = excluded.alt_name,
                    alt_names_json = excluded.alt_names_json,
                    category = excluded.category,
                    concentration_value = excluded.concentration_value,
                    concentration_unit = excluded.concentration_unit,
                    mw_da = excluded.mw_da,
                    ph = excluded.ph,
                    ph_temp_c = excluded.ph_temp_c,
                    solvent = excluded.solvent,
                    default_batch_volume_ml = excluded.default_batch_volume_ml,
                    composition_summary = excluded.composition_summary,
                    composition_json = excluded.composition_json,
                    modifiers_json = excluded.modifiers_json,
                    custom_fields_json = excluded.custom_fields_json,
                    is_commercial = excluded.is_commercial,
                    vendor = excluded.vendor,
                    reference_number = excluded.reference_number,
                    lot_number = excluded.lot_number,
                    storage_temp = excluded.storage_temp,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    entry.name,
                    entry.acronym,
                    alt_primary,
                    alt_json,
                    entry.category,
                    entry.concentration_value,
                    entry.concentration_unit,
                    entry.mw_da,
                    entry.ph,
                    entry.ph_temp_c,
                    entry.solvent,
                    entry.default_batch_volume_ml,
                    entry.composition_summary,
                    comp_json,
                    mod_json,
                    custom_json,
                    1 if entry.is_commercial else 0,
                    entry.vendor,
                    entry.reference_number,
                    entry.lot_number,
                    entry.storage_temp,
                    entry.notes,
                ),
            )
            conn.execute("DELETE FROM reagent_components WHERE resource_name = ?", (entry.name,))
            for comp in entry.components:
                conn.execute(
                    """
                    INSERT INTO reagent_components (
                        resource_name, component_name, component_acronym,
                        conc_value, conc_unit, mw_da, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.name,
                        comp.component_name,
                        comp.component_acronym,
                        comp.conc_value,
                        comp.conc_unit,
                        comp.mw_da,
                        comp.notes,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
        return entry

    def seed_common_reagents(self, overwrite: bool = False) -> int:
        """Populate COMMON_REAGENT_ACRONYMS (including multi-component buffers) into SQLite."""
        conn = self._connect()
        try:
            existing_names = {
                row[0] for row in conn.execute("SELECT name FROM lab_resources").fetchall()
            }
        finally:
            conn.close()

        count = 0
        for key, spec in get_effective_reagent_acronyms().items():
            canonical_name = str(spec.get("name") or key)
            if not overwrite and canonical_name in existing_names:
                continue
            comps = tuple(
                ReagentComponent(
                    component_name=c["component_name"],
                    component_acronym=c.get("component_acronym"),
                    conc_value=c.get("conc_value"),
                    conc_unit=c.get("conc_unit"),
                    mw_da=c.get("mw_da"),
                    notes=c.get("notes"),
                )
                for c in spec.get("components", ())
            )
            entry = LabResourceEntry(
                name=canonical_name,
                acronym=spec.get("acronym") or key,
                alt_names=tuple(spec.get("alt_names", ())),
                category=spec.get("category") or "reagent",
                concentration_value=spec.get("default_conc"),
                concentration_unit=spec.get("default_unit"),
                mw_da=spec.get("mw_da"),
                ph=spec.get("ph"),
                solvent=spec.get("solvent") or "H2O",
                default_batch_volume_ml=spec.get("default_batch_volume_ml"),
                components=comps,
                storage_temp=spec.get("storage_temp"),
                notes=spec.get("notes"),
            )
            self.upsert_resource(entry)
            count += 1
        return count

    def get_resource_components(self, resource_name: str) -> List[ReagentComponent]:
        """Return structured ReagentComponent rows from SQLite or COMMON_REAGENT_ACRONYMS."""
        q = _sanitize_nullable_text(resource_name)
        if not q:
            return []
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT name FROM lab_resources
                WHERE LOWER(name) = LOWER(?) OR LOWER(COALESCE(acronym, '')) = LOWER(?)
                   OR LOWER(COALESCE(alt_name, '')) = LOWER(?)
                LIMIT 1
                """,
                (q, q, q),
            ).fetchone()
            if row is not None:
                comp_rows = conn.execute(
                    """
                    SELECT component_name, component_acronym, conc_value, conc_unit, mw_da, notes
                    FROM reagent_components
                    WHERE resource_name = ?
                    ORDER BY rowid ASC
                    """,
                    (row["name"],),
                ).fetchall()
                if comp_rows:
                    return [
                        ReagentComponent(
                            component_name=r["component_name"],
                            component_acronym=r["component_acronym"],
                            conc_value=r["conc_value"],
                            conc_unit=r["conc_unit"],
                            mw_da=r["mw_da"],
                            notes=r["notes"],
                        )
                        for r in comp_rows
                    ]
        finally:
            conn.close()

        spec = _find_acronym_spec(q)
        if spec and spec.get("components"):
            return [
                ReagentComponent(
                    component_name=c["component_name"],
                    component_acronym=c.get("component_acronym"),
                    conc_value=c.get("conc_value"),
                    conc_unit=c.get("conc_unit"),
                    mw_da=c.get("mw_da"),
                    notes=c.get("notes"),
                )
                for c in spec["components"]
            ]
        return []

    def scale_buffer_recipe(
        self,
        resource_name: str,
        target_volume_ml: float,
    ) -> Dict[str, Any]:
        """Compute exact reagent masses (g) and liquid volumes (mL) for scaling a buffer."""
        vol_ml = _safe_float(target_volume_ml)
        if vol_ml is None or vol_ml <= 0:
            raise ValueError("target_volume_ml must be positive")
        vol_l = vol_ml / 1000.0

        rec = self.lookup_by_name(resource_name, fallback_acronyms=True)
        canonical = rec["name"] if rec else resource_name
        components = self.get_resource_components(canonical)
        if not components and canonical != resource_name:
            components = self.get_resource_components(resource_name)
        if not components:
            raise ValueError(f"No structured buffer components found for '{resource_name}'")

        scaled_rows: List[Dict[str, Any]] = []
        for comp in components:
            val = comp.conc_value
            unit = (comp.conc_unit or "").strip()
            mw = comp.mw_da
            mass_g: Optional[float] = None
            volume_add_ml: Optional[float] = None

            if val is not None:
                u_low = unit.lower()
                if u_low == "m" and mw is not None:
                    mass_g = round(val * vol_l * mw, 4)
                elif u_low == "mm" and mw is not None:
                    mass_g = round((val / 1000.0) * vol_l * mw, 4)
                elif u_low in ("um", "µm") and mw is not None:
                    mass_g = round((val / 1e6) * vol_l * mw, 6)
                elif u_low in ("% w/v", "%"):
                    mass_g = round((val / 100.0) * vol_ml, 4)
                elif u_low == "% v/v":
                    volume_add_ml = round((val / 100.0) * vol_ml, 4)
                elif u_low in ("mg/ml", "g/l"):
                    mass_g = round((val * vol_ml) / 1000.0, 4)
                elif u_low in ("ug/ml", "µg/ml", "mg/l"):
                    mass_g = round((val * vol_ml) / 1e6, 6)

            scaled_rows.append(
                {
                    "component_name": comp.component_name,
                    "component_acronym": comp.component_acronym,
                    "target_conc_value": val,
                    "target_conc_unit": unit or None,
                    "mw_da": mw,
                    "mass_g": mass_g,
                    "volume_ml": volume_add_ml,
                    "notes": comp.notes,
                }
            )

        return {
            "resource_name": canonical,
            "target_volume_ml": vol_ml,
            "target_volume_l": round(vol_l, 4),
            "ph": rec.get("ph") if rec else None,
            "solvent": (rec.get("solvent") if rec else None) or "H2O",
            "components": scaled_rows,
            "summary": _format_components_summary(components),
        }

    def import_from_legacy_db(self, external_db_path: str) -> int:
        """Read-only import of sequences from a legacy aptamers SQLite database."""
        if not external_db_path or "\n" in external_db_path or len(external_db_path) >= 255:
            raise ValueError("Invalid external_db_path")
        p = Path(external_db_path)
        if not p.is_file():
            raise FileNotFoundError(f"Legacy database not found: {external_db_path}")

        uri = f"file:{p.resolve().as_posix()}?mode=ro"
        src_conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        src_conn.row_factory = sqlite3.Row
        imported = 0
        try:
            tables = {
                r[0]
                for r in src_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "aptamers" not in tables:
                return 0
            cols = {
                r[1] for r in src_conn.execute('PRAGMA table_info("aptamers")').fetchall()
            }
            rows = src_conn.execute("SELECT * FROM aptamers").fetchall()
            for r in rows:
                r_dict = {k: r[k] for k in cols}
                seq_txt = _sanitize_nullable_text(r_dict.get("sequence"))
                btype = "Aptamer (RNA)" if (seq_txt and "U" in seq_txt.upper()) else "Aptamer (DNA)"
                entry = SequenceEntry(
                    name=str(r_dict["name"]),
                    alt_names=parse_aliases(r_dict.get("alt_name")),
                    biomolecule_type=btype,
                    sequence=seq_txt,
                    length_nt=_safe_int(r_dict.get("length_nt")),
                    mw_da=_safe_float(r_dict.get("mw_da")),
                    gc_percent=_safe_float(r_dict.get("gc_percent")),
                    dot_bracket=_sanitize_nullable_text(r_dict.get("dot_bracket")),
                    secondary_struct=_sanitize_nullable_text(r_dict.get("secondary_struct")),
                    tertiary_struct=_sanitize_nullable_text(r_dict.get("tertiary_struct")),
                    complexes=_sanitize_nullable_text(r_dict.get("complexes")),
                    author_name=_sanitize_nullable_text(r_dict.get("author_name")),
                    out_dir=_sanitize_nullable_text(r_dict.get("out_dir")),
                    notes=_sanitize_nullable_text(r_dict.get("notes")),
                )
                self.upsert_sequence(entry)
                imported += 1
        finally:
            src_conn.close()
        return imported

    def _row_to_catalog_dict(self, table: str, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        aliases = parse_aliases(
            list(json.loads(d["alt_names_json"])) if d.get("alt_names_json") else d.get("alt_name")
        )
        custom_fields = _custom_fields_to_dict(d.get("custom_fields_json"))
        modifiers = _custom_fields_to_dict(d.get("modifiers_json"))
        if table == "sequences":
            return {
                "table": "sequences",
                "name": d["name"],
                "acronym": None,
                "alt_name": aliases[0] if aliases else None,
                "alt_names": list(aliases),
                "category": d.get("biomolecule_type") or "DNA",
                "cycle_number": d.get("cycle_number"),
                "sequence": d.get("sequence"),
                "length": d.get("length_nt"),
                "mw_da": d.get("mw_da"),
                "mw_kda": round(d["mw_da"] / 1000.0, 3) if d.get("mw_da") is not None else None,
                "gc_percent": d.get("gc_percent"),
                "default_conc": None,
                "default_unit": None,
                "ph": None,
                "ph_temp_c": None,
                "composition_summary": None,
                "is_commercial": bool(d.get("is_commercial")),
                "vendor": d.get("vendor"),
                "reference_number": d.get("reference_number"),
                "modifiers": {},
                "custom_fields": custom_fields,
                "notes": d.get("notes"),
            }
        if table == "proteins":
            return {
                "table": "proteins",
                "name": d["name"],
                "acronym": None,
                "alt_name": aliases[0] if aliases else None,
                "alt_names": list(aliases),
                "category": d.get("protein_type") or "Protein",
                "protein_type": d.get("protein_type"),
                "cycle_number": None,
                "sequence": d.get("sequence"),
                "length": len(d["sequence"]) if d.get("sequence") else None,
                "mw_da": d.get("mw_da"),
                "mw_kda": d.get("mw_kda"),
                "gc_percent": None,
                "default_conc": d.get("default_conc_value"),
                "default_unit": d.get("default_conc_unit"),
                "ph": d.get("ph"),
                "ph_temp_c": d.get("ph_temp_c"),
                "composition_summary": d.get("buffer_composition"),
                "is_commercial": bool(d.get("is_commercial")),
                "vendor": d.get("vendor"),
                "reference_number": d.get("reference_number"),
                "modifiers": modifiers,
                "custom_fields": custom_fields,
                "notes": d.get("notes"),
            }
        return {
            "table": "lab_resources",
            "name": d["name"],
            "acronym": d.get("acronym"),
            "alt_name": aliases[0] if aliases else None,
            "alt_names": list(aliases),
            "category": d.get("category") or "reagent",
            "cycle_number": None,
            "sequence": None,
            "length": None,
            "mw_da": d.get("mw_da"),
            "mw_kda": round(d["mw_da"] / 1000.0, 3) if d.get("mw_da") is not None else None,
            "gc_percent": None,
            "default_conc": d.get("concentration_value"),
            "default_unit": d.get("concentration_unit"),
            "ph": d.get("ph"),
            "ph_temp_c": d.get("ph_temp_c"),
            "solvent": d.get("solvent") or "H2O",
            "composition_summary": d.get("composition_summary"),
            "is_commercial": bool(d.get("is_commercial")),
            "vendor": d.get("vendor"),
            "reference_number": d.get("reference_number"),
            "modifiers": modifiers,
            "custom_fields": custom_fields,
            "notes": d.get("notes"),
        }

    def _acronym_spec_to_catalog_dict(self, key: str, spec: Dict[str, Any]) -> Dict[str, Any]:
        comps = [
            ReagentComponent(
                component_name=c["component_name"],
                component_acronym=c.get("component_acronym"),
                conc_value=c.get("conc_value"),
                conc_unit=c.get("conc_unit"),
                mw_da=c.get("mw_da"),
            )
            for c in spec.get("components", ())
        ]
        aliases = tuple(spec.get("alt_names", ()))
        mw_da = _safe_float(spec.get("mw_da"))
        return {
            "table": "builtin_acronyms",
            "name": spec.get("name") or key,
            "acronym": spec.get("acronym") or key,
            "alt_name": aliases[0] if aliases else None,
            "alt_names": list(aliases),
            "category": spec.get("category") or "reagent",
            "cycle_number": None,
            "sequence": None,
            "length": None,
            "mw_da": mw_da,
            "mw_kda": round(mw_da / 1000.0, 3) if mw_da is not None else None,
            "gc_percent": None,
            "default_conc": spec.get("default_conc"),
            "default_unit": spec.get("default_unit"),
            "ph": spec.get("ph"),
            "ph_temp_c": None,
            "solvent": spec.get("solvent") or "H2O",
            "composition_summary": _format_components_summary(comps),
            "is_commercial": False,
            "vendor": None,
            "reference_number": None,
            "modifiers": {},
            "custom_fields": {},
            "notes": spec.get("notes"),
        }

    def lookup_by_name(
        self,
        name_or_alias: str,
        fallback_acronyms: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Case-insensitive lookup across SQLite tables (name, acronym, alt_names) + acronyms."""
        q = _sanitize_nullable_text(name_or_alias)
        if not q:
            return None
        q_low = q.lower()

        conn = self._connect()
        try:
            for tbl in ("sequences", "proteins", "lab_resources"):
                rows = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
                for r in rows:
                    item = self._row_to_catalog_dict(tbl, r)
                    candidates = [item["name"], item.get("acronym"), item.get("alt_name")] + list(
                        item.get("alt_names") or []
                    )
                    if any(c and str(c).strip().lower() == q_low for c in candidates):
                        return item
        finally:
            conn.close()

        if fallback_acronyms:
            spec = _find_acronym_spec(q)
            if spec is not None:
                return self._acronym_spec_to_catalog_dict(str(spec.get("acronym") or q), spec)
        return None

    def search_catalog(
        self,
        query: str = "",
        category: Optional[str] = None,
        include_sequence_match: bool = True,
    ) -> List[Dict[str, Any]]:
        """Search registry across name, acronym, aliases, composition, cycle, custom fields, and sequence."""
        q = (query or "").strip().lower()
        cat_filter = _sanitize_nullable_text(category)
        cat_low = cat_filter.lower() if cat_filter else None

        all_items: List[Dict[str, Any]] = []
        seen_names: set = set()

        conn = self._connect()
        try:
            for tbl in ("sequences", "proteins", "lab_resources"):
                for r in conn.execute(f'SELECT * FROM "{tbl}" ORDER BY name ASC').fetchall():
                    item = self._row_to_catalog_dict(tbl, r)
                    seen_names.add(item["name"].lower())
                    all_items.append(item)
        finally:
            conn.close()

        for key, spec in get_effective_reagent_acronyms().items():
            cname = str(spec.get("name") or key)
            if cname.lower() not in seen_names:
                all_items.append(self._acronym_spec_to_catalog_dict(key, spec))

        results: List[Dict[str, Any]] = []
        for item in all_items:
            if cat_low and cat_low not in str(item.get("category") or "").lower():
                continue
            if not q:
                results.append(item)
                continue
            haystack_parts = [
                item.get("name"),
                item.get("acronym"),
                item.get("alt_name"),
                " ".join(item.get("alt_names") or []),
                item.get("category"),
                item.get("cycle_number"),
                item.get("composition_summary"),
                item.get("vendor"),
                item.get("reference_number"),
                item.get("notes"),
                json.dumps(item.get("custom_fields") or {}),
            ]
            if include_sequence_match and item.get("sequence"):
                haystack_parts.append(item["sequence"])
            haystack = " ".join(str(p) for p in haystack_parts if p).lower()
            if q in haystack:
                results.append(item)
        return results

    def export_unified_catalog_rows(
        self,
        include_sequences: bool = True,
        include_builtin_acronyms: bool = True,
    ) -> List[Dict[str, Any]]:
        """Export unified catalog rows formatted for Excel Sequence_Resource_Catalog."""
        items: List[Dict[str, Any]] = []
        seen_names: set = set()

        conn = self._connect()
        try:
            for tbl in ("sequences", "proteins", "lab_resources"):
                for r in conn.execute(f'SELECT * FROM "{tbl}" ORDER BY name ASC').fetchall():
                    item = self._row_to_catalog_dict(tbl, r)
                    seen_names.add(item["name"].lower())
                    items.append(item)
        finally:
            conn.close()

        if include_builtin_acronyms:
            for key, spec in get_effective_reagent_acronyms().items():
                cname = str(spec.get("name") or key)
                if cname.lower() not in seen_names:
                    items.append(self._acronym_spec_to_catalog_dict(key, spec))

        rows: List[Dict[str, Any]] = []
        for item in items:
            aliases = item.get("alt_names") or []
            rows.append(
                {
                    "Name": item["name"],
                    "Acronym": item.get("acronym") or "",
                    "Primary Alt Name": item.get("alt_name") or "",
                    "All Aliases": " | ".join(aliases),
                    "Category/Type": item.get("category") or "",
                    "Composition": item.get("composition_summary") or "",
                    "Optional Sequence": (item.get("sequence") or "") if include_sequences else "",
                    "Length": item.get("length"),
                    "MW (Da)": item.get("mw_da"),
                    "MW (kDa)": item.get("mw_kda"),
                    "Default Conc": item.get("default_conc"),
                    "Default Unit": item.get("default_unit") or "",
                    "Commercial?": "Yes" if item.get("is_commercial") else "No",
                    "Vendor": item.get("vendor") or "",
                    "Default pH": item.get("ph"),
                    "Ref / Cat #": item.get("reference_number") or "",
                    "Modifiers": json.dumps(item.get("modifiers") or {}) if item.get("modifiers") else "",
                    "Author / Notes": item.get("notes") or "",
                }
            )
        return rows
