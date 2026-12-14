"""Multi-discipline lab profile presets, polymorphic quantity modes, and geometry rules."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

VALID_QUANTITY_MODES: Tuple[str, ...] = (
    "volume_ul",
    "mass_mg",
    "activity_units",
    "cell_count",
    "aliquot_count",
    "qualitative_only",
)

VALID_QUANTITY_PRECISIONS: Tuple[str, ...] = ("exact", "estimated")

VALID_LAYOUT_GEOMETRIES: Tuple[str, ...] = (
    "9x9",
    "10x10",
    "5x9",
    "8x12",
    "16x24",
    "cryo_puck_16",
    "ln2_cane",
    "general_reagents",
    "freeform_shelf",
)


@dataclass(frozen=True)
class LabDisciplineProfile:
    """Immutable configuration profile tailoring fields, units, and categories per lab discipline."""

    profile_id: str
    display_name: str
    discipline: str
    default_quantity_mode: str = "volume_ul"
    default_precision: str = "exact"
    supported_geometries: Tuple[str, ...] = ("9x9", "10x10", "5x9", "8x12", "freeform_shelf")
    sample_categories: Tuple[str, ...] = ()
    custom_field_keys: Tuple[str, ...] = ()
    concentration_units: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.default_quantity_mode not in VALID_QUANTITY_MODES:
            raise ValueError(f"Unsupported quantity_mode: {self.default_quantity_mode!r}")
        if self.default_precision not in VALID_QUANTITY_PRECISIONS:
            raise ValueError(f"Unsupported quantity_precision: {self.default_precision!r}")
        object.__setattr__(self, "supported_geometries", tuple(self.supported_geometries or ()))
        object.__setattr__(self, "sample_categories", tuple(self.sample_categories or ()))
        object.__setattr__(self, "custom_field_keys", tuple(self.custom_field_keys or ()))
        object.__setattr__(self, "concentration_units", tuple(self.concentration_units or ()))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "discipline": self.discipline,
            "default_quantity_mode": self.default_quantity_mode,
            "default_precision": self.default_precision,
            "supported_geometries": list(self.supported_geometries),
            "sample_categories": list(self.sample_categories),
            "custom_field_keys": list(self.custom_field_keys),
            "concentration_units": list(self.concentration_units),
        }


BUILTIN_LAB_PROFILES: Dict[str, LabDisciplineProfile] = {
    "molecular_biology": LabDisciplineProfile(
        profile_id="molecular_biology",
        display_name="Molecular Biology & Cloning",
        discipline="Molecular Biology",
        default_quantity_mode="volume_ul",
        default_precision="exact",
        supported_geometries=("9x9", "10x10", "5x9", "8x12", "16x24", "freeform_shelf"),
        sample_categories=("Plasmid", "Primer / Oligo", "Aptamer (RNA)", "Aptamer (DNA)", "Enzyme", "Buffer"),
        custom_field_keys=("resistance_marker", "tm_c", "sequence_format"),
        concentration_units=("ng/uL", "uM", "nM", "U/uL", "X"),
    ),
    "enzymology": LabDisciplineProfile(
        profile_id="enzymology",
        display_name="Enzymology & Biochemistry",
        discipline="Enzymology",
        default_quantity_mode="activity_units",
        default_precision="exact",
        supported_geometries=("9x9", "10x10", "8x12", "freeform_shelf"),
        sample_categories=("Enzyme", "Protein", "Buffer", "NTP / dNTP", "Small Molecule"),
        custom_field_keys=("specific_activity_u_mg", "lot_number", "glycerol_pct"),
        concentration_units=("U/uL", "U/mL", "Units", "mg/mL", "uM"),
    ),
    "structural_cryoem": LabDisciplineProfile(
        profile_id="structural_cryoem",
        display_name="Structural Biology & Cryo-EM",
        discipline="Structural Biology",
        default_quantity_mode="aliquot_count",
        default_precision="estimated",
        supported_geometries=("cryo_puck_16", "ln2_cane", "9x9", "10x10", "freeform_shelf"),
        sample_categories=("Protein", "RNA", "Cryo Grid", "Buffer"),
        custom_field_keys=("extinction_coeff", "mw_kda", "grid_mesh"),
        concentration_units=("mg/mL", "uM", "mM"),
    ),
    "cell_immunology": LabDisciplineProfile(
        profile_id="cell_immunology",
        display_name="Cell Culture & Immunology",
        discipline="Immunology",
        default_quantity_mode="cell_count",
        default_precision="exact",
        supported_geometries=("ln2_cane", "9x9", "10x10", "8x12", "freeform_shelf"),
        sample_categories=("Cell Culture", "Antibody", "Dye / Fluorophore", "Media"),
        custom_field_keys=("passage_number", "viability_pct", "mycoplasma_date", "ex_em_nm"),
        concentration_units=("cells/mL", "mg/mL", "ug/mL", "X"),
    ),
    "electrophysiology": LabDisciplineProfile(
        profile_id="electrophysiology",
        display_name="Electrophysiology & Neuroscience",
        discipline="Neuroscience",
        default_quantity_mode="volume_ul",
        default_precision="exact",
        supported_geometries=("9x9", "5x9", "8x12", "freeform_shelf"),
        sample_categories=("Small Molecule", "Buffer", "Protein", "Aptamer (RNA)"),
        custom_field_keys=("vehicle_solvent", "light_sensitive", "internal_external_solution"),
        concentration_units=("mM", "uM", "nM", "mg/mL"),
    ),
    "analytical_chemistry": LabDisciplineProfile(
        profile_id="analytical_chemistry",
        display_name="Analytical Chemistry & General",
        discipline="Analytical Chemistry",
        default_quantity_mode="mass_mg",
        default_precision="exact",
        supported_geometries=("freeform_shelf", "9x9", "8x12", "16x24"),
        sample_categories=("Small Molecule", "Reagent", "Buffer", "Dye / Fluorophore"),
        custom_field_keys=("cas_number", "ghs_hazard", "desiccator_location"),
        concentration_units=("mg", "g", "mg/mL", "M", "% w/v"),
    ),
}


def get_builtin_lab_profile(profile_id: str) -> LabDisciplineProfile:
    """Return one of the 6 built-in discipline profiles or raise KeyError."""
    key = (profile_id or "").strip().lower()
    if key not in BUILTIN_LAB_PROFILES:
        raise KeyError(f"Unknown lab discipline profile: {profile_id!r}")
    return BUILTIN_LAB_PROFILES[key]


def list_builtin_lab_profiles() -> List[Dict[str, Any]]:
    return [p.to_dict() for p in BUILTIN_LAB_PROFILES.values()]


def validate_geometry_spec(geometry: str) -> Tuple[str, int, int]:
    """Resolve standard, SBS microplate, cryo-puck, LN2 cane, arbitrary MxN, or freeform shelf."""
    g = (geometry or "").strip().lower()
    if g == "freeform_shelf":
        return "freeform_shelf", 4, 4
    if g == "general_reagents":
        return "general_reagents", 4, 4
    if g == "cryo_puck_16":
        return "cryo_puck_16", 4, 4
    if g == "ln2_cane":
        return "ln2_cane", 6, 1
    if g in ("8x12", "96-well"):
        return "8x12", 8, 12
    if g in ("16x24", "384-well"):
        return "16x24", 16, 24
    import re
    m = re.match(r"^(\d+)x(\d+)$", g)
    if m:
        r, c = int(m.group(1)), int(m.group(2))
        if 1 <= r <= 26 and c >= 1:
            return f"{r}x{c}", r, c
    raise ValueError(f"Unsupported layout geometry: {geometry!r}")


def save_lab_profile_json(profile: LabDisciplineProfile, output_path: str) -> str:
    """Atomically write lab_profile.json via sibling tempfile + fsync + os.replace."""
    target = os.path.abspath(output_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".blc_prof_", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            json.dump(profile.to_dict(), handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    return target
