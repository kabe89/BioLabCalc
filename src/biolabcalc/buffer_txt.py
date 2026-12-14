"""Human-editable .txt buffer list and recipe loader for BioLabCalc.

Allows wet-lab scientists to adjust buffers, stocks, concentrations, pH,
components, and 1000 mL preparation recipes in a plain `.txt` file
(`buffer_recipes.txt`) without editing Python source files.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


_PARSE_CACHE: Dict[str, Tuple[float, Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]]] = {}


def get_default_buffer_list_txt_path() -> str:
    """Resolve user-editable buffer list .txt path (env -> cwd/buffer_recipes.txt -> .biolabcalc_data)."""
    override = os.environ.get("BIOLABCALC_BUFFER_LIST_TXT", "").strip()
    if override:
        return override
    cwd_path = os.path.join(os.getcwd(), "buffer_recipes.txt")
    data_path = os.path.join(os.getcwd(), ".biolabcalc_data", "buffer_recipes.txt")
    for cand in (cwd_path, data_path):
        if "\n" not in cand and len(cand) < 255:
            try:
                if Path(cand).is_file():
                    return cand
            except OSError:
                pass
    return cwd_path


def _atomic_write_txt(path: str, content: str) -> str:
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".blc_buf_", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return target


def _safe_num(raw: str) -> Optional[float]:
    try:
        return float(raw.strip())
    except (ValueError, TypeError):
        return None


def _compute_1000ml_recipe_amount(
    conc_val: Optional[float],
    conc_unit: Optional[str],
    mw_da: Optional[float],
) -> Tuple[float, str]:
    """Derive 1000 mL mass (g) or liquid volume (mL) when RecipeAmount is omitted."""
    if conc_val is None or not conc_unit:
        return 0.0, "g"
    u_low = conc_unit.strip().lower().replace("µ", "u")
    if u_low == "m" and mw_da:
        return round(conc_val * mw_da, 3), "g"
    if u_low == "mm" and mw_da:
        return round((conc_val / 1000.0) * mw_da, 3), "g"
    if u_low == "um" and mw_da:
        return round((conc_val / 1e6) * mw_da, 5), "g"
    if u_low in ("% w/v", "%"):
        return round(conc_val * 10.0, 3), "g"
    if u_low == "% v/v":
        return round(conc_val * 10.0, 3), "mL"
    if u_low in ("mg/ml", "g/l"):
        return round(conc_val, 3), "g"
    if u_low in ("ug/ml", "mg/l"):
        return round(conc_val / 1000.0, 4), "g"
    return 0.0, "g"


def _parse_component_line(raw: str) -> Dict[str, Any]:
    """Parse one `component = ...` pipe-delimited specification."""
    parts = [p.strip() for p in raw.split("|")]
    comp_name = parts[0] if parts else "Component"
    comp_acronym: Optional[str] = None
    conc_val: Optional[float] = None
    conc_unit: Optional[str] = None
    mw_da: Optional[float] = None
    recipe_amt: Optional[float] = None
    recipe_unit: Optional[str] = None
    note_parts: List[str] = []

    for idx, tok in enumerate(parts[1:], start=1):
        if not tok:
            continue
        low = tok.lower()
        if low.startswith("mw="):
            parsed_mw = _safe_num(tok.split("=", 1)[1])
            if parsed_mw is not None:
                mw_da = parsed_mw
            continue
        m_rec = re.match(
            r"^(?:recipe\s*=\s*)?(\d+(?:\.\d+)?)\s*(g|mg|ug|mL|uL|L)(?:\s+per\s+1000\s*mL)?$",
            tok,
            flags=re.IGNORECASE,
        )
        if m_rec:
            recipe_amt = float(m_rec.group(1))
            recipe_unit = m_rec.group(2)
            continue
        m_conc = re.match(
            r"^(\d+(?:\.\d+)?)\s*(%|%\s*w/v|%\s*v/v|M|mM|uM|µM|nM|mg/mL|ug/mL|g/L|X)$",
            tok,
            flags=re.IGNORECASE,
        )
        if m_conc and conc_val is None:
            conc_val = float(m_conc.group(1))
            conc_unit = re.sub(r"\s+", " ", m_conc.group(2).strip()).replace("µ", "u")
            continue
        if idx == 1 and comp_acronym is None and len(tok) <= 24:
            comp_acronym = tok
            continue
        note_parts.append(tok)

    if recipe_amt is None:
        recipe_amt, recipe_unit = _compute_1000ml_recipe_amount(conc_val, conc_unit, mw_da)

    conc_label = f"{conc_val:g} {conc_unit}".strip() if (conc_val is not None and conc_unit) else "-"
    mw_label = f"MW {mw_da:g}" if mw_da is not None else ("; ".join(note_parts) if note_parts else "-")
    return {
        "component_name": comp_name,
        "component_acronym": comp_acronym or comp_name,
        "conc_value": conc_val,
        "conc_unit": conc_unit,
        "mw_da": mw_da,
        "notes": "; ".join(note_parts) if note_parts else None,
        "recipe_amount": recipe_amt,
        "recipe_unit": recipe_unit or "g",
        "conc_label": conc_label,
        "mw_label": mw_label,
    }


def _split_aliases(raw: str) -> Tuple[str, ...]:
    if not raw.strip():
        return ()
    sep = "|" if "|" in raw else ","
    return tuple(a.strip() for a in raw.split(sep) if a.strip())


def parse_buffer_list_txt(txt_path: str) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Parse human-editable buffer_recipes.txt into (reagent_specs, buffer_catalog_recipes)."""
    if not txt_path or "\n" in txt_path or len(txt_path) >= 255:
        return {}, {}
    p = Path(txt_path)
    try:
        if not p.is_file():
            return {}, {}
    except OSError:
        return {}, {}

    text = p.read_text(encoding="utf-8", errors="ignore")
    sections: List[Tuple[str, Dict[str, Any]]] = []
    cur_key: Optional[str] = None
    cur_data: Dict[str, Any] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        m_sec = re.match(r"^\[([^\]]+)\]$", line)
        if m_sec:
            if cur_key is not None:
                sections.append((cur_key, cur_data))
            cur_key = m_sec.group(1).strip()
            cur_data = {"components": [], "steps": []}
            continue
        if cur_key is None or "=" not in line:
            continue
        k_raw, v_raw = line.split("=", 1)
        k_low = k_raw.strip().lower().replace(" ", "_")
        v_clean = v_raw.strip()
        if k_low == "component":
            cur_data["components"].append(_parse_component_line(v_clean))
        elif k_low == "step":
            if v_clean:
                cur_data["steps"].append(v_clean)
        else:
            cur_data[k_low] = v_clean

    if cur_key is not None:
        sections.append((cur_key, cur_data))

    reagent_specs: Dict[str, Dict[str, Any]] = {}
    recipes: Dict[str, Dict[str, Any]] = {}

    for sec_key, sec in sections:
        name = sec.get("name") or sec_key
        acronym = sec.get("acronym") or sec_key
        aliases = _split_aliases(sec.get("aliases", ""))
        category = sec.get("category") or "buffer"
        mw_da = _safe_num(sec.get("mw_da", ""))
        default_conc = _safe_num(sec.get("default_conc", ""))
        default_unit = sec.get("default_unit") or None
        ph_raw = sec.get("ph", "")
        ph_num = _safe_num(ph_raw)
        solvent = sec.get("solvent") or "H2O"
        storage = sec.get("storage_temp") or sec.get("storage") or "RT"
        batch_vol = _safe_num(sec.get("batch_volume_ml", "")) or 1000.0
        safety = sec.get("safety") or None
        notes = sec.get("notes") or None
        comps_parsed = sec["components"]
        steps_parsed = list(sec["steps"])

        reg_comps = tuple(
            {
                "component_name": c["component_name"],
                "component_acronym": c["component_acronym"],
                "conc_value": c["conc_value"],
                "conc_unit": c["conc_unit"],
                "mw_da": c["mw_da"],
                **({"notes": c["notes"]} if c.get("notes") else {}),
            }
            for c in comps_parsed
        )
        reagent_spec: Dict[str, Any] = {
            "name": name,
            "acronym": acronym,
            "alt_names": aliases,
            "category": category,
            "mw_da": mw_da,
            "default_conc": default_conc,
            "default_unit": default_unit,
            "ph": ph_num,
            "solvent": solvent,
            "storage_temp": storage,
        }
        if batch_vol and reg_comps:
            reagent_spec["default_batch_volume_ml"] = batch_vol
        if reg_comps:
            reagent_spec["components"] = reg_comps
        if notes:
            reagent_spec["notes"] = notes
        reagent_specs[sec_key] = reagent_spec

        if comps_parsed or steps_parsed:
            recipe_key = sec_key.upper().replace("-", "_").replace(" ", "_")
            recipe_comps = [
                (
                    c["component_name"],
                    float(c["recipe_amount"]),
                    str(c["recipe_unit"]),
                    str(c["conc_label"]),
                    str(c["mw_label"]),
                )
                for c in comps_parsed
            ]
            if not steps_parsed and recipe_comps:
                comp_desc = ", ".join(f"{amt:g} {unit} {cname}" for cname, amt, unit, _, _ in recipe_comps)
                steps_parsed = [
                    f"Combine {comp_desc} in ~800 mL {solvent}.",
                    f"Bring final volume to 1000 mL with {solvent}.",
                ]
            recipes[recipe_key] = {
                "name": name,
                "ph": ph_raw or (f"{ph_num:g}" if ph_num is not None else "Unadjusted"),
                "storage": storage,
                "safety": safety or "Follow standard laboratory PPE practices.",
                "components": recipe_comps,
                "steps": steps_parsed,
            }

    return reagent_specs, recipes


def load_buffer_overrides_from_txt(
    txt_path: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Load and mtime-cache parsed entries from buffer_recipes.txt if present."""
    path = txt_path or get_default_buffer_list_txt_path()
    if not path or "\n" in path or len(path) >= 255:
        return {}, {}
    try:
        st = os.stat(path)
    except OSError:
        return {}, {}
    cached = _PARSE_CACHE.get(path)
    if cached and cached[0] == st.st_mtime:
        return cached[1]
    parsed = parse_buffer_list_txt(path)
    _PARSE_CACHE[path] = (st.st_mtime, parsed)
    return parsed


def format_buffer_list_txt(
    reagents: Dict[str, Dict[str, Any]],
    recipes: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Serialize buffer/reagent definitions and preparation recipes into editable .txt format."""
    recipes = recipes or {}
    lines: List[str] = [
        "# BioLabCalc Editable Buffer & Reagent List + Recipes (.txt)",
        "# ============================================================================",
        "# Edit existing [SECTION] blocks or append new buffers/recipes in any text editor.",
        "# Changes take effect automatically in Excel Sequence_Resource_Catalog /",
        "# Buffer_Compositions tabs, `biolabcalc buffer`, `biolabcalc tube`, and registry scaling.",
        "#",
        "# Component syntax:",
        "#   component = Name | Acronym | TargetConc Unit | MW=<g/mol> | <Amount> <g|mL> per 1000 mL | Notes",
        "# ============================================================================",
        "",
    ]

    # Map normalized recipe keys to match reagent sections cleanly
    recipe_by_norm: Dict[str, Dict[str, Any]] = {
        k.upper().replace("-", "_").replace(" ", "_"): v for k, v in recipes.items()
    }
    emitted_recipe_keys: set = set()

    for key, spec in reagents.items():
        norm_k = key.upper().replace("-", "_").replace(" ", "_")
        rec = recipe_by_norm.get(norm_k)
        if rec:
            emitted_recipe_keys.add(norm_k)

        lines.append(f"[{key}]")
        lines.append(f"name = {spec.get('name') or key}")
        if spec.get("acronym"):
            lines.append(f"acronym = {spec['acronym']}")
        aliases = spec.get("alt_names") or ()
        if aliases:
            lines.append("aliases = " + " | ".join(str(a) for a in aliases))
        lines.append(f"category = {spec.get('category') or 'reagent'}")
        if spec.get("mw_da") is not None:
            lines.append(f"mw_da = {spec['mw_da']}")
        if spec.get("default_conc") is not None:
            lines.append(f"default_conc = {spec['default_conc']}")
        if spec.get("default_unit"):
            lines.append(f"default_unit = {spec['default_unit']}")
        if spec.get("ph") is not None:
            lines.append(f"ph = {spec['ph']}")
        elif rec and rec.get("ph"):
            lines.append(f"ph = {rec['ph']}")
        lines.append(f"solvent = {spec.get('solvent') or 'H2O'}")
        lines.append(f"storage_temp = {spec.get('storage_temp') or (rec.get('storage') if rec else 'RT')}")
        if spec.get("default_batch_volume_ml") is not None:
            lines.append(f"batch_volume_ml = {spec['default_batch_volume_ml']:g}")

        # Build component recipe lookup when a full 1000 mL recipe is paired
        rec_amt_map: Dict[str, Tuple[float, str, str]] = {}
        if rec:
            for r_name, r_amt, r_unit, _r_mol, r_note in rec.get("components", ()):
                rec_amt_map[r_name.lower()] = (r_amt, r_unit, r_note)

        reg_comps = spec.get("components") or ()
        if reg_comps:
            for cp in reg_comps:
                cname = cp["component_name"]
                cacr = cp.get("component_acronym") or cname
                cval = cp.get("conc_value")
                cunit = cp.get("conc_unit") or ""
                conc_s = f"{cval:g} {cunit}".strip() if cval is not None else ""
                mw_s = f"MW={cp['mw_da']:g}" if cp.get("mw_da") is not None else ""
                rec_hit = rec_amt_map.get(cname.lower()) or rec_amt_map.get(f"{cname} base".lower())
                if rec_hit is not None:
                    amt_s = f"{rec_hit[0]:g} {rec_hit[1]} per 1000 mL"
                else:
                    calc_amt, calc_u = _compute_1000ml_recipe_amount(cval, cunit, cp.get("mw_da"))
                    amt_s = f"{calc_amt:g} {calc_u} per 1000 mL" if calc_amt > 0 else ""
                cnote = cp.get("notes") or ""
                fields = [p for p in (cname, cacr, conc_s, mw_s, amt_s, cnote) if p]
                lines.append("component = " + " | ".join(fields))
        elif rec:
            for r_name, r_amt, r_unit, r_mol, r_note in rec.get("components", ()):
                amt_s = f"{r_amt:g} {r_unit} per 1000 mL"
                fields = [p for p in (r_name, r_mol, amt_s, r_note if r_note != "-" else "") if p]
                lines.append("component = " + " | ".join(fields))

        if rec:
            for step in rec.get("steps", ()):
                lines.append(f"step = {step}")
            if rec.get("safety"):
                lines.append(f"safety = {rec['safety']}")
        if spec.get("notes"):
            lines.append(f"notes = {spec['notes']}")
        lines.append("")

    for norm_k, rec in recipe_by_norm.items():
        if norm_k in emitted_recipe_keys:
            continue
        lines.append(f"[{norm_k}]")
        lines.append(f"name = {rec.get('name') or norm_k}")
        lines.append("category = buffer")
        if rec.get("ph"):
            lines.append(f"ph = {rec['ph']}")
        if rec.get("storage"):
            lines.append(f"storage_temp = {rec['storage']}")
        for r_name, r_amt, r_unit, r_mol, r_note in rec.get("components", ()):
            amt_s = f"{r_amt:g} {r_unit} per 1000 mL"
            fields = [p for p in (r_name, r_mol, amt_s, r_note if r_note != "-" else "") if p]
            lines.append("component = " + " | ".join(fields))
        for step in rec.get("steps", ()):
            lines.append(f"step = {step}")
        if rec.get("safety"):
            lines.append(f"safety = {rec['safety']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_buffer_list_txt(
    output_path: Optional[str] = None,
    reagents: Optional[Dict[str, Dict[str, Any]]] = None,
    recipes: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Export combined buffer/reagent list & recipes to a user-editable .txt file."""
    target = output_path or get_default_buffer_list_txt_path()
    if reagents is None:
        from .resource_registry import COMMON_REAGENT_ACRONYMS
        reagents = COMMON_REAGENT_ACRONYMS
    if recipes is None:
        from .buffers import BUFFER_CATALOG
        recipes = BUFFER_CATALOG
    content = format_buffer_list_txt(reagents=reagents, recipes=recipes)
    return _atomic_write_txt(target, content)
