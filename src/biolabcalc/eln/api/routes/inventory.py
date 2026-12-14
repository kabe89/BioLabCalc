"""
Module: biolabcalc.eln.api.routes.inventory
Component: Freezer Spatial Hierarchy, 2D Grid Occupancy, Excel I/O & Lineage REST Endpoints
Architectural Role: REST routes exposing cold-chain spatial hierarchy (Room -> Unit -> Rack -> Box),
2D box grid slot occupancy matrices, effortless tube/reagent logging, binary Excel exports, and CSV import.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any, Dict, List, Optional

from ...services.inventory_service import (
    VersionConflictError,
    get_inventory_service,
    normalize_volume_unit as inventory_service_normalize_vol_unit,
)
from ..auth import PERM_INVENTORY_MOVE, PERM_INVENTORY_PLACE, UserSession, get_auth_service
from ..router import Router

router = Router(prefix="/api/v1/inventory")
inventory_service = get_inventory_service()
auth_service = get_auth_service()

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/hierarchy")
def get_spatial_hierarchy(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Retrieve full multi-tier freezer spatial hierarchy (Room -> Storage Unit -> Rack -> Box)."""
    hierarchy = inventory_service.get_full_hierarchy()
    return {"status": "success", "hierarchy": hierarchy}


@router.post("/boxes")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def create_box(payload: Dict[str, Any], current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Create a freezer storage box or general reagents container."""
    box = inventory_service.create_box(
        rack_id=payload["rack_id"],
        name=payload["name"],
        box_type=payload.get("box_type", "9x9"),
        temperature_target=payload.get("temperature_target", "-80C"),
        box_label=payload.get("box_label"),
        color_tag=payload.get("color_tag", "blue"),
        tube_type=payload.get("tube_type"),
        description=payload.get("description", ""),
        row_count=payload.get("row_count") or payload.get("rows"),
        col_count=payload.get("col_count") or payload.get("cols"),
    )
    return {"status": "success", "box": box.to_dict()}


@router.get("/boxes/{box_id}/grid")
def get_box_grid(box_id: str, current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Retrieve 2D grid matrix showing slot occupancy and tube summaries for a storage box."""
    grid = inventory_service.get_box_grid(box_id)
    return {"status": "success", "box_grid": grid}


@router.get("/boxes/{box_id}/export/excel")
def export_box_excel(
    box_id: str,
    include_seq: str = "true",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Stream a single box's populated Excel logging sheet (.xlsx)."""
    inc_seq = str(include_seq).lower() not in ("false", "0", "no")
    raw = inventory_service.export_box_logging_sheet_bytes(box_id, include_sequence_column=inc_seq, empty_template=False)
    return {
        "_binary": True,
        "content": raw,
        "content_type": XLSX_MIME,
        "filename": f"{box_id}_box_log.xlsx",
    }


@router.get("/boxes/{box_id}/template/excel")
def export_box_template_excel(
    box_id: str,
    include_seq: str = "true",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Stream an empty pre-numbered Excel template (.xlsx) for a box."""
    inc_seq = str(include_seq).lower() not in ("false", "0", "no")
    raw = inventory_service.export_box_logging_sheet_bytes(box_id, include_sequence_column=inc_seq, empty_template=True)
    return {
        "_binary": True,
        "content": raw,
        "content_type": XLSX_MIME,
        "filename": f"{box_id}_template.xlsx",
    }


@router.get("/export/excel")
def export_all_inventory_excel(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Stream the entire ELN tube inventory as a binary Excel workbook (.xlsx)."""
    raw = inventory_service.export_inventory_excel_bytes()
    return {
        "_binary": True,
        "content": raw,
        "content_type": XLSX_MIME,
        "filename": "BioLabCalc_Master_Tube_Inventory.xlsx",
    }


@router.get("/export/general-reagents/excel")
def export_general_reagents_excel(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Stream the General Reagents & Scalable Buffers Excel workbook (.xlsx)."""
    raw = inventory_service.export_general_reagents_excel_bytes()
    return {
        "_binary": True,
        "content": raw,
        "content_type": XLSX_MIME,
        "filename": "General_Reagents_and_Buffers.xlsx",
    }


@router.post("/export/mass-boxes")
def export_mass_boxes_excel(
    payload: Optional[Dict[str, Any]] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Stream a combined multi-box + General Reagents Excel workbook (.xlsx)."""
    body = payload or {}
    box_ids = body.get("box_ids")
    inc_seq = bool(body.get("include_sequence_column", True))
    raw = inventory_service.export_mass_boxes_excel_bytes(box_ids=box_ids, include_sequence_column=inc_seq)
    return {
        "_binary": True,
        "content": raw,
        "content_type": XLSX_MIME,
        "filename": "BioLabCalc_Mass_Freezer_Boxes.xlsx",
    }


@router.get("/tubes")
def search_tubes(
    q: str = "",
    sample_type: Optional[str] = None,
    protein_type: Optional[str] = None,
    cycle_number: Optional[str] = None,
    box_id: Optional[str] = None,
    box_label: Optional[str] = None,
    status: Optional[str] = None,
    seq_query: Optional[str] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Search and filter tubes across primary name, aliases, cycle, composition, custom fields, and sequences."""
    tubes = inventory_service.search_tubes(
        query=q,
        sample_type=sample_type,
        protein_type=protein_type,
        cycle_number=cycle_number,
        box_id=box_id,
        box_label=box_label,
        status=status,
        seq_query=seq_query,
    )
    return {"status": "success", "count": len(tubes), "tubes": tubes}


def _normalize_payload_volume_ul(payload: Dict[str, Any], legacy_keys: tuple) -> tuple:
    """Normalize canonical (volume_value/volume + volume_unit) or legacy volume_ul payloads.

    Supports L (* 1e6), mL (* 1e3), uL/µL (* 1), and nL (* 1e-3). Rejects ambiguous
    mixed payloads combining legacy volume_ul/volume_each_ul with a non-uL volume_unit.
    """
    raw_unit = payload.get("volume_unit")
    unit_clean = (str(raw_unit).strip() if raw_unit is not None else "")
    unit_low = unit_clean.lower().replace("µ", "u")
    if unit_low == "nl":
        factor = 1e-3
        vunit_norm = "uL"
        is_non_ul = True
    else:
        vunit_norm = inventory_service_normalize_vol_unit(raw_unit)
        factor = 1_000_000.0 if vunit_norm == "L" else (1000.0 if vunit_norm == "mL" else 1.0)
        is_non_ul = vunit_norm in ("L", "mL")

    if payload.get("volume_value") is not None:
        return (float(payload["volume_value"]) * factor, vunit_norm, None)
    if payload.get("volume") is not None:
        return (float(payload["volume"]) * factor, vunit_norm, None)

    for key in legacy_keys:
        if key in payload and payload[key] is not None:
            if unit_clean and is_non_ul:
                return (
                    0.0,
                    vunit_norm,
                    (
                        {
                            "status": "error",
                            "code": "ambiguous_volume_payload",
                            "message": (
                                f"Ambiguous volume payload: '{key}' cannot be combined with "
                                f"volume_unit={raw_unit!r}. Pass 'volume_value' with 'volume_unit' instead."
                            ),
                        },
                        422,
                    ),
                )
            return (float(payload[key]), "uL" if unit_clean == "" else vunit_norm, None)

    return (0.0, vunit_norm, None)


@router.post("/tubes/aliquots")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def place_aliquots(payload: Dict[str, Any], current_user: Optional[UserSession] = None):
    """Place identical aliquots across multiple slots in one batch."""
    user_id = current_user.username if current_user else "active_researcher"
    slots = payload.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError("'slots' must be a non-empty list of slot strings.")
    vol_each, vunit_norm, err_resp = _normalize_payload_volume_ul(payload, ("volume_each_ul", "volume_ul"))
    if err_resp is not None:
        return err_resp
    tubes = inventory_service.place_aliquots(
        box_id=payload["box_id"],
        slots=slots,
        sample_name=payload["sample_name"],
        volume_each_ul=vol_each,
        user_id=user_id,
        sample_type=payload.get("sample_type"),
        alt_names=payload.get("alt_names"),
        sequence=payload.get("sequence"),
        cycle_number=payload.get("cycle_number"),
        concentration_value=payload.get("concentration_value"),
        concentration_unit=payload.get("concentration_unit"),
        volume_unit=vunit_norm,
        composition_summary=payload.get("composition_summary"),
        ph=payload.get("ph"),
        custom_fields=payload.get("custom_fields"),
        notes=payload.get("notes", ""),
    )
    return {"status": "success", "count": len(tubes), "tubes": [t.to_dict() for t in tubes]}


@router.post("/tubes")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def place_tube(payload: Dict[str, Any], current_user: Optional[UserSession] = None):
    """Place a new tube or reagent bottle in inventory (auto-parsing shorthand like '10% APS')."""
    user_id = current_user.username if current_user else "active_researcher"
    vol_ul, vunit_norm, err_resp = _normalize_payload_volume_ul(payload, ("volume_ul",))
    if err_resp is not None:
        return err_resp

    tube = inventory_service.place_tube(
        box_id=payload["box_id"],
        slot=payload["slot"],
        sample_name=payload["sample_name"],
        volume_ul=vol_ul,
        concentration_mg_ml=float(payload["concentration_mg_ml"]) if "concentration_mg_ml" in payload and payload["concentration_mg_ml"] is not None else None,
        barcode=payload.get("barcode"),
        construct_id=payload.get("construct_id"),
        pool_id=payload.get("pool_id"),
        daily_entry_id=payload.get("daily_entry_id"),
        campaign_id=payload.get("campaign_id"),
        nanodrop_id=payload.get("nanodrop_id"),
        notes=payload.get("notes", ""),
        user_id=user_id,
        sample_type=payload.get("sample_type"),
        alt_names=payload.get("alt_names"),
        sequence_ref=payload.get("sequence_ref"),
        sequence=payload.get("sequence"),
        cycle_number=payload.get("cycle_number"),
        concentration_value=float(payload["concentration_value"]) if payload.get("concentration_value") is not None else None,
        concentration_unit=payload.get("concentration_unit"),
        volume_unit=vunit_norm,
        mw_da=float(payload["mw_da"]) if payload.get("mw_da") is not None else None,
        molecular_weight_kda=float(payload["molecular_weight_kda"]) if payload.get("molecular_weight_kda") is not None else None,
        length_bp=int(payload["length_bp"]) if payload.get("length_bp") is not None else None,
        date_made=payload.get("date_made"),
        expiration_date=payload.get("expiration_date"),
        contents=payload.get("contents"),
        buffer_or_solvent=payload.get("buffer_or_solvent"),
        composition_summary=payload.get("composition_summary"),
        composition_json=payload.get("composition_json"),
        protein_type=payload.get("protein_type"),
        prep_scale=payload.get("prep_scale"),
        is_large_scale=payload.get("is_large_scale"),
        is_purified_single_band=payload.get("is_purified_single_band"),
        ph=float(payload["ph"]) if payload.get("ph") is not None else None,
        ph_temp_c=float(payload["ph_temp_c"]) if payload.get("ph_temp_c") is not None else None,
        tube_type=payload.get("tube_type"),
        is_commercial=payload.get("is_commercial"),
        vendor=payload.get("vendor"),
        reference_number=payload.get("reference_number"),
        lot_number=payload.get("lot_number"),
        modifiers=payload.get("modifiers"),
        custom_fields=payload.get("custom_fields"),
        max_freeze_thaw=int(payload["max_freeze_thaw"]) if payload.get("max_freeze_thaw") is not None else None,
    )
    return {"status": "success", "tube": tube.to_dict()}


@router.put("/tubes/{tube_id}")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def update_tube(tube_id: str, payload: Dict[str, Any], current_user: Optional[UserSession] = None):
    """Update tube metadata, custom fields, cycle number, or concentration with optimistic locking."""
    user_id = current_user.username if current_user else "active_researcher"
    try:
        tube = inventory_service.update_tube(tube_id=tube_id, updates=payload, user_id=user_id)
        return {"status": "success", "tube": tube.to_dict()}
    except VersionConflictError as exc:
        return (
            {
                "status": "error",
                "code": "version_conflict",
                "message": str(exc),
                "expected_version": exc.expected_version,
                "current_version": exc.current_version,
                "current_tube": exc.current_tube,
            },
            409,
        )


router.add_route("PATCH", "/tubes/{tube_id}", update_tube)


@router.post("/tubes/{tube_id}/consume")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def consume_tube(tube_id: str, payload: Dict[str, Any], current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Deduct consumed volume from a tube and track freeze-thaw cycles."""
    user_id = current_user.username if current_user else "active_researcher"
    tube = inventory_service.consume_volume(
        tube_id=tube_id,
        volume_ul=float(payload["volume_ul"]),
        increment_freeze_thaw=bool(payload.get("increment_freeze_thaw", True)),
        user_id=user_id,
    )
    return {"status": "success", "tube": tube.to_dict()}


@router.delete("/tubes/{tube_id}")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def delete_tube(tube_id: str, current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Delete a tube from inventory."""
    user_id = current_user.username if current_user else "active_researcher"
    inventory_service.delete_tube(tube_id=tube_id, user_id=user_id)
    return {"status": "success", "deleted": True, "tube_id": tube_id}


@router.post("/tubes/{tube_id}/move")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def move_tube(tube_id: str, payload: Dict[str, Any], current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Relocate a tube to a new box coordinate with an immutable audit log entry."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.move_tube(
        tube_id=tube_id,
        target_box_id=payload["target_box_id"],
        target_slot=payload["target_slot"],
        user_id=user_id,
        reason=payload.get("reason", "Routine inventory relocation"),
    )
    return {"status": "success", "move_result": res}


@router.get("/tubes/{tube_id}/lineage")
def resolve_tube_lineage(tube_id: str, current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Resolve complete upstream sample lineage tree for a given tube."""
    lineage = inventory_service.resolve_lineage(tube_id)
    return {"status": "success", "lineage": lineage}


@router.get("/alerts")
def get_inventory_alerts(
    low_vol: str = "15.0",
    days: str = "30",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Retrieve proactive freezer inventory alerts (expired, expiring, low vol, F/T, duplicates, alumni)."""
    alerts = inventory_service.get_alerts(
        low_volume_threshold_ul=float(low_vol),
        expiring_within_days=int(days),
    )
    return {"status": "success", "alerts": alerts}


@router.get("/search")
def unified_inventory_search(
    q: str = "",
    owner: Optional[str] = None,
    maker: Optional[str] = None,
    communal_only: str = "false",
    personal_only: str = "false",
    active_owners_only: str = "false",
    left_lab_only: str = "false",
    sample_type: Optional[str] = None,
    cycle_number: Optional[str] = None,
    box_label: Optional[str] = None,
    seq_query: Optional[str] = None,
    in_stock_only: str = "false",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Unified smart search across freezer boxes, general reagents, and registry items."""
    def _b(v: str) -> bool:
        return str(v).strip().lower() in ("1", "true", "yes", "y")

    hits = inventory_service.unified_search(
        query=q,
        owner=owner,
        maker=maker,
        communal_only=_b(communal_only),
        personal_only=_b(personal_only),
        active_owners_only=_b(active_owners_only),
        left_lab_only=_b(left_lab_only),
        sample_type=sample_type,
        cycle_number=cycle_number,
        box_label=box_label,
        seq_query=seq_query,
        in_stock_only=_b(in_stock_only),
    )
    return {"status": "success", "count": len(hits), "results": hits}


@router.get("/boxes/{box_id}/labels/csv")
def export_box_labels_csv_route(
    box_id: str,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Stream Brady/Dymo/Avery cryo-label CSV rows for a storage box."""
    csv_text = inventory_service.export_box_labels_csv(box_id)
    return {
        "_binary": True,
        "content": csv_text.encode("utf-8"),
        "content_type": "text/csv; charset=utf-8",
        "filename": f"{box_id}_cryo_labels.csv",
    }


@router.post("/tubes/{tube_id}/clone")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def clone_tube_route(
    tube_id: str,
    payload: Optional[Dict[str, Any]] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Duplicate an existing tube into the next free slot with optional metadata overrides."""
    data = payload or {}
    user_id = current_user.username if current_user else "active_researcher"
    cloned = inventory_service.clone_tube(
        tube_id=tube_id,
        target_slot=data.get("target_slot") or data.get("slot"),
        overrides=data.get("overrides") or data,
        user_id=user_id,
    )
    return {"status": "success", "tube": cloned.to_dict()}


@router.post("/import/csv")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def import_csv_tubes(payload: Dict[str, Any], current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Import tubes from CSV payload into inventory."""
    user_id = current_user.username if current_user else "active_researcher"
    stats = inventory_service.import_tubes_csv(
        csv_text=str(payload["csv_text"]),
        box_id=payload.get("box_id"),
        conflict_policy=str(payload.get("conflict_policy", "upsert")),
        user_id=user_id,
    )
    return {"status": "success", "import_stats": stats}


@router.post("/import/excel")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def import_excel_tubes(payload: Dict[str, Any], current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """Import and upsert tubes, boxes, and sequences from base64-encoded .xlsx workbook bytes."""
    user_id = current_user.username if current_user else "active_researcher"
    raw_b64 = payload.get("content_b64") or payload.get("xlsx_base64")
    if not raw_b64 or not isinstance(raw_b64, str):
        raise ValueError("Payload must include base64-encoded 'content_b64' or 'xlsx_base64'.")
    try:
        xlsx_bytes = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid base64 encoding for Excel upload: {exc}") from exc
    stats = inventory_service.import_tubes_excel_bytes(
        xlsx_bytes=xlsx_bytes,
        conflict_policy=str(payload.get("conflict_policy", "upsert")),
        user_id=user_id,
        auto_register_sequences=bool(payload.get("auto_register_sequences", True)),
        registry_db_path=payload.get("registry_db_path"),
    )
    return {"status": "success", "import_stats": stats}


@router.get("/visual-summary")
def get_visual_inventory_summary(
    q: str = "",
    owner_filter: str = "all",
    low_vol: str = "15.0",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Return facility-wide cold-chain spatial occupancy, alerts, and search matches."""
    summary = inventory_service.get_visual_summary(
        query=q,
        owner_filter=owner_filter,
        low_volume_threshold_ul=float(low_vol),
    )
    return {"status": "success", "summary": summary}


@router.get("/units/{unit_id}/layout")
def get_unit_visual_layout(
    unit_id: str,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Return shelf-ordered rack/box/bottle visual gauges for a cold-chain unit."""
    layout = inventory_service.get_unit_layout(unit_id)
    return {"status": "success", "layout": layout}


@router.post("/tubes/{tube_id}/quick-pipette")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def quick_pipette_tube(
    tube_id: str,
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Atomically deduct pipetted volume with SQLite-persisted undo token."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.quick_pipette(
        tube_id=tube_id,
        volume_ul=float(payload["volume_ul"]),
        increment_freeze_thaw=bool(payload.get("increment_freeze_thaw", True)),
        user_id=user_id,
        note=str(payload.get("note", "")),
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/tubes/{tube_id}/undo-pipette")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def undo_pipette_tube(
    tube_id: str,
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Undo a prior quick-pipette deduction using its server undo token."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.undo_pipette(
        tube_id=tube_id,
        undo_token=str(payload["undo_token"]),
        user_id=user_id,
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/undo")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def undo_last_inventory_mutation(
    payload: Optional[Dict[str, Any]] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Undo the last reversible inventory mutation using AuditService previous_state."""
    user_id = current_user.username if current_user else "active_researcher"
    body = payload or {}
    res = inventory_service.undo_last_mutation(
        tube_id=body.get("tube_id"),
        event_id=body.get("event_id"),
        user_id=user_id,
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.get("/standalone-html")
def export_standalone_visual_html_route(
    theme: str = "minimal-light",
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Stream an offline self-contained HTML5 cold-chain inventory workbench."""
    raw = inventory_service.export_standalone_visual_html(theme=theme)
    return {
        "_binary": True,
        "content": raw,
        "content_type": "text/html; charset=utf-8",
        "filename": "BioLabCalc_Visual_Inventory.html",
    }


@router.post("/tubes/batch")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def batch_upsert_tubes_route(
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """High-throughput batch upsert across 96+ wells with communal duplicate warnings."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.batch_upsert_tubes(items=payload.get("items", []), user_id=user_id)
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/import/tabular")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def import_tabular_tubes_route(
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Import pasted TSV/CSV rows from Excel, IDT, Twist, Addgene, or Quartzy."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.import_tabular_text(
        text=str(payload.get("text") or ""),
        box_id=payload.get("box_id"),
        fmt=str(payload.get("format") or "auto"),
        user_id=user_id,
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/tubes/{tube_id}/restore")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def restore_deleted_tube_route(
    tube_id: str,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Restore a soft-deleted tube within the 30-day Trash window."""
    user_id = current_user.username if current_user else "active_researcher"
    tube = inventory_service.restore_tube(tube_id=tube_id, user_id=user_id)
    return {"status": "success", "tube": tube.to_dict()}


@router.post("/boxes/{box_id}/relocate")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def relocate_box_route(
    box_id: str,
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Bulk-relocate a freezer box to another rack/shelf."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.relocate_box(
        box_id=box_id,
        target_rack_id=str(payload["target_rack_id"]),
        user_id=user_id,
        reason=str(payload.get("reason") or ""),
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/units/{unit_id}/defrost-transfer")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def defrost_transfer_unit_route(
    unit_id: str,
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Temporarily transfer all boxes in a freezer unit to backup storage (or restore)."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.defrost_transfer_unit(
        source_unit_id=unit_id,
        backup_unit_id=str(payload["backup_unit_id"]),
        mode=str(payload.get("mode") or "transfer"),
        user_id=user_id,
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.get("/audit-log")
def get_inventory_audit_log_route(
    limit: str = "100",
    tube_id: Optional[str] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Retrieve SQLite-persisted immutable inventory audit trail entries."""
    events = inventory_service.get_inventory_audit_log(limit=int(limit), tube_id=tube_id)
    return {"status": "success", "count": len(events), "events": events}


@router.get("/export/csv")
def export_safe_csv_route(
    box_id: Optional[str] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Export formula-injection-neutralized inventory CSV."""
    csv_text = inventory_service.export_safe_csv(box_id=box_id)
    return {
        "_binary": True,
        "content": csv_text.encode("utf-8"),
        "content_type": "text/csv; charset=utf-8",
        "filename": "BioLabCalc_Inventory_Safe.csv",
    }


@router.get("/visual/analytics")
@router.get("/analytics")
def get_visual_analytics_route(
    theme: str = "minimal-light",
    tube_id: Optional[str] = None,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Return quantitative cold-chain analytics and zero-dependency SVG charts."""
    analytics = inventory_service.get_visual_analytics(theme=theme, tube_id=tube_id)
    return {"status": "success", "analytics": analytics}


@router.get("/profiles")
def get_lab_profiles_route(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
    """List built-in discipline presets and the active SQLite-persisted lab profile."""
    state = inventory_service.get_profiles_state()
    out: Dict[str, Any] = {"status": "success"}
    out.update(state)
    return out


@router.put("/profiles/active")
@auth_service.require_permission(PERM_INVENTORY_PLACE)
def set_active_lab_profile_route(
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Switch active multi-discipline lab profile in SQLite."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.set_active_profile(profile_id=str(payload["profile_id"]), user_id=user_id)
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out


@router.post("/tubes/{tube_id}/deduct-from-calc")
@auth_service.require_permission(PERM_INVENTORY_MOVE)
def deduct_from_calc_route(
    tube_id: str,
    payload: Dict[str, Any],
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """Check stock sufficiency for a BioLabCalc calculator run and deduct used volume."""
    user_id = current_user.username if current_user else "active_researcher"
    res = inventory_service.deduct_from_calculator(
        tube_id=tube_id,
        required_ul=float(payload["required_ul"]),
        reagent_query=str(payload.get("reagent_query") or ""),
        user_id=user_id,
    )
    out: Dict[str, Any] = {"status": "success"}
    out.update(res)
    return out
