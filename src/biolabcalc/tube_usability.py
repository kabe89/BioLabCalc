"""Benchtop usability helpers: pre-import snapshots/undo, audit log, calculator bridge, manifests & cryo labels."""

from __future__ import annotations

import csv
import html
import io
import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .lab_users import get_active_user, get_user
from .tube_inventory import TubeInventory, TubeRecord, _atomic_write_text, _csv_safe_cell

DEFAULT_SNAPSHOT_DIR = os.path.join(".biolabcalc_data", "snapshots")
DEFAULT_AUDIT_LOG_PATH = os.path.join(".biolabcalc_data", "inventory_audit.jsonl")
DEFAULT_LAST_SESSION_PATH = os.path.join(".biolabcalc_data", "last_session.json")

_MOLAR_SCALE_M = {
    "M": 1.0,
    "mM": 1e-3,
    "uM": 1e-6,
    "µM": 1e-6,
    "nM": 1e-9,
    "pM": 1e-12,
}

_MASS_CONC_MG_ML = {
    "g/L": 1.0,
    "mg/mL": 1.0,
    "ug/uL": 1.0,
    "µg/µL": 1.0,
    "ug/mL": 1e-3,
    "µg/mL": 1e-3,
    "ng/uL": 1e-3,
    "ng/µL": 1e-3,
    "% w/v": 10.0,
    "%": 10.0,
}

_ACTIVITY_U_UL = {
    "U/uL": 1.0,
    "U/µL": 1.0,
    "U/mL": 1e-3,
}


def _safe_is_file(path: Optional[str]) -> bool:
    if not path or "\n" in path or "\r" in path or len(path) >= 255:
        return False
    try:
        return Path(path).is_file()
    except OSError:
        return False


def get_snapshot_dir(custom_dir: Optional[str] = None) -> str:
    if custom_dir:
        return os.path.abspath(custom_dir)
    env = os.environ.get("BIOLABCALC_SNAPSHOT_DIR")
    return os.path.abspath(env) if env else os.path.abspath(DEFAULT_SNAPSHOT_DIR)


def get_audit_log_path(custom_path: Optional[str] = None) -> str:
    if custom_path:
        return os.path.abspath(custom_path)
    env = os.environ.get("BIOLABCALC_AUDIT_LOG")
    return os.path.abspath(env) if env else os.path.abspath(DEFAULT_AUDIT_LOG_PATH)


def create_inventory_snapshot(
    inventory: TubeInventory,
    reason: str = "import",
    snapshot_dir: Optional[str] = None,
) -> str:
    """Create a timestamped JSON snapshot of inventory before bulk mutation."""
    sdir = get_snapshot_dir(snapshot_dir)
    os.makedirs(sdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe_reason = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in reason)[:32] or "snap"
    fname = f"inv_snapshot_{stamp}_{safe_reason}_{uuid.uuid4().hex[:6]}.json"
    return inventory.to_json(os.path.join(sdir, fname))


def rollback_last_snapshot(
    target_inventory_path: Optional[str] = None,
    snapshot_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Restore the most recent inventory snapshot from snapshot_dir."""
    sdir = get_snapshot_dir(snapshot_dir)
    if not os.path.isdir(sdir):
        raise FileNotFoundError(f"Snapshot directory not found: {sdir}")
    candidates = sorted(
        f for f in os.listdir(sdir) if f.startswith("inv_snapshot_") and f.endswith(".json")
    )
    if not candidates:
        raise FileNotFoundError("No inventory snapshots available to rollback")

    latest_path = os.path.join(sdir, candidates[-1])
    inv = TubeInventory.from_json(latest_path)
    restored_to: Optional[str] = None
    if target_inventory_path:
        restored_to = inv.to_json(target_inventory_path)
    return {
        "status": "success",
        "snapshot_path": latest_path,
        "restored_to": restored_to,
        "box_count": len(inv.boxes),
        "tube_count": len(inv.tubes),
        "inventory": inv,
    }


def append_audit_event(
    action: str,
    tube_id: Optional[str] = None,
    sample_name: Optional[str] = None,
    delta_volume_ul: Optional[float] = None,
    details: Optional[Dict[str, Any]] = None,
    actor: Optional[str] = None,
    audit_path: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Append an immutable JSONL audit trail event auto-tagged with active researcher."""
    target = get_audit_log_path(audit_path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)

    resolved_actor = actor
    if not resolved_actor:
        u = get_active_user(db_path=db_path)
        if u is not None:
            resolved_actor = u.user_id

    event: Dict[str, Any] = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "actor": resolved_actor or "system",
        "action": action,
        "tube_id": tube_id,
        "sample_name": sample_name,
        "delta_volume_ul": delta_volume_ul,
        "details": details or {},
    }
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, default=str) + "\n")
    return event


def read_audit_log(
    audit_path: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Read recent events from `.biolabcalc_data/inventory_audit.jsonl` (newest last)."""
    target = get_audit_log_path(audit_path)
    if not _safe_is_file(target):
        return []
    events: List[Dict[str, Any]] = []
    with open(target, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    if limit and limit > 0:
        return events[-limit:]
    return events


def load_last_session(session_path: Optional[str] = None) -> Dict[str, Any]:
    """Load saved quick-log benchtop defaults (`freezer`, `box_label`, `box_color`)."""
    target = os.path.abspath(session_path) if session_path else os.path.abspath(DEFAULT_LAST_SESSION_PATH)
    if not _safe_is_file(target):
        return {}
    try:
        data = json.loads(Path(target).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_last_session(data: Dict[str, Any], session_path: Optional[str] = None) -> str:
    """Persist quick-log session defaults atomically."""
    target = os.path.abspath(session_path) if session_path else os.path.abspath(DEFAULT_LAST_SESSION_PATH)
    return _atomic_write_text(target, json.dumps(data, indent=2))


def _normalize_unit(u: Optional[str]) -> str:
    raw = (u or "").strip()
    if raw == "% w/v":
        return "% w/v"
    if raw == "% v/v":
        return "% v/v"
    low = raw.lower()
    mapping = {
        "m": "M",
        "mm": "mM",
        "um": "uM",
        "µm": "uM",
        "nm": "nM",
        "pm": "pM",
        "mg/ml": "mg/mL",
        "g/l": "g/L",
        "ug/ul": "ug/uL",
        "µg/µl": "ug/uL",
        "ug/ml": "ug/mL",
        "µg/ml": "ug/mL",
        "ng/ul": "ng/uL",
        "ng/µl": "ng/uL",
        "x": "X",
        "u/ul": "U/uL",
        "u/µl": "U/uL",
        "u/ml": "U/mL",
        "%": "%",
        "% w/v": "% w/v",
        "% v/v": "% v/v",
    }
    return mapping.get(low, raw)


def _to_comparable_concentration(
    val: float,
    unit: str,
    mw_da: Optional[float],
) -> Tuple[str, float]:
    """Normalize concentration into comparable family ('molar', 'mass', 'x', 'pct_vv', 'activity')."""
    u = _normalize_unit(unit)
    if u in _MOLAR_SCALE_M:
        return "molar", val * _MOLAR_SCALE_M[u]
    if u in _MASS_CONC_MG_ML:
        return "mass", val * _MASS_CONC_MG_ML[u]
    if u == "X":
        return "x", val
    if u == "% v/v":
        return "pct_vv", val
    if u in _ACTIVITY_U_UL:
        return "activity", val * _ACTIVITY_U_UL[u]
    raise ValueError(f"Unsupported concentration unit {unit!r} for C1*V1=C2*V2 dilution")


def calculate_dilution_from_tube(
    tube: TubeRecord,
    target_conc: float,
    target_conc_unit: Optional[str],
    final_volume_ul: float,
) -> Dict[str, Any]:
    """Compute C1*V1 = C2*V2 stock + diluent volumes directly from a TubeRecord's stored state."""
    if tube.concentration_value is None or not tube.concentration_unit:
        raise ValueError(f"Tube '{tube.sample_name}' ({tube.tube_id}) does not have a stored concentration")
    if float(final_volume_ul) <= 0:
        raise ValueError("final_volume_ul must be positive")
    if float(target_conc) <= 0:
        raise ValueError("target_conc must be positive")

    c1 = float(tube.concentration_value)
    u1 = _normalize_unit(tube.concentration_unit)
    c2 = float(target_conc)
    u2 = _normalize_unit(target_conc_unit or u1)
    v2 = float(final_volume_ul)
    mw = tube.effective_mw_da

    fam1, base1 = _to_comparable_concentration(c1, u1, mw)
    fam2, base2 = _to_comparable_concentration(c2, u2, mw)

    # Bridge mass <-> molar when MW is known!
    if fam1 != fam2:
        if fam1 == "mass" and fam2 == "molar":
            if not mw or mw <= 0:
                raise ValueError(
                    f"Cannot convert {u1} -> {u2} without molecular weight (Da) for '{tube.sample_name}'"
                )
            # base1 in mg/mL = g/L -> M = (g/L) / mw_da
            base1 = base1 / mw
            fam1 = "molar"
        elif fam1 == "molar" and fam2 == "mass":
            if not mw or mw <= 0:
                raise ValueError(
                    f"Cannot convert {u1} -> {u2} without molecular weight (Da) for '{tube.sample_name}'"
                )
            base1 = base1 * mw
            fam1 = "mass"
        else:
            raise ValueError(f"Incompatible concentration families: stock {u1} vs target {u2}")

    if base2 > base1:
        raise ValueError(
            f"Target concentration ({c2} {u2}) exceeds stock concentration ({c1} {u1}) for '{tube.sample_name}'"
        )

    v1 = round((base2 / base1) * v2, 4)
    diluent = round(v2 - v1, 4)
    sufficient = tube.volume_ul is None or tube.volume_ul >= v1

    return {
        "tube_id": tube.tube_id,
        "sample_name": tube.sample_name,
        "stock_conc_value": c1,
        "stock_conc_unit": u1,
        "target_conc_value": c2,
        "target_conc_unit": u2,
        "mw_da": mw,
        "final_volume_ul": v2,
        "stock_volume_ul": v1,
        "diluent_volume_ul": diluent,
        "dilution_factor": round(base1 / base2, 4),
        "available_volume_ul": tube.volume_ul,
        "sufficient_stock_volume": sufficient,
    }


def write_starter_box_manifest(output_path: str = "boxes_manifest.csv") -> str:
    """Write a starter CSV box manifest for quick mass generation / batch setup."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["box_label", "freezer_name", "slots", "color_tag", "storage_temp", "tube_type", "default_communal"])
    writer.writerow(["Aptamer Box 1", "-80C Cryo Vault", "81", "blue", "-80C", "1.5 mL Microcentrifuge", "No"])
    writer.writerow(["Plasmid Archive 1", "-80C Cryo Vault", "81", "purple", "-80C", "1.5 mL Microcentrifuge", "Yes"])
    writer.writerow(["Purified Proteins", "-80C Cryo Vault", "100", "green", "-80C", "Cryo Vial", "No"])
    writer.writerow(["General Buffers", "4C Fridge", "81", "teal", "4C", "50 mL Conical", "Yes"])
    return _atomic_write_text(output_path, buf.getvalue())


def _resolve_initials(tube: TubeRecord, user_db_path: Optional[str]) -> str:
    key = tube.owner_id or tube.owner or tube.maker_id
    if not key:
        return "-"
    if user_db_path and _safe_is_file(user_db_path):
        u = get_user(key, db_path=user_db_path)
        if u and u.initials:
            return u.initials
    parts = [p for p in key.replace("_", " ").split() if p]
    if len(parts) >= 2:
        return "".join(p[0].upper() for p in parts[:3])
    return key[:3].upper()


def export_cryo_labels_csv(
    tubes: Sequence[TubeRecord],
    output_path: Optional[str] = None,
    user_db_path: Optional[str] = None,
) -> str:
    """Export Brady/Dymo/Avery cryo-label CSV rows with formula-injection protection."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["Cap_Line1", "Cap_Line2", "Side_Line1", "Side_Line2", "Side_Line3", "Owner_Initials", "Short_ID"])
    for t in tubes:
        initials = _resolve_initials(t, user_db_path)
        cap1 = t.sample_name[:12]
        cap2 = t.cycle_number or (f"{t.box_label or ''}:{t.slot or ''}".strip(":")) or t.tube_id[:8]
        conc_s = f"{t.concentration_value:g}{t.concentration_unit or ''}".strip() if t.concentration_value is not None else ""
        vol_s = f"{t.volume_in_unit:g}{t.volume_unit}" if t.volume_in_unit is not None else ""
        side2 = " | ".join(p for p in (conc_s, vol_s) if p) or (t.sample_type or "")
        side3 = f"{t.box_label or '-'}:{t.slot or '-'} {t.date_made or ''}".strip()
        writer.writerow(
            [
                _csv_safe_cell(cap1),
                _csv_safe_cell(cap2),
                _csv_safe_cell(t.sample_name),
                _csv_safe_cell(side2),
                _csv_safe_cell(side3),
                _csv_safe_cell(initials),
                _csv_safe_cell(t.tube_id[:10]),
            ]
        )
    text = buf.getvalue()
    if output_path:
        _atomic_write_text(output_path, text)
    return text


def export_cryo_labels_svg(
    tubes: Sequence[TubeRecord],
    output_path: Optional[str] = None,
    user_db_path: Optional[str] = None,
) -> str:
    """Generate a pure-Python printable Avery-style SVG cryo-label sheet (3 columns)."""
    cols = 3
    card_w = 240
    card_h = 84
    pad_x = 18
    pad_y = 18
    gap = 12

    n = max(1, len(tubes))
    rows = (n + cols - 1) // cols
    width = pad_x * 2 + cols * card_w + (cols - 1) * gap
    height = pad_y * 2 + rows * card_h + (rows - 1) * gap

    parts: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect x="0" y="0" width="100%" height="100%" fill="#FFFFFF"/>',
    ]

    for idx, t in enumerate(tubes):
        r = idx // cols
        c = idx % cols
        x = pad_x + c * (card_w + gap)
        y = pad_y + r * (card_h + gap)
        initials = _resolve_initials(t, user_db_path)
        conc_s = f"{t.concentration_value:g} {t.concentration_unit or ''}".strip() if t.concentration_value is not None else "-"
        vol_s = f"{t.volume_in_unit:g} {t.volume_unit}" if t.volume_in_unit is not None else "-"
        box_slot = f"{t.box_label or '-'}:{t.slot or '-'}"
        date_s = t.date_made or ""
        comm_tag = " [COM]" if t.is_communal else ""

        parts.append(
            f'<g transform="translate({x},{y})">'
            f'<rect x="0" y="0" width="{card_w}" height="{card_h}" rx="6" fill="#FFFFFF" stroke="#0F172A" stroke-width="1.5"/>'
            f'<text x="10" y="20" font-family="Arial, sans-serif" font-size="12" font-weight="bold" fill="#0F172A">{html.escape(t.sample_name[:26])}</text>'
            f'<text x="10" y="38" font-family="monospace" font-size="10" fill="#1E293B">{html.escape(conc_s)} | {html.escape(vol_s)}</text>'
            f'<text x="10" y="55" font-family="Arial, sans-serif" font-size="10" fill="#334155">{html.escape(box_slot)} | Owner: {html.escape(initials)}{html.escape(comm_tag)}</text>'
            f'<text x="10" y="72" font-family="monospace" font-size="9" fill="#475569">{html.escape(t.tube_id[:16])} {html.escape(date_s)}</text>'
            "</g>"
        )

    parts.append("</svg>")
    svg_text = "\n".join(parts) + "\n"
    if output_path:
        _atomic_write_text(output_path, svg_text)
    return svg_text
