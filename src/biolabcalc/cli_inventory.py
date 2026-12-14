"""Modular CLI subcommands for Tube/Reagent Freezer Inventory and Offline Lab Registry."""

from __future__ import annotations

import argparse
import csv
import dataclasses
import difflib
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .inventory_interop import (
    export_inventory_profile,
    export_to_fasta,
    format_bench_card,
    import_from_fasta,
    import_from_genbank,
    import_inventory_profile,
)
from .tube_usability import (
    append_audit_event,
    calculate_dilution_from_tube,
    create_inventory_snapshot,
    export_cryo_labels_csv,
    export_cryo_labels_svg,
    load_last_session,
    read_audit_log,
    rollback_last_snapshot,
    save_last_session,
    write_starter_box_manifest,
)
from .lab_search import search_lab_inventory
from .lab_users import (
    LabUser,
    get_active_user,
    list_users,
    mark_user_left_lab,
    normalize_user_id,
    set_active_user,
)
from .resource_registry import (
    LabResourceEntry,
    LabResourceRegistry,
    ProteinEntry,
    ReagentComponent,
    SequenceEntry,
    parse_aliases,
)
from .tube_inventory import (
    DEFAULT_FREEZER_NAME,
    FreezerBoxSpec,
    TubeInventory,
    TubeRecord,
    _atomic_write_text,
    enrich_from_registry,
)
from .units import UnitParser

DEFAULT_INVENTORY_PATH = os.path.join(".biolabcalc_data", "tube_inventory.json")


def _dump_json(obj: Any, compact: bool = False) -> None:
    """Serialize payload as JSON to stdout."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        data = dataclasses.asdict(obj)
    elif hasattr(obj, "to_dict"):
        data = obj.to_dict()
    else:
        data = obj
    indent = None if compact else 2
    print(json.dumps(data, indent=indent, default=str))


def _header(title: str, args: argparse.Namespace) -> None:
    """Print section banner unless --quiet or --json is active."""
    if getattr(args, "quiet", False) or getattr(args, "json", False):
        return
    bar = "=" * max(44, len(title) + 8)
    print(bar)
    print(f"  {title}")
    print(bar)


def _die(message: str, exit_code: int = 1) -> None:
    """Print error message to stderr and exit."""
    print(f"Error: {message}", file=sys.stderr)
    sys.exit(exit_code)


def _parse_kv_fields(raw_fields: Optional[Sequence[str]]) -> Dict[str, Any]:
    """Parse repeatable --field KEY=VALUE flags into a dictionary."""
    out: Dict[str, Any] = {}
    for item in raw_fields or ():
        if "=" not in item:
            _die(f"Invalid --field specification {item!r}; expected KEY=VALUE")
        k, v = item.split("=", 1)
        key = k.strip()
        if not key:
            _die(f"Empty key in --field specification {item!r}")
        out[key] = v.strip()
    return out


def _parse_bool_flag(raw: Optional[str]) -> Optional[bool]:
    """Parse optional boolean string like 'yes'/'no'/'true'/'false'."""
    if raw is None:
        return None
    val = str(raw).strip().lower()
    if val in ("1", "true", "yes", "y", "pass", "passed", "verified"):
        return True
    if val in ("0", "false", "no", "n", "fail", "failed"):
        return False
    _die(f"Invalid boolean flag value {raw!r}; expected Yes/No or true/false")
    return None


def _parse_component_spec(raw: str) -> ReagentComponent:
    """Parse 'name:conc:unit[:mw[:notes]]' into ReagentComponent."""
    parts = [p.strip() for p in raw.split(":")]
    if len(parts) < 3 or not parts[0]:
        _die(f"Invalid --component specification {raw!r}; expected 'name:conc:unit[:mw[:notes]]'")
    comp_name = parts[0]
    try:
        conc_val: Optional[float] = float(parts[1]) if parts[1] else None
    except ValueError:
        _die(f"Invalid concentration in --component {raw!r}")
        conc_val = None
    conc_unit = parts[2] or None
    mw_da: Optional[float] = None
    if len(parts) >= 4 and parts[3]:
        try:
            mw_da = float(parts[3])
        except ValueError:
            _die(f"Invalid MW (Da) in --component {raw!r}")
    notes = ":".join(parts[4:]).strip() if len(parts) >= 5 else None
    return ReagentComponent(
        component_name=comp_name,
        conc_value=conc_val,
        conc_unit=conc_unit,
        mw_da=mw_da,
        notes=notes or None,
    )


def _normalize_conflict_policy(raw: str) -> str:
    """Map CLI conflict option ('overwrite' alias -> 'upsert') to core policy."""
    val = (raw or "skip").strip().lower()
    if val == "overwrite":
        return "upsert"
    if val in ("skip", "upsert", "error"):
        return val
    _die(f"Unsupported conflict policy {raw!r}")
    return "skip"


def _is_dry_run(args: argparse.Namespace) -> bool:
    """Return True when --dry-run is active on CLI arguments."""
    return bool(getattr(args, "dry_run", False))


def _assert_writable(args: argparse.Namespace, action_label: str) -> None:
    """Block mutating CLI operations when --read-only is active."""
    if getattr(args, "read_only", False):
        _die(f"Read-only mode active: '{action_label}' is not permitted without write access.")


def _resolve_audit_log_path(
    args: argparse.Namespace,
    inv_path: Optional[str] = None,
    seq_store_path: Optional[str] = None,
) -> Optional[str]:
    """Resolve audit log path, isolating custom inventory/seq dirs when BIOLABCALC_AUDIT_LOG is unset."""
    explicit = getattr(args, "audit_log", None)
    if explicit:
        return str(explicit)
    if os.environ.get("BIOLABCALC_AUDIT_LOG"):
        return None
    if inv_path and os.path.abspath(inv_path) != os.path.abspath(DEFAULT_INVENTORY_PATH):
        return os.path.join(os.path.dirname(os.path.abspath(inv_path)), "inventory_audit.jsonl")
    if seq_store_path:
        return os.path.join(os.path.dirname(os.path.abspath(seq_store_path)), "inventory_audit.jsonl")
    return None


def _parse_volume_arg(raw_val: Any, explicit_unit: Optional[str] = None, allow_none: bool = False) -> Tuple[Optional[float], str]:
    """Parse numeric or unit-suffixed volume strings (e.g. '100 uL', '0.5 mL', '50 nL')."""
    if raw_val is None or str(raw_val).strip() == "":
        if allow_none:
            return None, (explicit_unit or "uL")
        _die("Volume value is required.")
    raw_s = str(raw_val).strip()
    detected = UnitParser.extract_unit_label(raw_s, default_unit="")
    unit_src = detected or (explicit_unit or "uL")
    unit_low = unit_src.strip().lower()
    if unit_low not in UnitParser.VOLUME_FACTORS:
        _die(f"Unknown volume unit {unit_src!r}; expected nL, uL, mL, or L.")
    try:
        vol_ul = UnitParser.parse_volume(raw_s if detected else f"{raw_s} {unit_src}", target_unit="ul")
    except ValueError as exc:
        _die(str(exc))
        return None, "uL"
    canonical_map = {"nl": ("uL", 1.0), "ul": ("uL", 1.0), "µl": ("uL", 1.0), "ml": ("mL", 1e-3), "l": ("L", 1e-6)}
    canon_unit, scale = canonical_map.get(unit_low, ("uL", 1.0))
    return round(vol_ul * scale, 6), canon_unit


def _resolve_inventory_path(args: argparse.Namespace) -> str:
    """Return configured inventory JSON path or repository default."""
    custom = getattr(args, "inventory", None)
    return str(custom) if custom else DEFAULT_INVENTORY_PATH


def _load_inventory(inv_path: str) -> TubeInventory:
    """Load TubeInventory from JSON if present, else return empty inventory."""
    if not inv_path or "\n" in inv_path or len(inv_path) >= 255:
        _die(f"Invalid inventory path {inv_path!r}")
    p = Path(inv_path)
    try:
        if p.is_file():
            return TubeInventory.from_json(str(p))
    except OSError as exc:
        _die(f"Failed to read inventory {inv_path!r}: {exc}")
    except (ValueError, json.JSONDecodeError) as exc:
        _die(f"Corrupt inventory JSON at {inv_path!r}: {exc}")
    return TubeInventory()


def _save_inventory(inv: TubeInventory, inv_path: str) -> str:
    """Persist TubeInventory atomically to JSON."""
    return inv.to_json(inv_path)


def _resolve_box_by_ref(inv: TubeInventory, box_ref: str) -> Optional[FreezerBoxSpec]:
    """Find a FreezerBoxSpec by box_id or box_label (case-insensitive label fallback)."""
    by_id = inv.get_box(box_ref)
    if by_id is not None:
        return by_id
    target = (box_ref or "").strip().lower()
    for b in inv.boxes:
        if b.box_label.lower() == target or b.box_id.lower() == target:
            return b
    return None


def _next_available_slots(
    inv: TubeInventory,
    box_spec: FreezerBoxSpec,
    count: int,
    start_slot: Optional[str] = None,
) -> List[str]:
    """Pick up to `count` empty slots in `box_spec`, optionally starting at `start_slot`."""
    all_slots = list(box_spec.iter_slots())
    if not all_slots:
        _die(f"Box '{box_spec.box_label}' has no fixed grid slots")
    occupied = {
        t.slot.upper()
        for t in inv.tubes
        if t.box_id == box_spec.box_id and t.slot
    }
    start_idx = 0
    if start_slot:
        upper_start = start_slot.strip().upper()
        if upper_start not in all_slots:
            _die(f"Slot '{start_slot}' is outside {box_spec.rows}x{box_spec.cols} bounds of box '{box_spec.box_label}'")
        start_idx = all_slots.index(upper_start)
    ordered = all_slots[start_idx:] + all_slots[:start_idx]
    free = [s for s in ordered if s not in occupied]
    if len(free) < count:
        _die(
            f"Box '{box_spec.box_label}' only has {len(free)} free slot(s); requested {count}"
        )
    return free[:count]


def _tube_json_dict(tube: TubeRecord) -> Dict[str, Any]:
    """Serialize TubeRecord with computed molar, nanomole, concentration, and buffer metrics."""
    d = tube.to_dict()
    for key, val in (
        ("effective_mw_da", tube.effective_mw_da),
        ("estimated_conc_ng_ul", tube.estimated_conc_ng_ul),
        ("estimated_molarity_um", tube.estimated_molarity_um),
        ("total_amount_ng", tube.total_amount_ng),
        ("total_amount_ug", tube.total_amount_ug),
        ("total_amount_pmol", tube.total_amount_pmol),
        ("total_amount_nmol", tube.total_amount_nmol),
        ("working_volume_1x_ml", tube.working_volume_1x_ml),
        ("loading_buffer_add_per_10ul_sample_ul", tube.loading_buffer_add_per_10ul_sample_ul),
    ):
        if val is not None:
            d[key] = val
    return d


def _csv_cell(val: Any) -> str:
    """Neutralize spreadsheet formula characters before writing CSV."""
    if val is None:
        return ""
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


# ---------------------------------------------------------------------------
# `biolabcalc tube ...` Handlers
# ---------------------------------------------------------------------------


def _handle_tube_new_box_sheet(args: argparse.Namespace) -> None:
    try:
        from .excel_extension import generate_box_logging_sheet
    except ImportError as exc:
        _die(f"openpyxl is required to generate Excel box sheets: {exc}")

    spec = FreezerBoxSpec.from_slot_count(
        box_label=args.box_label,
        freezer_name=args.freezer,
        slots=args.slots,
        color_tag=args.box_color,
        box_id=args.box_id,
        rack_or_shelf=args.rack,
        storage_temp=args.storage_temp,
        tube_type=args.tube_type,
        description=args.description,
        box_type=getattr(args, "box_type", None),
    )
    out_path = generate_box_logging_sheet(
        output_path=args.output,
        box_spec=spec,
        include_sequence_column=not args.no_sequence_col,
        registry_db_path=args.db,
    )
    payload = {
        "status": "success",
        "output_path": out_path,
        "box": spec.to_dict(),
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Freezer Box Excel Sheet Generated", args)
    cap = spec.rows * spec.cols
    print(f"Box     : {spec.box_label} ({spec.box_id}) | {spec.rows}x{spec.cols} ({cap} slots) | color={spec.color_tag}")
    print(f"Freezer : {spec.freezer_name} ({spec.storage_temp})")
    print(f"Saved   : {out_path}")


def _handle_tube_new_reagents_sheet(args: argparse.Namespace) -> None:
    try:
        from .excel_extension import generate_general_reagents_sheet
    except ImportError as exc:
        _die(f"openpyxl is required to generate General Reagents Excel sheet: {exc}")

    reg = LabResourceRegistry(args.db)
    reg.init_db()
    if not args.no_seed_acronyms:
        reg.seed_common_reagents(overwrite=False)

    out_path = generate_general_reagents_sheet(
        output_path=args.output,
        folder_label=args.folder_label,
        rows=args.rows,
        registry_db_path=reg.db_path,
    )
    payload = {
        "status": "success",
        "output_path": out_path,
        "folder_label": args.folder_label,
        "registry_db": reg.db_path,
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("General Reagents & Buffers Sheet Generated", args)
    print(f"Folder Label : {args.folder_label}")
    print(f"Registry DB  : {reg.db_path}")
    print(f"Saved        : {out_path}")


def _handle_tube_mass_box_sheets(args: argparse.Namespace) -> None:
    try:
        from .excel_extension import generate_mass_box_logging_sheets
    except ImportError as exc:
        _die(f"openpyxl is required to mass-generate Excel sheets: {exc}")

    colors: Sequence[str] = (
        [c.strip() for c in args.colors.split(",") if c.strip()]
        if args.colors
        else ["blue", "green", "red", "yellow", "purple", "orange", "teal", "gray"]
    )
    box_specs: List[FreezerBoxSpec] = []
    for i in range(args.count):
        num = args.start_index + i
        color = colors[i % len(colors)]
        label = f"{args.prefix}-{num:02d}"
        box_specs.append(
            FreezerBoxSpec.from_slot_count(
                box_label=label,
                freezer_name=args.freezer,
                slots=args.slots,
                color_tag=color,
                storage_temp=args.storage_temp,
                box_type=getattr(args, "box_type", None),
            )
        )

    summary = generate_mass_box_logging_sheets(
        box_specs=box_specs,
        output_dir=args.output,
        mode=args.layout,
        include_sequence_column=not args.no_sequence_col,
        include_general_reagents_folder=args.include_reagents_folder,
        registry_db_path=args.db,
    )
    summary["box_count"] = len(box_specs)
    if args.json:
        _dump_json(summary, compact=args.compact)
        return
    _header("Mass Freezer Box Sheets Generated", args)
    print(f"Layout  : {summary.get('mode')}")
    print(f"Boxes   : {summary.get('box_count')}")
    if summary.get("master_index_path"):
        print(f"Master  : {summary['master_index_path']}")
    if summary.get("general_reagents_path"):
        print(f"Reagents: {summary['general_reagents_path']}")
    if summary.get("combined_path"):
        print(f"Combined: {summary['combined_path']}")
    else:
        print(f"Out Dir : {summary.get('output_dir', args.output)}")


def _handle_tube_add(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube add")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    reg: Optional[LabResourceRegistry] = LabResourceRegistry(args.db)
    if not dry_run or os.path.isfile(reg.db_path):
        reg.init_db()
    else:
        reg = None

    custom_fields = _parse_kv_fields(args.field)
    active_u = get_active_user(db_path=args.db) if (not dry_run or os.path.isfile(args.db or "")) else None
    eff_maker = getattr(args, "maker", None) or getattr(args, "owner", None) or (active_u.user_id if active_u else None)
    eff_owner = getattr(args, "owner", None) or eff_maker
    comm_flag = getattr(args, "communal", None)
    if comm_flag is None and active_u is not None and active_u.default_communal:
        comm_flag = True

    box_ref = args.box_id or args.box_label
    box_spec = _resolve_box_by_ref(inv, box_ref)
    created_box = False
    if box_spec is None:
        allow_create = bool(getattr(args, "create_box", False))
        if not allow_create and sys.stdin.isatty() and not getattr(args, "json", False):
            ans = input(f"Box '{box_ref}' does not exist. Create new {args.slots}-slot box? [y/N]: ").strip().lower()
            allow_create = ans in ("y", "yes")
        if not allow_create:
            candidates = list(dict.fromkeys([b.box_label for b in inv.boxes] + [b.box_id for b in inv.boxes]))
            matches = difflib.get_close_matches(box_ref or "", candidates, n=3, cutoff=0.4)
            suggest = f" Did you mean: {', '.join(matches)}?" if matches else ""
            _die(f"Box '{box_ref}' does not exist.{suggest} Pass --create-box to create a new box.")
            return
        box_spec = FreezerBoxSpec.from_slot_count(
            box_label=args.box_label,
            freezer_name=args.freezer,
            slots=args.slots,
            color_tag=args.box_color,
            box_id=args.box_id,
            storage_temp=getattr(args, "storage_temp", None),
            box_type=getattr(args, "box_type", None),
            default_maker_id=eff_maker,
            default_owner_id=eff_owner,
            default_communal=bool(comm_flag) if comm_flag is not None else False,
        )
        inv = inv.add_box(box_spec)
        created_box = True

    parsed_vol, parsed_vol_unit = _parse_volume_arg(args.volume_ul, explicit_unit=args.volume_unit, allow_none=True)
    raw_conc = getattr(args, "conc_value", None)
    parsed_conc_val = raw_conc
    parsed_conc_unit = args.conc_unit
    if raw_conc is not None and str(raw_conc).strip() != "":
        conc_str = str(raw_conc).strip()
        conc_lbl = UnitParser.extract_unit_label(conc_str, default_unit="")
        if conc_lbl:
            parsed_conc_unit = parsed_conc_unit or conc_lbl
            num_part = conc_str[: len(conc_str) - len(conc_lbl)].strip()
            try:
                parsed_conc_val = float(num_part)
            except ValueError:
                parsed_conc_val = UnitParser.parse_unit_quantity(conc_str, default_unit=parsed_conc_unit, category="conc")
        else:
            try:
                parsed_conc_val = float(conc_str)
            except ValueError as exc:
                _die(f"Invalid concentration {raw_conc!r}: {exc}")

    raw_dict: Dict[str, Any] = {
        "sample_name": args.name,
        "alt_names": parse_aliases(args.alt_names) if args.alt_names else [],
        "sample_type": args.sample_type,
        "protein_type": args.protein_type,
        "cycle_number": args.cycle_number,
        "sequence": args.sequence,
        "volume": parsed_vol,
        "volume_unit": parsed_vol_unit,
        "concentration_value": parsed_conc_val,
        "concentration_unit": parsed_conc_unit,
        "composition_summary": args.composition,
        "prep_scale": args.prep_scale,
        "is_purified_single_band": _parse_bool_flag(args.single_band),
        "ph": args.ph,
        "ph_temp_c": args.ph_temp,
        "vendor": args.vendor,
        "reference_number": args.ref_id,
        "freezer_location": box_spec.freezer_name,
        "rack_or_shelf": box_spec.rack_or_shelf,
        "box_id": box_spec.box_id,
        "box_label": box_spec.box_label,
        "box_color": box_spec.color_tag,
        "slot": args.slot,
        "date_made": args.date_made,
        "expiration_date": args.expires,
        "contents": args.contents,
        "maker_id": eff_maker,
        "owner_id": eff_owner,
        "is_communal": comm_flag,
        "custom_fields": custom_fields,
    }
    base_tube = TubeRecord.from_dict(raw_dict)
    if reg is not None:
        base_tube = enrich_from_registry(base_tube, reg)

    aliquots = max(1, int(args.aliquots))
    if aliquots == 1:
        chosen_slot = args.slot
        if not chosen_slot:
            chosen_slot = _next_available_slots(inv, box_spec, 1)[0]
        elif chosen_slot.upper() not in box_spec.iter_slots():
            _die(f"Slot '{chosen_slot}' is invalid for box '{box_spec.box_label}' ({box_spec.rows}x{box_spec.cols})")
        from dataclasses import replace as dc_replace
        placed = dc_replace(base_tube, slot=chosen_slot.upper())
        inv = inv.add_tube(placed)
        added_tubes = [placed]
    else:
        slots = _next_available_slots(inv, box_spec, aliquots, start_slot=args.slot)
        inv = inv.place_aliquots(base_tube, box_spec.box_id, slots)
        added_tubes = [t for t in inv.tubes if t.box_id == box_spec.box_id and t.slot in slots]

    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "added_count": len(added_tubes),
            "tubes": [_tube_json_dict(t) for t in added_tubes],
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Tube / Reagent Add (No Changes Written)", args)
        for t in added_tubes:
            print(f"  [DRY-RUN] {t.tube_id}: {t.sample_name} @ {t.box_label}:{t.slot}")
        return

    saved_path = _save_inventory(inv, inv_path)
    append_audit_event(
        action="add_tube",
        tube_id=added_tubes[0].tube_id if added_tubes else None,
        sample_name=added_tubes[0].sample_name if added_tubes else args.name,
        delta_volume_ul=sum((t.volume_ul or 0.0) for t in added_tubes),
        details={
            "tube_ids": [t.tube_id for t in added_tubes],
            "created_box_id": box_spec.box_id if created_box else None,
            "inventory_path": os.path.abspath(inv_path),
        },
        actor=eff_maker,
        audit_path=_resolve_audit_log_path(args, inv_path),
        db_path=getattr(args, "db", None),
    )
    payload = {
        "status": "success",
        "inventory_path": saved_path,
        "added_count": len(added_tubes),
        "tubes": [_tube_json_dict(t) for t in added_tubes],
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Tube / Reagent Logged", args)
    for t in added_tubes:
        conc_str = f"{t.concentration_value} {t.concentration_unit}" if t.concentration_value is not None else "n/a"
        vol_str = f"{t.volume_ul} {t.volume_unit}" if t.volume_ul is not None else "n/a"
        extra = []
        if t.cycle_number:
            extra.append(f"Cycle={t.cycle_number}")
        if t.working_volume_1x_ml is not None:
            extra.append(f"1X_WorkVol={t.working_volume_1x_ml}mL")
        if t.loading_buffer_add_per_10ul_sample_ul is not None:
            extra.append(f"AddPer10uL={t.loading_buffer_add_per_10ul_sample_ul}uL")
        suffix = f" | {' '.join(extra)}" if extra else ""
        print(f"  [{t.tube_id}] {t.sample_name} @ {t.box_label}:{t.slot} | Vol={vol_str} | Conc={conc_str}{suffix}")
    print(f"Saved: {saved_path}")


def _handle_tube_list_or_search(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    reg: Optional[LabResourceRegistry] = None
    db_arg = getattr(args, "db", None)
    eff_query = getattr(args, "query_flag", None)
    if eff_query is None:
        eff_query = getattr(args, "query_pos", None) or getattr(args, "query", "") or ""
    if db_arg or eff_query or getattr(args, "seq_query", None):
        reg = LabResourceRegistry(db_arg)
        if os.path.isfile(reg.db_path):
            reg.init_db()
        elif not db_arg:
            reg = None
    matched = inv.filter_tubes(
        query=eff_query,
        sample_type=getattr(args, "sample_type", None),
        protein_type=getattr(args, "protein_type", None),
        cycle_number=getattr(args, "cycle", None),
        box_label=getattr(args, "box_label", None),
        freezer_location=getattr(args, "freezer", None),
        status=getattr(args, "status", None),
        sequence_query=getattr(args, "seq_query", None),
        registry=reg,
    )
    payload = {
        "status": "success",
        "count": len(matched),
        "tubes": [_tube_json_dict(t) for t in matched],
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header(f"Tube Inventory ({len(matched)} match{'es' if len(matched) != 1 else ''})", args)
    if not matched:
        print("  (no tubes matched)")
        return
    for t in matched:
        loc = f"{t.freezer_location} / {t.box_label}:{t.slot or '-'}"
        vol = f"{t.volume_ul} {t.volume_unit}" if t.volume_ul is not None else "-"
        cyc = f" [{t.cycle_number}]" if t.cycle_number else ""
        aliases = f" (aka {', '.join(t.alt_names)})" if t.alt_names else ""
        print(f"  {t.tube_id:22s} | {t.sample_name}{aliases}{cyc} | {loc} | Vol={vol} | {t.status}")


def _handle_tube_consume(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube consume")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    target = inv.get_tube(args.tube_id)
    if target is None:
        _die(f"Tube '{args.tube_id}' not found in {inv_path}")
        return
    raw_amt = str(args.amount).strip()
    detected_unit = UnitParser.extract_unit_label(raw_amt, default_unit="")
    unit = (detected_unit or args.unit or target.volume_unit or "uL").strip()
    unit_low = unit.lower()
    if unit_low not in UnitParser.VOLUME_FACTORS:
        _die(f"Unknown volume unit {unit!r}. Expected nL, uL, mL, or L.")
        return
    try:
        amount_ul = UnitParser.parse_volume(raw_amt if detected_unit else f"{raw_amt} {unit}", target_unit="ul")
    except ValueError as exc:
        _die(str(exc))
        return

    prev_state = {
        "volume_ul": target.volume_ul,
        "freeze_thaw_cycles": target.freeze_thaw_cycles,
        "status": target.status,
    }
    try:
        inv = inv.consume_volume(
            args.tube_id,
            amount_ul,
            increment_freeze_thaw=not args.no_freeze_thaw,
        )
    except (KeyError, ValueError) as exc:
        _die(str(exc))
        return

    updated = inv.get_tube(args.tube_id)
    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "consumed_ul": amount_ul,
            "tube": updated.to_dict() if updated else None,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Tube Consume (No Changes Written)", args)
        if updated:
            print(f"  [DRY-RUN] {updated.tube_id}: -> Remaining={updated.volume_ul} {updated.volume_unit} | F/T={updated.freeze_thaw_cycles}")
        return

    saved_path = _save_inventory(inv, inv_path)
    append_audit_event(
        action="consume_volume",
        tube_id=args.tube_id,
        sample_name=target.sample_name,
        delta_volume_ul=-amount_ul,
        details={"previous_state": prev_state, "inventory_path": os.path.abspath(inv_path)},
        audit_path=_resolve_audit_log_path(args, inv_path),
        db_path=getattr(args, "db", None),
    )
    payload = {
        "status": "success",
        "inventory_path": saved_path,
        "tube": updated.to_dict() if updated else None,
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Tube Volume Consumed", args)
    if updated:
        print(f"  {updated.tube_id}: {updated.sample_name} -> Remaining={updated.volume_ul} {updated.volume_unit} | F/T={updated.freeze_thaw_cycles} | Status={updated.status}")


def _handle_tube_move(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube move")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    target = inv.get_tube(args.tube_id)
    if target is None:
        _die(f"Tube '{args.tube_id}' not found in {inv_path}")
        return

    prev_state = {
        "box_id": target.box_id,
        "box_label": target.box_label,
        "freezer_location": target.freezer_location,
        "slot": target.slot,
    }
    box_ref = args.to_box or target.box_id
    dest_box = _resolve_box_by_ref(inv, box_ref)
    target_box_id = dest_box.box_id if dest_box else box_ref
    try:
        inv = inv.move_tube(args.tube_id, target_box_id, args.to_slot.upper(), target_freezer=args.to_freezer)
    except (KeyError, ValueError) as exc:
        _die(str(exc))
        return

    updated = inv.get_tube(args.tube_id)
    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "tube": updated.to_dict() if updated else None,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Tube Move (No Changes Written)", args)
        if updated:
            print(f"  [DRY-RUN] {updated.tube_id}: -> {updated.freezer_location} / {updated.box_label}:{updated.slot}")
        return

    saved_path = _save_inventory(inv, inv_path)
    append_audit_event(
        action="move_tube",
        tube_id=args.tube_id,
        sample_name=target.sample_name,
        details={"previous_state": prev_state, "inventory_path": os.path.abspath(inv_path)},
        audit_path=_resolve_audit_log_path(args, inv_path),
        db_path=getattr(args, "db", None),
    )
    payload = {
        "status": "success",
        "inventory_path": saved_path,
        "tube": updated.to_dict() if updated else None,
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Tube Relocated", args)
    if updated:
        print(f"  {updated.tube_id}: {updated.sample_name} -> {updated.freezer_location} / {updated.box_label}:{updated.slot}")


def _handle_tube_export_excel(args: argparse.Namespace) -> None:
    try:
        from .excel_extension import export_tube_inventory_to_excel
    except ImportError as exc:
        _die(f"openpyxl is required to export Excel inventory: {exc}")

    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    out_path = export_tube_inventory_to_excel(
        inv,
        output_path=args.output,
        registry_db_path=args.db,
    )
    payload = {
        "status": "success",
        "output_path": out_path,
        "box_count": len(inv.boxes),
        "tube_count": len(inv.tubes),
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Tube Inventory Exported to Excel", args)
    print(f"Boxes : {len(inv.boxes)} | Tubes: {len(inv.tubes)}")
    print(f"Saved : {out_path}")


def _handle_tube_box_map(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    box = _resolve_box_by_ref(inv, args.box_ref)
    if box is None:
        _die(f"Box '{args.box_ref}' not found in {inv_path}")

    grid: Dict[str, Optional[TubeRecord]] = {s: None for s in box.iter_slots()}
    for t in inv.tubes:
        if t.box_id == box.box_id and t.slot:
            grid[t.slot.upper()] = t
    occupied_count = sum(1 for v in grid.values() if v is not None)
    cap = box.rows * box.cols
    if args.json:
        _dump_json(
            {
                "status": "success",
                "box": box.to_dict(),
                "occupied": occupied_count,
                "capacity": cap,
                "slots": {k: (_tube_json_dict(v) if v else None) for k, v in grid.items()},
            },
            compact=args.compact,
        )
        return

    _header(f"Box Map: {box.box_label} ({box.box_id}) | {box.freezer_name}", args)
    print(f"Occupancy: {occupied_count}/{cap} ({box.rows}x{box.cols}, color={box.color_tag})\n")
    col_hdr = "    " + " ".join(f"{c:>10d}" for c in range(1, box.cols + 1))
    print(col_hdr)
    for r in range(box.rows):
        row_letter = chr(ord("A") + r)
        cells: List[str] = []
        for c in range(1, box.cols + 1):
            slot = f"{row_letter}{c}"
            t = grid.get(slot)
            if t is None:
                cells.append(f"{'.':>10s}")
            else:
                label = t.sample_name[:10]
                cells.append(f"{label:>10s}")
        print(f" {row_letter}  " + " ".join(cells))


def _sync_excel_files_to_eln_db(
    file_paths: Sequence[str],
    policy: str,
    auto_register_seqs: bool,
    registry_db_path: Optional[str],
    eln_db_path: Optional[str],
) -> Dict[str, int]:
    """Push updated .xlsx sheets directly into the persistent ELN SQLite store."""
    from .eln.services.inventory_service import InventoryService
    from .eln.storage.sqlite_store import SQLiteStore

    target_db = eln_db_path or os.path.expanduser("~/.biolabcalc/eln_store.sqlite")
    store = SQLiteStore(db_path=target_db)
    totals = {"inserted": 0, "updated": 0, "skipped": 0, "boxes_created": 0}
    try:
        svc = InventoryService(store=store)
        for fp in file_paths:
            with open(fp, "rb") as fh:
                res = svc.import_tubes_excel_bytes(
                    fh.read(),
                    conflict_policy=policy,
                    auto_register_sequences=auto_register_seqs,
                    registry_db_path=registry_db_path,
                )
            for key in totals:
                totals[key] += int(res.get(key, 0) or 0)
    finally:
        store.close()
    return totals


def _handle_tube_import_excel(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube import-excel")
    dry_run = _is_dry_run(args)
    try:
        from .excel_extension import _auto_register_tube_sequences, parse_excel_inventory
    except ImportError as exc:
        _die(f"openpyxl is required to import Excel workbooks: {exc}")
        return

    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    pre_inv = inv
    policy = _normalize_conflict_policy(args.conflict)
    parsed = parse_excel_inventory(args.input, registry_db_path=args.db)
    for box_spec in parsed["boxes"]:
        inv = inv.add_box(box_spec)
    tubes = parsed["tubes"]
    inv, stats = inv.merge_tubes(tubes, conflict_policy=policy)

    if dry_run:
        payload: Dict[str, Any] = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "boxes_synced": len(parsed["boxes"]),
            "imported_rows": len(tubes),
            "merge_stats": stats,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Excel Import (No Changes Written)", args)
        print(f"Parsed : {len(tubes)} tube(s), {len(parsed['boxes'])} box(es) from {args.input}")
        print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
        return

    create_inventory_snapshot(pre_inv, reason="import_excel", snapshot_dir=getattr(args, "snapshot_dir", None))
    registered_sequences = 0
    if args.auto_register_seqs:
        reg = LabResourceRegistry(args.db)
        reg.init_db()
        registered_sequences = _auto_register_tube_sequences(reg, tubes)

    saved_path = _save_inventory(inv, inv_path)
    eln_stats: Optional[Dict[str, int]] = None
    if getattr(args, "sync_eln", False) or getattr(args, "eln_db", None):
        eln_stats = _sync_excel_files_to_eln_db(
            [args.input],
            policy=policy,
            auto_register_seqs=bool(args.auto_register_seqs),
            registry_db_path=args.db,
            eln_db_path=getattr(args, "eln_db", None),
        )

    payload: Dict[str, Any] = {
        "status": "success",
        "inventory_path": saved_path,
        "boxes_synced": len(parsed["boxes"]),
        "imported_rows": len(tubes),
        "merge_stats": stats,
        "registered_sequences": registered_sequences,
    }
    if eln_stats is not None:
        payload["eln_sync_stats"] = eln_stats
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Excel Tubes Imported", args)
    print(f"Parsed : {len(tubes)} tube(s), {len(parsed['boxes'])} box(es) from {args.input}")
    print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
    if eln_stats is not None:
        print(f"ELN DB : inserted={eln_stats['inserted']} updated={eln_stats['updated']} skipped={eln_stats['skipped']}")
    print(f"Saved  : {saved_path}")


def _handle_tube_import_dir(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube import-dir")
    dry_run = _is_dry_run(args)
    try:
        from .excel_extension import batch_import_directory_of_excel_sheets
    except ImportError as exc:
        _die(f"openpyxl is required to import Excel directories: {exc}")
        return

    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    policy = _normalize_conflict_policy(args.conflict)
    res = batch_import_directory_of_excel_sheets(
        directory_path=args.input,
        existing_inventory=inv,
        conflict_policy=policy,
        auto_register_sequences=False if dry_run else args.auto_register_seqs,
        registry_db_path=args.db,
    )
    new_inv: TubeInventory = res["inventory"]
    file_count = len(res["files_imported"])
    tube_count = int(res.get("tubes_imported", 0))
    if dry_run:
        payload: Dict[str, Any] = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "files_imported": res["files_imported"],
            "file_count": file_count,
            "tube_count": tube_count,
            "stats": res["stats"],
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Directory Batch Excel Import (No Changes Written)", args)
        print(f"Files  : {file_count} workbook(s) scanned")
        print(f"Tubes  : {tube_count} parsed | inserted={res['stats']['inserted']} updated={res['stats']['updated']} skipped={res['stats']['skipped']}")
        return

    create_inventory_snapshot(inv, reason="import_dir", snapshot_dir=getattr(args, "snapshot_dir", None))
    saved_path = _save_inventory(new_inv, inv_path)
    eln_stats: Optional[Dict[str, int]] = None
    if (getattr(args, "sync_eln", False) or getattr(args, "eln_db", None)) and res["files_imported"]:
        eln_stats = _sync_excel_files_to_eln_db(
            res["files_imported"],
            policy=policy,
            auto_register_seqs=bool(args.auto_register_seqs),
            registry_db_path=args.db,
            eln_db_path=getattr(args, "eln_db", None),
        )
    payload: Dict[str, Any] = {
        "status": "success",
        "inventory_path": saved_path,
        "files_imported": res["files_imported"],
        "file_count": file_count,
        "tube_count": tube_count,
        "stats": res["stats"],
        "registered_sequences": res.get("registered_sequences", 0),
    }
    if eln_stats is not None:
        payload["eln_sync_stats"] = eln_stats
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Directory Batch Excel Import Complete", args)
    print(f"Files  : {file_count} workbook(s) ingested")
    print(f"Tubes  : {tube_count} parsed | inserted={res['stats']['inserted']} updated={res['stats']['updated']} skipped={res['stats']['skipped']}")
    if eln_stats is not None:
        print(f"ELN DB : inserted={eln_stats['inserted']} updated={eln_stats['updated']} skipped={eln_stats['skipped']}")
    print(f"Saved  : {saved_path}")


def _handle_tube_import_csv(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube import-csv")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    policy = _normalize_conflict_policy(args.conflict)
    csv_path = args.input
    if not csv_path or "\n" in csv_path or len(csv_path) >= 255 or not Path(csv_path).is_file():
        _die(f"CSV file not found: {csv_path}")

    reg: Optional[LabResourceRegistry] = LabResourceRegistry(args.db)
    if not dry_run or os.path.isfile(reg.db_path):
        reg.init_db()
    else:
        reg = None
    parsed: List[TubeRecord] = []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            name = (row.get("sample_name") or row.get("Sample Name") or row.get("name") or "").strip()
            if not name:
                continue
            norm = {k.strip().lower().replace(" ", "_"): v for k, v in row.items() if k}
            if "sample_name" not in norm:
                norm["sample_name"] = name
            rec = TubeRecord.from_dict(norm)
            parsed.append(enrich_from_registry(rec, reg) if reg is not None else rec)

    pre_inv = inv
    inv, stats = inv.merge_tubes(parsed, conflict_policy=policy)
    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "imported_rows": len(parsed),
            "merge_stats": stats,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: CSV Tubes Import (No Changes Written)", args)
        print(f"Parsed : {len(parsed)} row(s) from {csv_path}")
        print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
        return

    create_inventory_snapshot(pre_inv, reason="import_csv", snapshot_dir=getattr(args, "snapshot_dir", None))
    saved_path = _save_inventory(inv, inv_path)
    payload = {
        "status": "success",
        "inventory_path": saved_path,
        "imported_rows": len(parsed),
        "merge_stats": stats,
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("CSV Tubes Imported", args)
    print(f"Parsed : {len(parsed)} row(s) from {csv_path}")
    print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
    print(f"Saved  : {saved_path}")


def _handle_tube_export_fasta(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    matched = inv.filter_tubes(
        box_label=getattr(args, "box_label", None),
        sample_type=getattr(args, "sample_type", None),
    )
    fasta_text = export_to_fasta(matched, output_path=args.output)
    seq_count = sum(1 for t in matched if t.sequence)
    if args.json:
        _dump_json(
            {"status": "success", "output_path": os.path.abspath(args.output), "record_count": seq_count},
            compact=args.compact,
        )
        return
    _header("Multi-FASTA Sequences Exported", args)
    print(f"Records: {seq_count}")
    print(f"Saved  : {os.path.abspath(args.output)}")


def _handle_tube_export_profile(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    matched = inv.filter_tubes(
        box_label=getattr(args, "box_label", None),
        sample_type=getattr(args, "sample_type", None),
    )
    export_inventory_profile(matched, profile=args.profile, output_path=args.output)
    if args.json:
        _dump_json(
            {
                "status": "success",
                "profile": args.profile,
                "output_path": os.path.abspath(args.output),
                "row_count": len(matched),
            },
            compact=args.compact,
        )
        return
    _header(f"External Profile Exported ({args.profile})", args)
    print(f"Rows  : {len(matched)}")
    print(f"Saved : {os.path.abspath(args.output)}")


def _handle_tube_import_profile(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube import-profile")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    policy = _normalize_conflict_policy(args.conflict)
    reg: Optional[LabResourceRegistry] = LabResourceRegistry(args.db)
    if not dry_run or os.path.isfile(reg.db_path):
        reg.init_db()
    else:
        reg = None
    parsed = import_inventory_profile(args.input, profile=args.profile)
    enriched = [enrich_from_registry(t, reg) if reg is not None else t for t in parsed]
    pre_inv = inv
    inv, stats = inv.merge_tubes(enriched, conflict_policy=policy)
    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "profile": args.profile,
            "inventory_path": os.path.abspath(inv_path),
            "imported_rows": len(enriched),
            "merge_stats": stats,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header(f"Dry-Run: External Profile Import ({args.profile})", args)
        print(f"Parsed : {len(enriched)} row(s)")
        print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
        return

    create_inventory_snapshot(pre_inv, reason=f"import_{args.profile}", snapshot_dir=getattr(args, "snapshot_dir", None))
    saved_path = _save_inventory(inv, inv_path)
    if args.json:
        _dump_json(
            {
                "status": "success",
                "profile": args.profile,
                "inventory_path": saved_path,
                "imported_rows": len(enriched),
                "merge_stats": stats,
            },
            compact=args.compact,
        )
        return
    _header(f"External Profile Imported ({args.profile})", args)
    print(f"Parsed : {len(enriched)} row(s)")
    print(f"Merge  : inserted={stats['inserted']} updated={stats['updated']} skipped={stats['skipped']}")
    print(f"Saved  : {saved_path}")


def _handle_tube_bench_card(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    target: Optional[TubeRecord] = None
    if args.tube_id:
        target = inv.get_tube(args.tube_id)
    if target is None and args.query:
        hits = inv.filter_tubes(query=args.query)
        if hits:
            target = hits[0]
    if target is None:
        _die("No matching tube found for bench-card")
        return
    card_text = format_bench_card(target, fmt=args.format, user_db_path=reg.db_path)
    if args.json:
        _dump_json(
            {"status": "success", "tube_id": target.tube_id, "format": args.format, "card": card_text},
            compact=args.compact,
        )
        return
    print(card_text)


def run_quick_log_wizard(
    args: argparse.Namespace,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
) -> Dict[str, Any]:
    """Interactive benchtop quick-log loop with set-once owner, last-session defaults & auto-slot."""
    _assert_writable(args, "tube quick-log")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    db_path = getattr(args, "db", None)
    cfg_path = getattr(args, "config", None)
    session_path = getattr(args, "session_file", None)
    audit_path = _resolve_audit_log_path(args, inv_path)

    reg = LabResourceRegistry(db_path)
    reg.init_db()

    active_u = get_active_user(db_path=reg.db_path, config_path=cfg_path)
    if active_u is None:
        print_fn("No active researcher profile set yet (set-once setup).")
        full_name = input_fn("Your Full Name (e.g. Researcher One): ").strip() or "Researcher"
        initials = input_fn("Your Initials (leave blank to auto-derive): ").strip() or None
        active_u = set_active_user(
            LabUser(user_id=normalize_user_id(full_name), full_name=full_name, initials=initials),
            db_path=reg.db_path,
            config_path=cfg_path,
        )
        print_fn(f"Saved active researcher: {active_u.full_name} ({active_u.initials})")

    last = load_last_session(session_path)
    default_freezer = last.get("freezer") or DEFAULT_FREEZER_NAME
    default_box = last.get("box_label") or "Box 1"
    default_color = last.get("box_color") or "blue"

    freezer_in = input_fn(f"Freezer [{default_freezer}]: ").strip() or default_freezer
    box_in = input_fn(f"Box Label [{default_box}]: ").strip() or default_box
    color_in = input_fn(f"Box Color [{default_color}]: ").strip() or default_color

    box_spec = _resolve_box_by_ref(inv, box_in)
    created_box = False
    if box_spec is None:
        if inv.boxes and not getattr(args, "create_box", False):
            candidates = [b.box_label for b in inv.boxes]
            matches = difflib.get_close_matches(box_in, candidates, n=3, cutoff=0.4)
            if matches:
                print_fn(f"Box '{box_in}' not found. Closest matches: {', '.join(matches)}")
            confirm = input_fn(f"Create new 81-slot box '{box_in}'? [y/N]: ").strip().lower()
            if confirm not in ("y", "yes"):
                raise ValueError(f"Aborted creating new box '{box_in}'.")
        box_spec = FreezerBoxSpec.from_slot_count(
            box_label=box_in,
            freezer_name=freezer_in,
            slots=81,
            color_tag=color_in,
            default_maker_id=active_u.user_id,
            default_owner_id=active_u.user_id,
            default_communal=active_u.default_communal,
        )
        inv = inv.add_box(box_spec)
        created_box = True

    logged: List[TubeRecord] = []
    while True:
        sample_name = input_fn("Sample / Reagent Name (shorthand OK, e.g. '10% APS'): ").strip()
        if not sample_name:
            break
        sample_type = input_fn("Category / Type [General]: ").strip() or "General"
        suggested_slot = inv.next_free_slot(box_spec.box_id) or "A1"
        slot_in = (input_fn(f"Slot [{suggested_slot}]: ").strip() or suggested_slot).upper()
        vol_raw = input_fn("Volume (e.g. '100 uL', '0.5 mL') [100 uL]: ").strip() or "100 uL"
        try:
            vol_val: Optional[float] = UnitParser.parse_volume(vol_raw, target_unit="ul")
        except ValueError as exc:
            print_fn(f"Invalid volume {vol_raw!r}: {exc}. Retrying prompt.")
            vol_raw2 = input_fn("Enter volume with unit (e.g. '100 uL'): ").strip() or "100 uL"
            vol_val = UnitParser.parse_volume(vol_raw2, target_unit="ul")
        comm_raw = input_fn("Communal lab access? [y/N]: ").strip().lower()
        is_comm: Optional[bool] = True if comm_raw in ("y", "yes") else (False if comm_raw in ("n", "no") else None)

        custom_fields: Dict[str, Any] = {}
        while True:
            cf_line = input_fn("Add custom field (key=value, blank to finish): ").strip()
            if not cf_line:
                break
            if "=" in cf_line:
                ck, cv = cf_line.split("=", 1)
                if ck.strip():
                    custom_fields[ck.strip()] = cv.strip()

        rec = TubeRecord.from_dict(
            {
                "sample_name": sample_name,
                "sample_type": sample_type,
                "box_id": box_spec.box_id,
                "box_label": box_spec.box_label,
                "box_color": box_spec.color_tag,
                "freezer_location": box_spec.freezer_name,
                "slot": slot_in,
                "volume_ul": vol_val,
                "maker_id": active_u.user_id,
                "owner_id": active_u.user_id,
                "is_communal": is_comm,
                "custom_fields": custom_fields,
            }
        )
        rec = enrich_from_registry(rec, reg)
        inv = inv.add_tube(rec)
        logged.append(rec)
        if not dry_run:
            append_audit_event(
                action="quick_log",
                tube_id=rec.tube_id,
                sample_name=rec.sample_name,
                delta_volume_ul=rec.volume_ul,
                details={
                    "box_label": box_spec.box_label,
                    "slot": rec.slot,
                    "created_box_id": box_spec.box_id if created_box else None,
                    "inventory_path": os.path.abspath(inv_path),
                },
                actor=active_u.user_id,
                audit_path=audit_path,
                db_path=reg.db_path,
            )

        again = input_fn("Log another tube in this box? [Y/n]: ").strip().lower()
        if again in ("n", "no"):
            break

    if dry_run:
        return {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "added_count": len(logged),
            "tubes": [_tube_json_dict(t) for t in logged],
        }

    save_last_session(
        {"freezer": freezer_in, "box_label": box_in, "box_color": color_in},
        session_path=session_path,
    )
    saved_path = _save_inventory(inv, inv_path)
    return {
        "status": "success",
        "inventory_path": saved_path,
        "added_count": len(logged),
        "tubes": [_tube_json_dict(t) for t in logged],
    }


def _handle_tube_quick_log(args: argparse.Namespace) -> None:
    res = run_quick_log_wizard(args)
    if args.json:
        _dump_json(res, compact=args.compact)
        return
    _header("Quick-Log Complete", args)
    print(f"Added : {res['added_count']} tube(s)")
    print(f"Saved : {res['inventory_path']}")


def _handle_tube_clone(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube clone")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    overrides: Dict[str, Any] = {}
    if args.cycle:
        overrides["cycle_number"] = args.cycle
    if args.notes:
        overrides["notes"] = args.notes
    try:
        inv, cloned = inv.clone_tube(args.tube_id, new_slot=args.to_slot, overrides=overrides)
    except (KeyError, ValueError) as exc:
        _die(str(exc))
        return
    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "inventory_path": os.path.abspath(inv_path),
            "tube": _tube_json_dict(cloned),
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Tube Clone (No Changes Written)", args)
        print(f"[DRY-RUN] Source : {args.tube_id} -> Clone [{cloned.tube_id}] @ {cloned.box_label}:{cloned.slot}")
        return
    saved_path = _save_inventory(inv, inv_path)
    append_audit_event(
        action="clone_tube",
        tube_id=cloned.tube_id,
        sample_name=cloned.sample_name,
        details={
            "source_tube_id": args.tube_id,
            "slot": cloned.slot,
            "tube_ids": [cloned.tube_id],
            "inventory_path": os.path.abspath(inv_path),
        },
        audit_path=_resolve_audit_log_path(args, inv_path),
        db_path=getattr(args, "db", None),
    )
    payload = {
        "status": "success",
        "inventory_path": saved_path,
        "tube": _tube_json_dict(cloned),
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Tube Cloned", args)
    print(f"Source : {args.tube_id} -> Clone [{cloned.tube_id}] @ {cloned.box_label}:{cloned.slot}")


def _handle_tube_alerts(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    alerts = inv.detect_alerts(
        low_volume_threshold_ul=args.low_vol,
        expiring_within_days=args.days,
        user_db_path=getattr(args, "db", None),
    )
    total = sum(len(v) for v in alerts.values())
    if args.json:
        _dump_json({"status": "success", "total_alerts": total, "alerts": alerts}, compact=args.compact)
        return
    _header(f"Inventory Health & Handoff Alerts ({total})", args)
    for cat, items in alerts.items():
        if items:
            print(f"\n[{cat}] ({len(items)})")
            for item in items:
                print(f"  - {item.get('sample_name')} @ {item.get('box_label') or '-'}:{item.get('slot') or '-'}")


def _handle_tube_undo_import(args: argparse.Namespace) -> None:
    _assert_writable(args, "tube undo-import")
    inv_path = _resolve_inventory_path(args)
    try:
        res = rollback_last_snapshot(
            target_inventory_path=inv_path,
            snapshot_dir=getattr(args, "snapshot_dir", None),
        )
    except FileNotFoundError as exc:
        _die(str(exc))
        return
    payload = {k: v for k, v in res.items() if k != "inventory"}
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Inventory Rolled Back to Latest Snapshot", args)
    print(f"Snapshot : {res['snapshot_path']}")
    print(f"Restored : {res['tube_count']} tube(s) across {res['box_count']} box(es)")


def _handle_tube_undo(args: argparse.Namespace) -> None:
    """Undo the most recent reversible tube, import, or sequence deletion audit event."""
    _assert_writable(args, "tube undo")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    seq_store_arg = getattr(args, "seq_store", None)
    audit_path = _resolve_audit_log_path(args, inv_path, seq_store_path=seq_store_arg)
    events = read_audit_log(audit_path=audit_path, limit=0)

    undone_keys = {
        str(ev.get("details", {}).get("undone_key"))
        for ev in events
        if ev.get("action") == "undo" and isinstance(ev.get("details"), dict)
    }
    reversible_actions = {
        "consume_volume",
        "dilute_consume",
        "move_tube",
        "add_tube",
        "quick_log",
        "clone_tube",
        "seq_delete",
    }

    target_ev: Optional[Dict[str, Any]] = None
    target_key = ""
    for idx in range(len(events) - 1, -1, -1):
        ev = events[idx]
        act = ev.get("action")
        if act not in reversible_actions:
            continue
        key = f"{ev.get('timestamp', '')}|{act}|{ev.get('tube_id') or ''}|{idx}"
        alt_key = f"{ev.get('timestamp', '')}|{act}|{ev.get('tube_id') or ''}"
        if key in undone_keys or alt_key in undone_keys:
            continue
        target_ev = ev
        target_key = key
        break

    if target_ev is None:
        if getattr(args, "snapshot_dir", None):
            _handle_tube_undo_import(args)
            return
        _die("No reversible audit action found to undo.")
        return

    act = str(target_ev.get("action"))
    tid = target_ev.get("tube_id")
    details = target_ev.get("details") or {}

    if act == "seq_delete":
        prev = details.get("previous_state") or {}
        if not prev or not prev.get("sequence"):
            _die("Audit entry for seq_delete lacks previous_state to restore.")
            return
        store_path = seq_store_arg or details.get("seq_store_path")
        if not dry_run:
            from .sequence_store import SequenceRecord, save_sequence

            rec = SequenceRecord(
                id=str(prev.get("id") or tid or ""),
                name=str(prev.get("name") or tid or ""),
                sequence=str(prev.get("sequence") or ""),
                seq_type=str(prev.get("seq_type") or "dna"),
                description=str(prev.get("description") or ""),
            )
            save_sequence(rec, filepath=store_path)
            append_audit_event(
                action="undo",
                tube_id=tid,
                sample_name=rec.name,
                details={"undone_key": target_key, "undone_action": act, "seq_store_path": store_path},
                audit_path=audit_path,
                db_path=getattr(args, "db", None),
            )
        payload = {
            "status": "dry_run" if dry_run else "success",
            "dry_run": dry_run,
            "undone_action": act,
            "restored_sequence_id": prev.get("id") or tid,
            "seq_store_path": store_path,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Undo Sequence Delete" if dry_run else "Undone: Sequence Restored", args)
        print(f"Sequence : {prev.get('id') or tid}")
        return

    target_inv_path = inv_path
    if os.path.abspath(inv_path) == os.path.abspath(DEFAULT_INVENTORY_PATH) and details.get("inventory_path"):
        target_inv_path = str(details["inventory_path"])
    inv = _load_inventory(target_inv_path)

    if act in ("consume_volume", "dilute_consume"):
        tube = inv.get_tube(tid or "")
        if tube is None:
            _die(f"Cannot undo {act}: tube '{tid}' no longer exists in {target_inv_path}")
            return
        prev = details.get("previous_state") or {}
        restored = dataclasses.replace(
            tube,
            volume_ul=prev.get("volume_ul", tube.volume_ul),
            freeze_thaw_cycles=int(prev.get("freeze_thaw_cycles", tube.freeze_thaw_cycles)),
            status=prev.get("status"),
        )
        inv = inv.add_tube(restored)
    elif act == "move_tube":
        tube = inv.get_tube(tid or "")
        if tube is None:
            _die(f"Cannot undo move_tube: tube '{tid}' not found.")
            return
        prev = details.get("previous_state") or {}
        restored = dataclasses.replace(
            tube,
            box_id=prev.get("box_id", tube.box_id),
            box_label=prev.get("box_label", tube.box_label),
            freezer_location=prev.get("freezer_location", tube.freezer_location),
            slot=prev.get("slot", tube.slot),
        )
        inv = inv.add_tube(restored)
    elif act in ("add_tube", "quick_log", "clone_tube"):
        remove_ids = set(details.get("tube_ids") or ([tid] if tid else []))
        inv = dataclasses.replace(
            inv,
            tubes=tuple(t for t in inv.tubes if t.tube_id not in remove_ids),
        )
        created_box_id = details.get("created_box_id")
        if created_box_id and not any(t.box_id == created_box_id for t in inv.tubes):
            inv = dataclasses.replace(
                inv,
                boxes=tuple(b for b in inv.boxes if b.box_id != created_box_id),
            )

    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "undone_action": act,
            "tube_id": tid,
            "inventory_path": target_inv_path,
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Undo Action (No Changes Written)", args)
        print(f"[DRY-RUN] Undo {act} ({tid or target_ev.get('sample_name') or '-'})")
        return

    saved_path = _save_inventory(inv, target_inv_path)
    append_audit_event(
        action="undo",
        tube_id=tid,
        sample_name=target_ev.get("sample_name"),
        details={"undone_key": target_key, "undone_action": act, "inventory_path": saved_path},
        audit_path=audit_path,
        db_path=getattr(args, "db", None),
    )
    payload = {
        "status": "success",
        "undone_action": act,
        "tube_id": tid,
        "inventory_path": saved_path,
        "tube_count": len(inv.tubes),
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Last Inventory Action Undone", args)
    print(f"Undone    : {act} ({tid or target_ev.get('sample_name') or '-'})")
    print(f"Saved     : {saved_path}")


def _handle_tube_init_manifest(args: argparse.Namespace) -> None:
    out_path = write_starter_box_manifest(args.output)
    if args.json:
        _dump_json({"status": "success", "output_path": out_path}, compact=args.compact)
        return
    _header("Starter Box Manifest Created", args)
    print(f"Saved: {out_path}")


def _handle_tube_labels(args: argparse.Namespace) -> None:
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    matched = inv.filter_tubes(box_label=getattr(args, "box_label", None))
    db_path = getattr(args, "db", None)
    fmt = args.format.lower()
    if fmt == "svg":
        out_path = args.output or "cryo_labels.svg"
        export_cryo_labels_svg(matched, output_path=out_path, user_db_path=db_path)
    else:
        out_path = args.output or "cryo_labels.csv"
        export_cryo_labels_csv(matched, output_path=out_path, user_db_path=db_path)
    if args.json:
        _dump_json(
            {
                "status": "success",
                "format": fmt,
                "label_count": len(matched),
                "output_path": os.path.abspath(out_path),
            },
            compact=args.compact,
        )
        return
    _header(f"Cryo Labels Exported ({fmt.upper()})", args)
    print(f"Labels: {len(matched)}")
    print(f"Saved : {os.path.abspath(out_path)}")


def _handle_tube_dilute_from_tube(args: argparse.Namespace) -> None:
    if getattr(args, "consume", False):
        _assert_writable(args, "tube dilute-from-tube --consume")
    dry_run = _is_dry_run(args)
    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path)
    target = inv.get_tube(args.tube_id)
    if target is None:
        _die(f"Tube '{args.tube_id}' not found")
        return

    raw_conc = str(args.target_conc).strip()
    conc_lbl = UnitParser.extract_unit_label(raw_conc, default_unit="")
    target_unit = args.target_unit or conc_lbl or target.concentration_unit
    if conc_lbl:
        num_part = raw_conc[: len(raw_conc) - len(conc_lbl)].strip()
        try:
            target_conc_val = float(num_part)
        except ValueError:
            target_conc_val = UnitParser.parse_unit_quantity(raw_conc, default_unit=target_unit or "uM", category="conc")
    else:
        try:
            target_conc_val = float(raw_conc)
        except ValueError as exc:
            _die(f"Invalid --target-conc {args.target_conc!r}: {exc}")
            return

    raw_fvol = str(args.final_vol_ul).strip()
    fvol_lbl = UnitParser.extract_unit_label(raw_fvol, default_unit="")
    try:
        final_vol_ul = UnitParser.parse_volume(raw_fvol if fvol_lbl else f"{raw_fvol} uL", target_unit="ul")
    except ValueError as exc:
        _die(f"Invalid --final-vol-ul {args.final_vol_ul!r}: {exc}")
        return

    try:
        calc = calculate_dilution_from_tube(
            target,
            target_conc=target_conc_val,
            target_conc_unit=target_unit,
            final_volume_ul=final_vol_ul,
        )
    except ValueError as exc:
        _die(str(exc))
        return

    if args.consume and not dry_run:
        prev_state = {
            "volume_ul": target.volume_ul,
            "freeze_thaw_cycles": target.freeze_thaw_cycles,
            "status": target.status,
        }
        inv = inv.consume_volume(target.tube_id, calc["stock_volume_ul"])
        _save_inventory(inv, inv_path)
        append_audit_event(
            action="dilute_consume",
            tube_id=target.tube_id,
            sample_name=target.sample_name,
            delta_volume_ul=-calc["stock_volume_ul"],
            details={**calc, "previous_state": prev_state, "inventory_path": os.path.abspath(inv_path)},
            audit_path=_resolve_audit_log_path(args, inv_path),
            db_path=getattr(args, "db", None),
        )

    if args.json:
        _dump_json(
            {
                "status": "dry_run" if (args.consume and dry_run) else "success",
                "dry_run": bool(args.consume and dry_run),
                "dilution": calc,
                "consumed": bool(args.consume and not dry_run),
            },
            compact=args.compact,
        )
        return
    _header(f"Dilution Calculator Bridge: {calc['sample_name']}", args)
    print(f"Stock       : {calc['stock_conc_value']} {calc['stock_conc_unit']}")
    print(f"Target      : {calc['target_conc_value']} {calc['target_conc_unit']} in {calc['final_volume_ul']} uL")
    print(f"Add Stock   : {calc['stock_volume_ul']} uL")
    print(f"Add Diluent : {calc['diluent_volume_ul']} uL (Factor={calc['dilution_factor']}X)")


def _handle_tube_visualize(args: argparse.Namespace) -> None:
    import webbrowser
    from .inventory_visualizer import (
        build_visual_snapshot,
        export_box_map_png,
        export_facility_overview_png,
        save_interactive_inventory_html,
    )

    inv_path = _resolve_inventory_path(args)
    inv = _load_inventory(inv_path) if os.path.isfile(inv_path) else TubeInventory()
    fmt = (getattr(args, "format", None) or "html").strip().lower()
    theme = getattr(args, "theme", None) or "minimal-light"
    cb_safe = bool(getattr(args, "colorblind_safe", False)) or theme == "colorblind-safe"
    if cb_safe and theme == "minimal-light":
        theme = "colorblind-safe"
    out_path = getattr(args, "output", None)
    if not out_path or out_path == "biolabcalc_inventory_map.html":
        out_path = "biolabcalc_inventory_map.png" if fmt == "png" else "biolabcalc_inventory_map.html"

    snap = build_visual_snapshot(inv, theme=theme)
    if fmt == "png":
        box_ref = getattr(args, "box", None)
        try:
            if box_ref:
                target_box = None
                q_low = box_ref.strip().lower()
                for unit in snap.units:
                    for b in unit.boxes:
                        if b.box_id.lower() == q_low or b.box_label.lower() == q_low:
                            target_box = b
                            break
                    if target_box is not None:
                        break
                if target_box is None:
                    _die(f"Box '{box_ref}' not found in inventory.")
                    return
                saved = export_box_map_png(target_box, out_path, colorblind_safe=cb_safe)
            else:
                saved = export_facility_overview_png(snap, out_path, colorblind_safe=cb_safe)
        except ImportError as exc:
            _die(str(exc))
            return
    else:
        saved = save_interactive_inventory_html(inv, out_path, theme=theme)

    if getattr(args, "open_browser", False):
        webbrowser.open(f"file://{os.path.abspath(saved)}")

    if args.json:
        _dump_json(
            {
                "status": "success",
                "format": fmt,
                "theme": theme,
                "output_path": saved,
                "total_units": snap.total_units,
                "total_boxes": snap.total_boxes,
                "total_tubes": snap.total_tubes,
            },
            compact=args.compact,
        )
        return
    _header("Visual Cold-Chain Inventory Exported", args)
    print(f"Format : {fmt.upper()}")
    print(f"Theme  : {theme}")
    print(f"Units  : {snap.total_units} | Boxes: {snap.total_boxes} | Tubes: {snap.total_tubes}")
    print(f"Saved  : {saved}")


def handle_tube(args: argparse.Namespace) -> None:
    """Dispatch `biolabcalc tube <subcommand>` actions."""
    sub = getattr(args, "tube_action", None)
    dispatch: Dict[str, Callable[[argparse.Namespace], None]] = {
        "new-box-sheet": _handle_tube_new_box_sheet,
        "new-reagents-sheet": _handle_tube_new_reagents_sheet,
        "mass-box-sheets": _handle_tube_mass_box_sheets,
        "add": _handle_tube_add,
        "quick-log": _handle_tube_quick_log,
        "clone": _handle_tube_clone,
        "alerts": _handle_tube_alerts,
        "undo": _handle_tube_undo,
        "undo-import": _handle_tube_undo_import,
        "init-manifest": _handle_tube_init_manifest,
        "labels": _handle_tube_labels,
        "dilute-from-tube": _handle_tube_dilute_from_tube,
        "list": _handle_tube_list_or_search,
        "search": _handle_tube_list_or_search,
        "consume": _handle_tube_consume,
        "move": _handle_tube_move,
        "export-excel": _handle_tube_export_excel,
        "box-map": _handle_tube_box_map,
        "import-excel": _handle_tube_import_excel,
        "sync-excel": _handle_tube_import_excel,
        "import-dir": _handle_tube_import_dir,
        "import-csv": _handle_tube_import_csv,
        "export-fasta": _handle_tube_export_fasta,
        "export-profile": _handle_tube_export_profile,
        "import-profile": _handle_tube_import_profile,
        "bench-card": _handle_tube_bench_card,
        "visualize": _handle_tube_visualize,
    }
    fn = dispatch.get(sub or "")
    if fn is None:
        _die("Missing or unknown tube subcommand. Run `biolabcalc tube --help`.")
        return
    fn(args)


# ---------------------------------------------------------------------------
# `biolabcalc registry ...` Handlers
# ---------------------------------------------------------------------------


def _handle_registry_init(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry init")
    reg = LabResourceRegistry(args.db)
    db_path = reg.init_db()
    if args.json:
        _dump_json({"status": "success", "db_path": db_path}, compact=args.compact)
        return
    _header("Offline Lab Resource Registry Initialized", args)
    print(f"Database: {db_path}")


def _handle_registry_seed_acronyms(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry seed-acronyms")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    count = reg.seed_common_reagents(overwrite=args.overwrite)
    if args.json:
        _dump_json(
            {"status": "success", "db_path": reg.db_path, "seeded_count": count},
            compact=args.compact,
        )
        return
    _header("Common Reagent Acronyms Seeded", args)
    print(f"Database : {reg.db_path}")
    print(f"Seeded   : {count} standard reagent/buffer definition(s)")


def _handle_registry_add_seq(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry add-seq")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    cf = _parse_kv_fields(args.field)
    if args.target and "target" not in cf:
        cf["target"] = args.target
    entry = SequenceEntry(
        name=args.name,
        sequence=args.sequence,
        alt_names=parse_aliases(args.alt_names) if args.alt_names else (),
        biomolecule_type=args.kind,
        cycle_number=args.cycle_number,
        reference_number=args.ref_id,
        notes=args.notes,
        custom_fields=tuple(cf.items()),
    )
    saved = reg.upsert_sequence(entry)
    if args.json:
        _dump_json({"status": "success", "sequence": dataclasses.asdict(saved)}, compact=args.compact)
        return
    _header("Sequence Registered", args)
    print(f"Name : {saved.name} ({saved.biomolecule_type}, {len(saved.sequence or '')} nt/aa)")
    if saved.cycle_number:
        print(f"Cycle: {saved.cycle_number}")


def _handle_registry_add_protein(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry add-protein")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    cf = _parse_kv_fields(args.field)
    if args.pi is not None:
        cf.setdefault("pi", args.pi)
    if args.ext_coeff is not None:
        cf.setdefault("extinction_coeff", args.ext_coeff)
    if args.expression_host:
        cf.setdefault("expression_host", args.expression_host)
    if args.tag:
        cf.setdefault("tag", args.tag)
    entry = ProteinEntry(
        name=args.name,
        sequence=args.sequence,
        alt_names=parse_aliases(args.alt_names) if args.alt_names else (),
        protein_type=args.protein_type,
        mw_kda=args.mw_kda,
        reference_number=args.ref_id,
        notes=args.notes,
        custom_fields=tuple(cf.items()),
    )
    saved = reg.upsert_protein(entry)
    if args.json:
        _dump_json({"status": "success", "protein": dataclasses.asdict(saved)}, compact=args.compact)
        return
    _header("Protein Registered", args)
    print(f"Name : {saved.name} | Type={saved.protein_type or '-'} | MW={saved.mw_kda or '-'} kDa")


def _handle_registry_add_resource(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry add-resource")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    comps = tuple(_parse_component_spec(c) for c in (args.component or ()))
    cf = _parse_kv_fields(args.field)
    entry = LabResourceEntry(
        name=args.name,
        category=args.category,
        alt_names=parse_aliases(args.alt_names) if args.alt_names else (),
        acronym=args.acronym,
        concentration_value=args.stock_x,
        concentration_unit="X" if args.stock_x is not None else None,
        ph=args.ph,
        ph_temp_c=args.ph_temp,
        vendor=args.vendor,
        reference_number=args.catalog_num,
        storage_temp=args.storage_temp,
        notes=args.notes,
        components=comps,
        custom_fields=tuple(cf.items()),
    )
    saved = reg.upsert_resource(entry)
    if args.json:
        _dump_json({"status": "success", "resource": dataclasses.asdict(saved)}, compact=args.compact)
        return
    _header("Lab Resource Registered", args)
    print(f"Name       : {saved.name} ({saved.category})")
    print(f"Components : {len(saved.components)}")


def _handle_registry_scale_buffer(args: argparse.Namespace) -> None:
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    try:
        scaled = reg.scale_buffer_recipe(args.name, args.volume_ml)
    except ValueError as exc:
        _die(str(exc))
        return

    if args.json:
        _dump_json({"status": "success", "recipe": scaled}, compact=args.compact)
        return
    _header(f"Scaled Buffer Recipe: {scaled['resource_name']} ({scaled['target_volume_ml']} mL)", args)
    print(f"Summary : {scaled['summary']}")
    print(f"pH      : {scaled.get('ph') or '-'} | Solvent: {scaled.get('solvent', 'H2O')}\n")
    for c in scaled["components"]:
        amt_parts: List[str] = []
        if c.get("mass_g") is not None:
            amt_parts.append(f"{c['mass_g']} g")
        if c.get("volume_ml") is not None:
            amt_parts.append(f"{c['volume_ml']} mL")
        amt = ", ".join(amt_parts) if amt_parts else "adjust per concentration"
        conc = f"{c.get('target_conc_value')} {c.get('target_conc_unit') or ''}".strip()
        print(f"  - {c['component_name']:24s} | {conc:12s} | Measure: {amt}")


def _handle_registry_import_legacy(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry import-legacy-aptamers")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    try:
        imported = reg.import_from_legacy_db(args.source_db)
    except (ValueError, FileNotFoundError) as exc:
        _die(str(exc))
        return
    if args.json:
        _dump_json(
            {"status": "success", "imported_count": imported, "db_path": reg.db_path},
            compact=args.compact,
        )
        return
    _header("Legacy Aptamer DB Imported (Read-Only)", args)
    print(f"Source   : {args.source_db}")
    print(f"Imported : {imported} sequence record(s) into {reg.db_path}")


def _handle_registry_search(args: argparse.Namespace) -> None:
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    eff_query = getattr(args, "query_flag", None)
    if eff_query is None:
        eff_query = getattr(args, "query_pos", None) or getattr(args, "query", "") or ""
    hits = reg.search_catalog(query=eff_query, category=args.category)
    if args.json:
        _dump_json({"status": "success", "count": len(hits), "results": hits}, compact=args.compact)
        return
    _header(f"Registry Search ({len(hits)} hit{'s' if len(hits) != 1 else ''})", args)
    for item in hits:
        aliases = f" (aka {', '.join(item.get('alt_names') or [])})" if item.get("alt_names") else ""
        comp = f" | {item['composition_summary']}" if item.get("composition_summary") else ""
        print(f"  [{item.get('category', 'resource')}] {item.get('name')}{aliases}{comp}")


def _handle_registry_export_catalog(args: argparse.Namespace) -> None:
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    rows = reg.export_unified_catalog_rows()
    out_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if out_path.lower().endswith(".json"):
        tmp_path = f"{out_path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump({"catalog": rows}, fh, indent=2, default=str)
        os.replace(tmp_path, out_path)
    else:
        fieldnames = [
            "Name",
            "Acronym",
            "Primary Alt Name",
            "All Aliases",
            "Category/Type",
            "Composition",
            "Optional Sequence",
            "Length",
            "MW (Da)",
            "Default Conc",
            "Default Unit",
            "Vendor",
            "Ref / Cat #",
            "Author / Notes",
        ]
        tmp_path = f"{out_path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(fieldnames)
            for row in rows:
                writer.writerow([
                    _csv_cell(row.get(k)) if row.get(k) is not None else ""
                    for k in fieldnames
                ])
        os.replace(tmp_path, out_path)

    if args.json:
        _dump_json(
            {"status": "success", "output_path": out_path, "row_count": len(rows)},
            compact=args.compact,
        )
        return
    _header("Unified Catalog Exported", args)
    print(f"Rows  : {len(rows)}")
    print(f"Saved : {out_path}")


def _handle_registry_import_fasta(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry import-fasta")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    parsed = import_from_fasta(args.input, default_biomolecule_type=args.biomolecule_type)
    saved = [reg.upsert_sequence(entry) for entry in parsed]
    if args.json:
        _dump_json(
            {
                "status": "success",
                "imported_count": len(saved),
                "sequences": [dataclasses.asdict(s) for s in saved],
            },
            compact=args.compact,
        )
        return
    _header("FASTA Sequences Registered", args)
    print(f"Imported: {len(saved)} sequence(s) into {reg.db_path}")


def _handle_registry_import_genbank(args: argparse.Namespace) -> None:
    _assert_writable(args, "registry import-genbank")
    reg = LabResourceRegistry(args.db)
    reg.init_db()
    parsed = import_from_genbank(args.input, default_biomolecule_type=args.biomolecule_type)
    saved = [reg.upsert_sequence(entry) for entry in parsed]
    if args.json:
        _dump_json(
            {
                "status": "success",
                "imported_count": len(saved),
                "sequences": [dataclasses.asdict(s) for s in saved],
            },
            compact=args.compact,
        )
        return
    _header("GenBank Constructs Registered", args)
    print(f"Imported: {len(saved)} construct(s) into {reg.db_path}")


def handle_registry(args: argparse.Namespace) -> None:
    """Dispatch `biolabcalc registry <subcommand>` actions."""
    sub = getattr(args, "registry_action", None)
    dispatch: Dict[str, Callable[[argparse.Namespace], None]] = {
        "init": _handle_registry_init,
        "seed-acronyms": _handle_registry_seed_acronyms,
        "add-seq": _handle_registry_add_seq,
        "add-protein": _handle_registry_add_protein,
        "add-resource": _handle_registry_add_resource,
        "scale-buffer": _handle_registry_scale_buffer,
        "import-legacy-aptamers": _handle_registry_import_legacy,
        "import-fasta": _handle_registry_import_fasta,
        "import-genbank": _handle_registry_import_genbank,
        "search": _handle_registry_search,
        "export-catalog": _handle_registry_export_catalog,
    }
    fn = dispatch.get(sub or "")
    if fn is None:
        _die("Missing or unknown registry subcommand. Run `biolabcalc registry --help`.")
        return
    fn(args)


def _handle_user_set_me(args: argparse.Namespace) -> None:
    _assert_writable(args, "user set-me")
    uid = args.user_id or normalize_user_id(args.name)
    user = LabUser(
        user_id=uid,
        full_name=args.name,
        initials=args.initials,
        email=args.email,
        role=args.role,
        default_communal=args.default_communal,
        notes=args.notes,
    )
    saved = set_active_user(user, db_path=args.db, config_path=args.config)
    if args.json:
        _dump_json({"status": "success", "user": saved.to_dict()}, compact=args.compact)
        return
    _header("Active Lab Researcher Configured (Set Once)", args)
    print(f"User ID  : {saved.user_id}")
    print(f"Name     : {saved.full_name} ({saved.initials})")
    if saved.role:
        print(f"Role     : {saved.role}")
    print(f"Communal : {'Yes' if saved.default_communal else 'No'}")


def _handle_user_whoami(args: argparse.Namespace) -> None:
    u = get_active_user(db_path=args.db, config_path=args.config)
    if u is None:
        if args.json:
            _dump_json({"status": "unset", "user": None}, compact=args.compact)
            return
        print("No active lab user configured. Run: biolabcalc user set-me --name 'Your Name' --initials YN")
        return
    if args.json:
        _dump_json({"status": "success", "user": u.to_dict()}, compact=args.compact)
        return
    _header("Active Lab Researcher", args)
    print(f"User ID  : {u.user_id}")
    print(f"Name     : {u.full_name} ({u.initials})")
    print(f"Status   : {u.status_label}")
    if u.role:
        print(f"Role     : {u.role}")
    print(f"Communal : {'Yes' if u.default_communal else 'No'}")


def _handle_user_list(args: argparse.Namespace) -> None:
    users = list_users(
        db_path=args.db,
        active_only=args.active_only,
        alumni_only=args.alumni_only,
    )
    if args.json:
        _dump_json({"status": "success", "count": len(users), "users": [u.to_dict() for u in users]}, compact=args.compact)
        return
    _header(f"Lab Users Directory ({len(users)})", args)
    if not users:
        print("  (no lab users registered)")
        return
    for u in users:
        role_s = f" | {u.role}" if u.role else ""
        succ_s = f" -> Successor: {u.successor_user_id}" if u.successor_user_id else ""
        print(f"  {u.user_id:20s} | {u.full_name} ({u.initials}){role_s} | {u.status_label}{succ_s}")


def _handle_user_mark_left(args: argparse.Namespace) -> None:
    _assert_writable(args, "user mark-left")
    dry_run = _is_dry_run(args)
    if args.auto_communal and not dry_run and not getattr(args, "yes", False):
        if sys.stdin.isatty() and not getattr(args, "json", False):
            ans = input(f"Promote tubes owned by '{args.user}' to communal lab access? [y/N]: ").strip().lower()
            if ans not in ("y", "yes"):
                _die("Aborted alumni offboarding.")
                return
        else:
            _die(
                f"Offboarding '{args.user}' with --auto-communal promotes tubes to communal access. "
                "Re-run with --yes to confirm (or pass --no-auto-communal)."
            )
            return

    inv_path = _resolve_inventory_path(args)
    inv: Optional[TubeInventory] = None
    if os.path.isfile(inv_path):
        inv = _load_inventory(inv_path)

    if dry_run:
        payload = {
            "status": "dry_run",
            "dry_run": True,
            "user": args.user,
            "auto_communal": bool(args.auto_communal),
            "successor": args.successor,
            "inventory_path": os.path.abspath(inv_path),
        }
        if args.json:
            _dump_json(payload, compact=args.compact)
            return
        _header("Dry-Run: Researcher Offboarding (No Changes Written)", args)
        print(f"[DRY-RUN] User={args.user} | AutoCommunal={args.auto_communal} | Successor={args.successor or '-'}")
        return

    try:
        res = mark_user_left_lab(
            user_id=args.user,
            left_date=args.date,
            auto_make_communal=args.auto_communal,
            successor_user_id=args.successor,
            inventory=inv,
            db_path=args.db,
        )
    except (KeyError, ValueError) as exc:
        _die(str(exc))
        return

    if res["inventory"] is not None and inv is not None:
        _save_inventory(res["inventory"], inv_path)

    payload = {
        "status": "success",
        "user": res["user"].to_dict(),
        "tubes_updated_count": res["tubes_updated_count"],
        "communal_promoted_count": res["communal_promoted_count"],
        "reassigned_count": res["reassigned_count"],
    }
    if args.json:
        _dump_json(payload, compact=args.compact)
        return
    _header("Researcher Offboarded (Alumni Status Applied)", args)
    print(f"User              : {res['user'].full_name} ({res['user'].status_label})")
    print(f"Tubes Updated     : {res['tubes_updated_count']}")
    print(f"Promoted Communal : {res['communal_promoted_count']}")
    print(f"Reassigned Steward: {res['reassigned_count']}")


def handle_user(args: argparse.Namespace) -> None:
    """Dispatch `biolabcalc user <subcommand>` actions."""
    sub = getattr(args, "user_action", None)
    dispatch: Dict[str, Callable[[argparse.Namespace], None]] = {
        "set-me": _handle_user_set_me,
        "whoami": _handle_user_whoami,
        "list": _handle_user_list,
        "mark-left": _handle_user_mark_left,
    }
    fn = dispatch.get(sub or "")
    if fn is None:
        _die("Missing or unknown user subcommand. Run `biolabcalc user --help`.")
        return
    fn(args)


def handle_search(args: argparse.Namespace) -> None:
    """Unified smart search across tubes, reagents, sequences, proteins, and lab owners."""
    inv_path = _resolve_inventory_path(args)
    inv: Optional[TubeInventory] = _load_inventory(inv_path) if os.path.isfile(inv_path) else TubeInventory()
    reg = LabResourceRegistry(args.db)
    reg.init_db()

    q = (getattr(args, "query_flag", None) or getattr(args, "query_pos", None) or "").strip()
    hits = search_lab_inventory(
        query=q,
        inventory=inv,
        registry=reg,
        user_db_path=reg.db_path,
        owner=args.owner,
        maker=args.maker,
        communal_only=args.communal_only,
        personal_only=args.personal_only,
        active_owners_only=args.active_owners_only,
        left_lab_only=args.left_lab_only,
        sample_type=args.sample_type,
        cycle_number=args.cycle,
        box_label=args.box_label,
        freezer=args.freezer,
        seq_query=args.seq_query,
        in_stock_only=args.in_stock_only,
        limit=args.limit,
    )
    if args.json:
        _dump_json({"status": "success", "count": len(hits), "results": hits}, compact=args.compact)
        return
    _header(f"Unified Smart Search ({len(hits)} hit{'s' if len(hits) != 1 else ''})", args)
    if not hits:
        print("  (no matches found)")
        return
    for item in hits:
        comm = "Communal" if item.get("is_communal") else "Personal"
        own = item.get("owner_initials") or item.get("owner_name") or item.get("owner_id") or "-"
        if item.get("owner_has_left_lab"):
            own = f"{own} [Alumni]"
        cyc = f" [{item['cycle_number']}]" if item.get("cycle_number") else ""
        print(
            f"  ({item['score']:3d}) [{item['entity_type']:8s}] {item['name']}{cyc} | {item['location']} | {own} ({comm})"
        )


def handle_pi_summary(args: argparse.Namespace) -> None:
    """Generate PI & Lab Director cold-chain capacity, alert, and alumni offboarding governance summary."""
    inv_path = _resolve_inventory_path(args)
    inv: TubeInventory = _load_inventory(inv_path) if os.path.isfile(inv_path) else TubeInventory()
    users = list_users(db_path=getattr(args, "db", None))
    users_by_id = {u.user_id: u for u in users}

    total_slots = sum(b.rows * b.cols for b in inv.boxes)
    occupied_slots = sum(1 for t in inv.tubes if t.box_id and t.slot)
    occupancy_pct = round((occupied_slots / total_slots) * 100.0, 1) if total_slots else 0.0

    freezer_stats: Dict[str, Dict[str, Any]] = {}
    for b in inv.boxes:
        loc = b.freezer_name or DEFAULT_FREEZER_NAME
        fs = freezer_stats.setdefault(
            loc,
            {"freezer_name": loc, "box_count": 0, "total_slots": 0, "occupied_slots": 0},
        )
        fs["box_count"] += 1
        fs["total_slots"] += b.rows * b.cols
    for t in inv.tubes:
        if t.box_id and t.slot:
            box = inv.get_box(t.box_id)
            loc = (box.freezer_name if box else t.freezer_location) or DEFAULT_FREEZER_NAME
            fs = freezer_stats.setdefault(
                loc,
                {"freezer_name": loc, "box_count": 0, "total_slots": 0, "occupied_slots": 0},
            )
            fs["occupied_slots"] += 1
    for fs in freezer_stats.values():
        ts = fs["total_slots"]
        fs["occupancy_pct"] = round((fs["occupied_slots"] / ts) * 100.0, 1) if ts else 0.0

    alerts = inv.detect_alerts(
        low_volume_threshold_ul=float(getattr(args, "low_vol", 15.0) or 15.0),
        expiring_within_days=int(getattr(args, "days", 30) or 30),
        user_db_path=getattr(args, "db", None),
    )
    alumni_tubes = [
        t for t in inv.tubes
        if t.owner_id and t.owner_id in users_by_id and users_by_id[t.owner_id].has_left_lab
    ]
    alumni_personal = [t for t in alumni_tubes if not t.is_communal]
    alumni_pending_owners = sorted({t.owner_id for t in alumni_personal if t.owner_id})
    active_users = [u for u in users if not u.has_left_lab]
    alumni_users = [u for u in users if u.has_left_lab]

    recommendations: List[str] = []
    for uid in alumni_pending_owners:
        cnt = sum(1 for t in alumni_personal if t.owner_id == uid)
        recommendations.append(
            f"Run: biolabcalc user mark-left --user {uid} --yes  ({cnt} personal alumni tube(s) awaiting communal/steward handoff)"
        )
    if alerts.get("expired"):
        recommendations.append(f"Audit {len(alerts['expired'])} expired reagent tube(s) scheduled for disposal.")
    if alerts.get("low_volume"):
        recommendations.append(f"Restock or pool {len(alerts['low_volume'])} low-volume tube(s).")

    summary_data: Dict[str, Any] = {
        "status": "success",
        "inventory_path": os.path.abspath(inv_path),
        "capacity": {
            "total_freezers": len(freezer_stats),
            "total_boxes": len(inv.boxes),
            "total_tubes": len(inv.tubes),
            "total_slots": total_slots,
            "occupied_slots": occupied_slots,
            "occupancy_pct": occupancy_pct,
            "freezers": list(freezer_stats.values()),
        },
        "governance": {
            "active_researchers": len(active_users),
            "alumni_researchers": len(alumni_users),
            "communal_tubes": sum(1 for t in inv.tubes if t.is_communal),
            "personal_tubes": sum(1 for t in inv.tubes if not t.is_communal),
            "alumni_total_tubes": len(alumni_tubes),
            "alumni_unreassigned_personal_tubes": len(alumni_personal),
            "alumni_pending_owners": alumni_pending_owners,
        },
        "alerts_summary": {k: len(v) for k, v in alerts.items()},
        "recommendations": recommendations,
    }

    fmt = (getattr(args, "format", None) or "text").strip().lower()
    if getattr(args, "json", False) or fmt == "json":
        out_text = json.dumps(summary_data, indent=None if args.compact else 2, default=str)
        if getattr(args, "output", None):
            _atomic_write_text(args.output, out_text + "\n")
        print(out_text)
        return

    lines: List[str] = []
    if fmt == "markdown":
        lines.append("# BioLabCalc PI Governance & Capacity Summary")
        lines.append("")
        lines.append(f"- **Freezers**: {len(freezer_stats)} | **Boxes**: {len(inv.boxes)} | **Tubes**: {len(inv.tubes)}")
        lines.append(f"- **Slot Utilization**: {occupied_slots}/{total_slots} ({occupancy_pct}%)")
        lines.append(
            f"- **Researchers**: {len(active_users)} Active, {len(alumni_users)} Alumni "
            f"| **Unreassigned Alumni Tubes**: {len(alumni_personal)}"
        )
        lines.append("")
        lines.append("## Freezer Capacity")
        lines.append("| Freezer | Boxes | Occupied / Total | Occupancy |")
        lines.append("| :--- | ---: | ---: | ---: |")
        for fs in freezer_stats.values():
            lines.append(f"| {fs['freezer_name']} | {fs['box_count']} | {fs['occupied_slots']} / {fs['total_slots']} | {fs['occupancy_pct']}% |")
        lines.append("")
        lines.append("## Health & Offboarding Alerts")
        for k, cnt in summary_data["alerts_summary"].items():
            lines.append(f"- `{k}`: {cnt}")
        if recommendations:
            lines.append("")
            lines.append("## Recommended Actions")
            for rec in recommendations:
                lines.append(f"- {rec}")
        rendered = "\n".join(lines) + "\n"
    else:
        lines.append("=" * 68)
        lines.append("  BIOLABCALC PI CAPACITY & ALUMNI GOVERNANCE SUMMARY")
        lines.append("=" * 68)
        lines.append(f"Capacity    : {occupied_slots}/{total_slots} slots ({occupancy_pct}%) across {len(inv.boxes)} box(es), {len(inv.tubes)} tube(s)")
        lines.append(f"Researchers : {len(active_users)} active | {len(alumni_users)} alumni | {len(alumni_personal)} unreassigned alumni tube(s)")
        for fs in freezer_stats.values():
            lines.append(f"  - {fs['freezer_name']:24s}: {fs['occupied_slots']}/{fs['total_slots']} ({fs['occupancy_pct']}%)")
        lines.append("Alerts      : " + ", ".join(f"{k}={cnt}" for k, cnt in summary_data["alerts_summary"].items()))
        if recommendations:
            lines.append("Actions:")
            for rec in recommendations:
                lines.append(f"  * {rec}")
        lines.append("=" * 68)
        rendered = "\n".join(lines)

    if getattr(args, "output", None):
        _atomic_write_text(args.output, rendered)
    print(rendered)


INVENTORY_COMMAND_DISPATCH: Dict[str, Callable[[argparse.Namespace], None]] = {
    "tube": handle_tube,
    "registry": handle_registry,
    "user": handle_user,
    "search": handle_search,
    "pi-summary": handle_pi_summary,
}


# ---------------------------------------------------------------------------
# Subparser Registration
# ---------------------------------------------------------------------------


def _add_json_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Output structured JSON")
    parser.add_argument("--compact", action="store_true", help="Compact JSON output")


def register_inventory_subparsers(
    subparsers: Any,
    common: argparse.ArgumentParser,
) -> None:
    """Register `tube` and `registry` subcommands onto the root CLI subparsers."""
    # 1. `biolabcalc tube ...`
    p_tube = subparsers.add_parser(
        "tube",
        parents=[common],
        help="Freezer box & tube inventory management, aliquot placement, and Excel box logging sheets",
    )
    tube_sub = p_tube.add_subparsers(dest="tube_action", help="Tube inventory actions")

    p_nbs = tube_sub.add_parser("new-box-sheet", parents=[common], help="Generate a color-coded Excel box logging sheet with dropdowns")
    p_nbs.add_argument("--box-label", default="Freezer Box 1", help="Human-readable box label")
    p_nbs.add_argument("--box-id", default=None, help="Stable box ID (optional)")
    p_nbs.add_argument("--freezer", default=DEFAULT_FREEZER_NAME, help="Freezer name / location")
    p_nbs.add_argument("--rack", default=None, help="Rack or shelf identifier")
    p_nbs.add_argument("--storage-temp", default="-20°C", help="Storage temperature label")
    p_nbs.add_argument("--slots", type=int, default=81, help="Box/half-box/tray capacity (e.g. 24 tray, 45 half-box, 48/96 tray, 81, 100)")
    p_nbs.add_argument("--box-type", default=None, help="Explicit layout (e.g. 9x9, 10x10, 5x9, half-box, 4x6, 24-well, 48-well, 96-well, tray)")
    p_nbs.add_argument("--box-color", default="blue", help="Color tag (blue, green, red, yellow, purple, orange, teal, gray)")
    p_nbs.add_argument("--tube-type", default=None, help="Tube format (e.g. 1.5 mL Microcentrifuge)")
    p_nbs.add_argument("--description", default=None, help="Box notes/description")
    p_nbs.add_argument("--no-sequence-col", action="store_true", help="Omit DNA/RNA/protein sequence column")
    p_nbs.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_nbs.add_argument("-o", "--output", default="freezer_box_sheet.xlsx", help="Output .xlsx path")
    _add_json_flags(p_nbs)

    p_nrs = tube_sub.add_parser("new-reagents-sheet", parents=[common], help="Generate a dedicated General Reagents & Buffers Excel workbook")
    p_nrs.add_argument("--folder-label", default="General Lab Reagents & Buffers", help="Header label for general reagents")
    p_nrs.add_argument("--rows", type=int, default=100, help="Pre-formatted data entry rows")
    p_nrs.add_argument("--no-seed-acronyms", action="store_true", help="Skip auto-seeding common buffer acronyms")
    p_nrs.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_nrs.add_argument("-o", "--output", default="General_Reagents.xlsx", help="Output .xlsx path")
    _add_json_flags(p_nrs)

    p_mbs = tube_sub.add_parser("mass-box-sheets", parents=[common], help="Mass-generate multiple box logging workbooks + General_Reagents folder")
    p_mbs.add_argument("--count", type=int, default=10, help="Number of freezer boxes to generate")
    p_mbs.add_argument("--prefix", default="Box", help="Box label prefix")
    p_mbs.add_argument("--start-index", type=int, default=1, help="Starting box index")
    p_mbs.add_argument("--freezer", default=DEFAULT_FREEZER_NAME, help="Freezer location")
    p_mbs.add_argument("--storage-temp", default="-80°C", help="Storage temperature")
    p_mbs.add_argument("--slots", type=int, default=81, help="Slots per box/half-box/tray (e.g. 24, 45, 48, 81, 96, 100)")
    p_mbs.add_argument("--box-type", default=None, help="Explicit layout (9x9, 10x10, 5x9, half-box, 4x6, 24-well, 48-well, 96-well, tray)")
    p_mbs.add_argument("--colors", default=None, help="Comma-separated cycle of box colors")
    p_mbs.add_argument("--layout", choices=["per_box", "combined"], default="per_box", help="per_box directory or single combined .xlsx")
    p_mbs.add_argument("--include-reagents-folder", dest="include_reagents_folder", action="store_true", default=True, help="Include General_Reagents/ subfolder (default: True)")
    p_mbs.add_argument("--no-reagents-folder", dest="include_reagents_folder", action="store_false", help="Exclude General_Reagents/ subfolder")
    p_mbs.add_argument("--no-sequence-col", action="store_true", help="Omit sequence column")
    p_mbs.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_mbs.add_argument("-o", "--output", default="freezer_sheets", help="Output directory (per_box) or file path (combined)")
    _add_json_flags(p_mbs)

    p_add = tube_sub.add_parser("add", parents=[common], help="Add tube or aliquot batch with shorthand & registry auto-enrichment")
    p_add.add_argument("--name", required=True, help="Sample / reagent name (supports shorthand e.g. '10%% APS', '6X DNA Loading Dye')")
    p_add.add_argument("--alt-names", default=None, help="Alternate aliases (comma/semicolon separated)")
    p_add.add_argument("--type", dest="sample_type", default="General", help="Sample category (Aptamer, Protein, Buffer, Reagent, etc.)")
    p_add.add_argument("--protein-type", default=None, help="Protein subtype (Enzyme, Antibody, Receptor, etc.)")
    p_add.add_argument("--cycle", dest="cycle_number", default=None, help="SELEX cycle or round (e.g. R5)")
    p_add.add_argument("--seq", dest="sequence", default=None, help="DNA/RNA/amino-acid sequence")
    p_add.add_argument("--volume", dest="volume_ul", default=None, help="Volume (number or with unit, e.g. '100 uL', '0.5 mL')")
    p_add.add_argument("--vol-unit", dest="volume_unit", default="uL", help="Volume unit (nL, uL, mL, L)")
    p_add.add_argument("--conc", dest="conc_value", default=None, help="Concentration (number or with unit, e.g. '10 uM')")
    p_add.add_argument("--conc-unit", dest="conc_unit", default=None, help="Concentration unit (uM, nM, mM, M, mg/mL, %% w/v, %% v/v, X)")
    p_add.add_argument("--composition", default=None, help="Buffer/reagent composition summary")
    p_add.add_argument("--prep-scale", default=None, help="Prep scale (e.g. Maxiprep, Analytical, Stock)")
    p_add.add_argument("--single-band", default=None, help="Single band verified (Yes/No)")
    p_add.add_argument("--ph", type=float, default=None, help="Buffer pH")
    p_add.add_argument("--ph-temp", type=float, default=25.0, help="pH measurement temperature (C)")
    p_add.add_argument("--vendor", default=None, help="Vendor name")
    p_add.add_argument("--ref", dest="ref_id", default=None, help="Notebook / catalog reference ID")
    p_add.add_argument("--freezer", default=DEFAULT_FREEZER_NAME, help="Freezer name")
    p_add.add_argument("--storage-temp", default="-80°C", help="Storage temperature string (e.g. -80C, -20°C, 4C)")
    p_add.add_argument("--box-label", default="General Box", help="Target box label")
    p_add.add_argument("--box-id", default=None, help="Target box ID (optional)")
    p_add.add_argument("--create-box", action="store_true", help="Create the target box automatically if it does not yet exist")
    p_add.add_argument("--box-color", default="blue", help="Box color if box is created on-the-fly")
    p_add.add_argument("--slots", type=int, default=81, help="Box/half-box/tray capacity if created on-the-fly (e.g. 24, 45, 48, 81, 96, 100)")
    p_add.add_argument("--box-type", default=None, help="Box/half-box/tray layout if created on-the-fly (e.g. 5x9, half-box, 24-well, 96-well, tray)")
    p_add.add_argument("--slot", default=None, help="Coordinate slot (e.g. A1); auto-picks next free slot if omitted")
    p_add.add_argument("--date-made", default=None, help="Date made (YYYY-MM-DD)")
    p_add.add_argument("--expires", default=None, help="Expiration date (YYYY-MM-DD)")
    p_add.add_argument("--contents", default=None, help="Contents notes")
    p_add.add_argument("--aliquots", type=int, default=1, help="Number of sequential aliquots to place")
    p_add.add_argument("--maker", default=None, help="Maker user_id or initials (defaults to set-once active user)")
    p_add.add_argument("--owner", default=None, help="Current steward user_id or initials (defaults to maker/active user)")
    p_add.add_argument("--communal", dest="communal", action="store_true", default=None, help="Mark tube as shared communal lab stock")
    p_add.add_argument("--no-communal", dest="communal", action="store_false", help="Mark tube as personal stock")
    p_add.add_argument("--field", action="append", default=[], metavar="KEY=VALUE", help="Custom metadata field (repeatable)")
    p_add.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_add.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_add.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_add)

    p_list = tube_sub.add_parser("list", parents=[common], help="List tubes filtered by freezer, box, type, or status")
    p_list.add_argument("--freezer", default=None, help="Filter by freezer location")
    p_list.add_argument("--box-label", default=None, help="Filter by box label")
    p_list.add_argument("--type", dest="sample_type", default=None, help="Filter by sample type")
    p_list.add_argument("--status", default=None, help="Filter by status")
    p_list.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_list.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_list)

    p_search = tube_sub.add_parser("search", parents=[common], help="Search tubes across names, aliases, cycles, linked sequences/proteins, and custom fields")
    p_search.add_argument("query_pos", nargs="?", default="", help="Free-text query (matches name, aliases, linked proteins/sequences, composition, custom fields, ref #)")
    p_search.add_argument("--query", dest="query_flag", default=None, help="Optional explicit free-text query")
    p_search.add_argument("--seq-query", default=None, help="Substring query within sequence or linked protein/construct")
    p_search.add_argument("--cycle", default=None, help="Filter by cycle number")
    p_search.add_argument("--type", dest="sample_type", default=None, help="Filter by sample type")
    p_search.add_argument("--protein-type", default=None, help="Filter by protein subtype")
    p_search.add_argument("--box-label", default=None, help="Filter by box label")
    p_search.add_argument("--freezer", default=None, help="Filter by freezer location")
    p_search.add_argument("--status", default=None, help="Filter by status")
    p_search.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_search.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_search)

    p_cons = tube_sub.add_parser("consume", parents=[common], help="Consume volume from a tube and increment freeze-thaw counter")
    p_cons.add_argument("--tube-id", required=True, help="Tube ID")
    p_cons.add_argument("--amount", required=True, help="Volume consumed (number or with unit, e.g. '10 uL', '50 nL')")
    p_cons.add_argument("--unit", default=None, help="Volume unit (nL, uL, mL, L)")
    p_cons.add_argument("--no-freeze-thaw", action="store_true", help="Do not increment freeze-thaw count")
    p_cons.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_cons.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_cons)

    p_move = tube_sub.add_parser("move", parents=[common], help="Relocate a tube to another slot or box")
    p_move.add_argument("--tube-id", required=True, help="Tube ID")
    p_move.add_argument("--to-box", default=None, help="Destination box ID or label (defaults to current box)")
    p_move.add_argument("--to-slot", required=True, help="Destination grid coordinate (e.g. C5)")
    p_move.add_argument("--to-freezer", default=None, help="Optional new freezer location override")
    p_move.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_move.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_move)

    p_exp = tube_sub.add_parser("export-excel", parents=[common], help="Export full inventory (all boxes & visual maps) to Excel")
    p_exp.add_argument("-o", "--output", default="tube_inventory_export.xlsx", help="Output .xlsx path")
    p_exp.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    _add_json_flags(p_exp)
    p_exp.add_argument("--db", default=None, help="Optional SQLite resource registry path")

    p_map = tube_sub.add_parser("box-map", parents=[common], help="Render an ASCII coordinate map of a freezer box")
    p_map.add_argument("--box", dest="box_ref", required=True, help="Box ID or box label")
    p_map.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    _add_json_flags(p_map)

    p_impx = tube_sub.add_parser("import-excel", parents=[common], help="Import/update boxes, tubes & custom columns from an Excel sheet")
    p_impx.add_argument("-i", "--input", required=True, help="Input .xlsx file path")
    p_impx.add_argument("--conflict", choices=["skip", "overwrite", "upsert", "error"], default="skip", help="Conflict policy (default: skip; pass upsert/overwrite to update existing tubes)")
    p_impx.add_argument("--auto-register-seqs", action="store_true", help="Auto-upsert sequences and proteins into registry DB")
    p_impx.add_argument("--sync-eln", action="store_true", help="Also sync imported rows into the ELN SQLite database")
    p_impx.add_argument("--eln-db", default=None, help="Optional ELN SQLite store path (implies ELN sync)")
    p_impx.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_impx.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_impx)

    p_synx = tube_sub.add_parser("sync-excel", parents=[common], help="Update databases directly from an edited Excel sheet")
    p_synx.add_argument("-i", "--input", required=True, help="Updated .xlsx file path")
    p_synx.add_argument("--conflict", choices=["skip", "overwrite", "upsert", "error"], default="skip", help="Conflict policy (default: skip; pass upsert/overwrite to update existing tubes)")
    p_synx.add_argument("--auto-register-seqs", dest="auto_register_seqs", action="store_true", default=True, help="Auto-upsert sequences/proteins into registry DB (default: True)")
    p_synx.add_argument("--no-auto-register-seqs", dest="auto_register_seqs", action="store_false", help="Skip registry DB upsert")
    p_synx.add_argument("--sync-eln", dest="sync_eln", action="store_true", default=True, help="Sync into ELN SQLite database (default: True)")
    p_synx.add_argument("--no-sync-eln", dest="sync_eln", action="store_false", help="Update JSON + registry DB only")
    p_synx.add_argument("--eln-db", default=None, help="Optional ELN SQLite store path")
    p_synx.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_synx.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_synx)

    p_impd = tube_sub.add_parser("import-dir", parents=[common], help="Recursively ingest a folder of Excel box sheets & General_Reagents")
    p_impd.add_argument("-i", "--input", required=True, help="Input directory containing .xlsx sheets")
    p_impd.add_argument("--conflict", choices=["skip", "overwrite", "upsert", "error"], default="upsert", help="Conflict policy")
    p_impd.add_argument("--auto-register-seqs", action="store_true", help="Auto-upsert sequences/proteins into registry DB")
    p_impd.add_argument("--sync-eln", action="store_true", help="Also sync imported sheets into the ELN SQLite database")
    p_impd.add_argument("--eln-db", default=None, help="Optional ELN SQLite store path (implies ELN sync)")
    p_impd.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_impd.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_impd)

    p_impc = tube_sub.add_parser("import-csv", parents=[common], help="Import tubes from a CSV file")
    p_impc.add_argument("-i", "--input", required=True, help="Input .csv file path")
    p_impc.add_argument("--conflict", choices=["skip", "overwrite", "upsert", "error"], default="skip", help="Conflict policy")
    p_impc.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_impc.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_impc)

    p_expf = tube_sub.add_parser("export-fasta", parents=[common], help="Export sequenced tubes as multi-FASTA for SnapGene/Benchling/ViennaRNA")
    p_expf.add_argument("-o", "--output", "--out", dest="output", default="tubes_export.fasta", help="Output .fasta path")
    p_expf.add_argument("--box-label", default=None, help="Filter by box label")
    p_expf.add_argument("--type", dest="sample_type", default=None, help="Filter by sample type")
    p_expf.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    _add_json_flags(p_expf)

    p_expp = tube_sub.add_parser("export-profile", parents=[common], help="Export tubes in Benchling CSV, Quartzy CSV, or generic_tsv format")
    p_expp.add_argument("--profile", choices=["benchling", "quartzy", "generic_tsv"], default="benchling", help="External ELN / inventory profile")
    p_expp.add_argument("-o", "--output", "--out", dest="output", default="inventory_profile.csv", help="Output .csv or .tsv path")
    p_expp.add_argument("--box-label", default=None, help="Filter by box label")
    p_expp.add_argument("--type", dest="sample_type", default=None, help="Filter by sample type")
    p_expp.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    _add_json_flags(p_expp)

    p_impp = tube_sub.add_parser("import-profile", parents=[common], help="Import tubes from Benchling CSV, Quartzy CSV, or generic_tsv")
    p_impp.add_argument("--profile", choices=["benchling", "quartzy", "generic_tsv"], default="benchling", help="Source external profile")
    p_impp.add_argument("-i", "--input", required=True, help="Input .csv/.tsv path")
    p_impp.add_argument("--conflict", choices=["skip", "overwrite", "upsert", "error"], default="upsert", help="Conflict policy")
    p_impp.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_impp.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_impp)

    p_bc = tube_sub.add_parser("bench-card", parents=[common], help="Format a copy-ready Markdown or text Bench Card for a tube")
    p_bc.add_argument("--query", default="", help="Query string to locate tube")
    p_bc.add_argument("--tube-id", default=None, help="Exact tube_id (optional)")
    p_bc.add_argument("--format", choices=["markdown", "text"], default="markdown", help="Output format")
    p_bc.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_bc.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    _add_json_flags(p_bc)

    p_ql = tube_sub.add_parser("quick-log", parents=[common], help="Guided interactive benchtop logger reusing set-once owner & last box defaults")
    p_ql.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_ql.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_ql.add_argument("--config", default=None, help="Optional user_config.json path")
    p_ql.add_argument("--create-box", action="store_true", help="Create missing box without confirmation")
    p_ql.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_ql)

    p_cl = tube_sub.add_parser("clone", parents=[common], help="Duplicate an existing tube into the next free slot with overrides")
    p_cl.add_argument("--tube-id", required=True, help="Source tube ID")
    p_cl.add_argument("--to-slot", default=None, help="Optional explicit destination slot")
    p_cl.add_argument("--cycle", default=None, help="Override cycle number")
    p_cl.add_argument("--notes", default=None, help="Override notes")
    p_cl.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_cl.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_cl)

    p_al = tube_sub.add_parser("alerts", parents=[common], help="Scan inventory for expired, expiring, low-volume, F/T, duplicate, and alumni handoff alerts")
    p_al.add_argument("--low-vol", type=float, default=15.0, help="Low-volume threshold in uL (default: 15.0)")
    p_al.add_argument("--days", type=int, default=30, help="Lookahead window for expiring tubes (days)")
    p_al.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_al.add_argument("--db", default=None, help="Optional SQLite lab_users DB path")
    _add_json_flags(p_al)

    p_un = tube_sub.add_parser("undo-import", parents=[common], help="Rollback inventory to the latest pre-import JSON snapshot")
    p_un.add_argument("--inventory", default=None, help="Target JSON inventory path to restore")
    p_un.add_argument("--snapshot-dir", default=None, help="Optional snapshot directory override")
    _add_json_flags(p_un)

    p_undo = tube_sub.add_parser("undo", parents=[common], help="Undo the most recent consume, move, add, quick-log, clone, or seq delete action")
    p_undo.add_argument("--inventory", default=None, help="Target JSON inventory path to restore")
    p_undo.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    p_undo.add_argument("--seq-store", default=None, help="Optional sequences.json store override for undoing seq delete")
    p_undo.add_argument("--snapshot-dir", default=None, help="Optional snapshot directory fallback")
    p_undo.add_argument("--db", default=None, help="Optional SQLite resource registry path")
    p_undo.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    _add_json_flags(p_undo)

    p_im = tube_sub.add_parser("init-manifest", parents=[common], help="Generate a starter boxes_manifest.csv for mass box generation")
    p_im.add_argument("-o", "--output", default="boxes_manifest.csv", help="Output CSV manifest path")
    _add_json_flags(p_im)

    p_lb = tube_sub.add_parser("labels", parents=[common], help="Export Brady/Dymo cryo-label CSV or printable Avery SVG sheet")
    p_lb.add_argument("--format", choices=["csv", "svg"], default="csv", help="Label output format")
    p_lb.add_argument("-o", "--output", default=None, help="Output .csv or .svg path")
    p_lb.add_argument("--box-label", default=None, help="Filter by box label")
    p_lb.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_lb.add_argument("--db", default=None, help="Optional SQLite lab_users DB path")
    _add_json_flags(p_lb)

    p_dl = tube_sub.add_parser("dilute-from-tube", parents=[common], help="Bridge tube stock concentration into C1*V1=C2*V2 working reaction setup")
    p_dl.add_argument("--tube-id", required=True, help="Source tube ID")
    p_dl.add_argument("--target-conc", required=True, help="Target concentration (number or with unit, e.g. '1 uM', '10')")
    p_dl.add_argument("--target-unit", default=None, help="Target concentration unit (defaults to stock unit)")
    p_dl.add_argument("--final-vol-ul", required=True, help="Final reaction volume (uL or unit-suffixed, e.g. '100 uL', '1 mL')")
    p_dl.add_argument("--consume", action="store_true", help="Automatically deduct computed stock volume from tube")
    p_dl.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_dl.add_argument("--audit-log", default=None, help="Optional JSONL audit log override")
    _add_json_flags(p_dl)

    p_vis = tube_sub.add_parser("visualize", parents=[common], help="Generate offline interactive HTML or PNG visual cold-chain map")
    p_vis.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_vis.add_argument("-o", "--output", default="biolabcalc_inventory_map.html", help="Output .html or .png path")
    p_vis.add_argument("--format", choices=["html", "png"], default="html", help="Export format (html zero-dep, png requires [viz])")
    p_vis.add_argument("--box", default=None, help="Box ID or label (for single-box PNG map)")
    p_vis.add_argument("--theme", choices=["minimal-light", "minimal-slate", "bench-paper", "colorblind-safe"], default="minimal-light", help="Theme preset")
    p_vis.add_argument("--colorblind-safe", action="store_true", help="Use Okabe-Ito colorblind-safe palette")
    p_vis.add_argument("--open", dest="open_browser", action="store_true", help="Open output in default browser")
    _add_json_flags(p_vis)

    # 2. `biolabcalc registry ...`
    p_reg = subparsers.add_parser(
        "registry",
        parents=[common],
        help="Offline SQLite reagent, sequence, protein, and buffer composition registry",
    )
    reg_sub = p_reg.add_subparsers(dest="registry_action", help="Registry actions")

    p_ri = reg_sub.add_parser("init", parents=[common], help="Initialize the local offline SQLite registry")
    p_ri.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_ri)

    p_rs = reg_sub.add_parser("seed-acronyms", parents=[common], help="Seed built-in lab acronyms (TBE, TAE, PBS, APS, Laemmli, etc.)")
    p_rs.add_argument("--overwrite", action="store_true", help="Overwrite existing entries matching acronyms")
    p_rs.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rs)

    p_rseq = reg_sub.add_parser("add-seq", parents=[common], help="Register or update a named DNA/RNA/aptamer/primer sequence")
    p_rseq.add_argument("--name", required=True, help="Primary sequence name")
    p_rseq.add_argument("--seq", dest="sequence", required=True, help="Sequence string")
    p_rseq.add_argument("--alt-names", default=None, help="Alternate aliases")
    p_rseq.add_argument("--kind", default="DNA", help="Sequence kind (DNA, RNA, Aptamer, Primer, Plasmid, Protein)")
    p_rseq.add_argument("--cycle", dest="cycle_number", default=None, help="SELEX cycle / round")
    p_rseq.add_argument("--target", default=None, help="Target name")
    p_rseq.add_argument("--ref", dest="ref_id", default=None, help="Reference ID")
    p_rseq.add_argument("--notes", default=None, help="Notes")
    p_rseq.add_argument("--field", action="append", default=[], metavar="KEY=VALUE", help="Custom metadata field (repeatable)")
    p_rseq.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rseq)

    p_rpro = reg_sub.add_parser("add-protein", parents=[common], help="Register or update a named protein entry")
    p_rpro.add_argument("--name", required=True, help="Primary protein name")
    p_rpro.add_argument("--seq", dest="sequence", default=None, help="Amino acid sequence")
    p_rpro.add_argument("--alt-names", default=None, help="Alternate aliases")
    p_rpro.add_argument("--protein-type", default=None, help="Protein type (Enzyme, Antibody, etc.)")
    p_rpro.add_argument("--mw-kda", type=float, default=None, help="Molecular weight (kDa)")
    p_rpro.add_argument("--pi", type=float, default=None, help="Isoelectric point (pI)")
    p_rpro.add_argument("--ext-coeff", type=float, default=None, help="Molar extinction coefficient")
    p_rpro.add_argument("--expression-host", default=None, help="Expression host")
    p_rpro.add_argument("--tag", default=None, help="Affinity tag")
    p_rpro.add_argument("--ref", dest="ref_id", default=None, help="Reference ID")
    p_rpro.add_argument("--notes", default=None, help="Notes")
    p_rpro.add_argument("--field", action="append", default=[], metavar="KEY=VALUE", help="Custom metadata field (repeatable)")
    p_rpro.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rpro)

    p_rres = reg_sub.add_parser("add-resource", parents=[common], help="Register a buffer/reagent with structured scalable components")
    p_rres.add_argument("--name", required=True, help="Resource / buffer name")
    p_rres.add_argument("--category", default="buffer", help="Category (buffer, reagent, enzyme, dye, media)")
    p_rres.add_argument("--alt-names", default=None, help="Alternate aliases")
    p_rres.add_argument("--acronym", default=None, help="Short acronym")
    p_rres.add_argument("--stock-x", type=float, default=None, help="Stock X factor (e.g. 10 for 10X)")
    p_rres.add_argument("--ph", type=float, default=None, help="Target pH")
    p_rres.add_argument("--ph-temp", type=float, default=25.0, help="pH temp (C)")
    p_rres.add_argument("--vendor", default=None, help="Vendor")
    p_rres.add_argument("--catalog-num", default=None, help="Catalog number")
    p_rres.add_argument("--storage-temp", default=None, help="Storage temperature")
    p_rres.add_argument("--notes", default=None, help="Notes")
    p_rres.add_argument("--component", action="append", default=[], metavar="NAME:CONC:UNIT[:MW[:NOTES]]", help="Component recipe row (repeatable)")
    p_rres.add_argument("--field", action="append", default=[], metavar="KEY=VALUE", help="Custom metadata field (repeatable)")
    p_rres.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rres)

    p_rsb = reg_sub.add_parser("scale-buffer", parents=[common], help="Calculate exact masses (g) & volumes (mL) to prepare a buffer at any target volume")
    p_rsb.add_argument("--name", required=True, help="Buffer name or acronym (e.g. '10X TBE')")
    p_rsb.add_argument("--volume-ml", type=float, default=1000.0, help="Target final volume in mL")
    p_rsb.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rsb)

    p_rimp = reg_sub.add_parser("import-legacy-aptamers", parents=[common], help="Read-only import of sequences from a legacy SQLite aptamers DB")
    p_rimp.add_argument("--source-db", required=True, help="Path to external legacy .sqlite3/.db file")
    p_rimp.add_argument("--db", default=None, help="Optional target SQLite registry path")
    _add_json_flags(p_rimp)

    p_rsch = reg_sub.add_parser("search", parents=[common], help="Search unified catalog across acronyms, sequences, proteins, and compositions")
    p_rsch.add_argument("query_pos", nargs="?", default="", help="Free-text query")
    p_rsch.add_argument("--query", dest="query_flag", default=None, help="Optional explicit free-text query")
    p_rsch.add_argument("--category", default=None, help="Filter by category")
    p_rsch.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rsch)

    p_rexp = reg_sub.add_parser("export-catalog", parents=[common], help="Export unified resource catalog to CSV or JSON")
    p_rexp.add_argument("-o", "--output", default="registry_catalog.csv", help="Output .csv or .json path")
    p_rexp.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rexp)

    p_rifa = reg_sub.add_parser("import-fasta", parents=[common], help="Import sequences from single or multi-FASTA file")
    p_rifa.add_argument("-i", "--input", required=True, help="Input .fa/.fasta path")
    p_rifa.add_argument("--type", dest="biomolecule_type", default="DNA", help="Default biomolecule type (DNA, RNA, Aptamer, Protein)")
    p_rifa.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rifa)

    p_rigb = reg_sub.add_parser("import-genbank", parents=[common], help="Import constructs/plasmids from GenBank (.gb/.gbk) file")
    p_rigb.add_argument("-i", "--input", required=True, help="Input .gb/.gbk path")
    p_rigb.add_argument("--type", dest="biomolecule_type", default="Plasmid", help="Default biomolecule type")
    p_rigb.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_rigb)

    # 3. `biolabcalc user ...`
    p_user = subparsers.add_parser(
        "user",
        parents=[common],
        help="Lab researcher profile, set-once identity config, and alumni handoff management",
    )
    user_sub = p_user.add_subparsers(dest="user_action", help="User directory actions")

    p_usm = user_sub.add_parser("set-me", parents=[common], help="Configure your local active researcher profile once")
    p_usm.add_argument("--name", required=True, help="Full name (e.g. 'Researcher One')")
    p_usm.add_argument("--user-id", default=None, help="Explicit user ID slug (auto-derived if omitted)")
    p_usm.add_argument("--initials", default=None, help="Initials (e.g. 'R1')")
    p_usm.add_argument("--email", default=None, help="Lab email (optional)")
    p_usm.add_argument("--role", default=None, help="Lab role (e.g. 'PhD Candidate', 'Postdoc', 'PI')")
    p_usm.add_argument("--default-communal", action="store_true", help="Mark tubes logged by you communal by default")
    p_usm.add_argument("--notes", default=None, help="Notes")
    p_usm.add_argument("--db", default=None, help="Optional SQLite registry path")
    p_usm.add_argument("--config", default=None, help="Optional user_config.json path")
    _add_json_flags(p_usm)

    p_uwho = user_sub.add_parser("whoami", parents=[common], help="Show current active researcher & live SQLite status")
    p_uwho.add_argument("--db", default=None, help="Optional SQLite registry path")
    p_uwho.add_argument("--config", default=None, help="Optional user_config.json path")
    _add_json_flags(p_uwho)

    p_uls = user_sub.add_parser("list", parents=[common], help="List registered lab researchers & alumni status")
    p_uls.add_argument("--active-only", action="store_true", help="Show only active lab members")
    p_uls.add_argument("--alumni-only", action="store_true", help="Show only departed/alumni members")
    p_uls.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_uls)

    p_uml = user_sub.add_parser("mark-left", parents=[common], help="Mark a researcher as Alumni & optionally promote/reassign their tubes")
    p_uml.add_argument("--user", required=True, help="Target user_id, full name, or initials")
    p_uml.add_argument("--date", default=None, help="Departure date YYYY-MM-DD (defaults to today)")
    p_uml.add_argument("--auto-communal", dest="auto_communal", action="store_true", default=True, help="Promote user's tubes to communal access (default: True)")
    p_uml.add_argument("--no-auto-communal", dest="auto_communal", action="store_false", help="Do not promote tubes to communal access")
    p_uml.add_argument("--successor", default=None, help="New steward user_id/name to inherit ownership")
    p_uml.add_argument("--inventory", default=None, help="Optional tube_inventory.json to update cleanly")
    p_uml.add_argument("--db", default=None, help="Optional SQLite registry path")
    p_uml.add_argument("-y", "--yes", action="store_true", help="Confirm alumni status & communal promotion without interactive prompt")
    _add_json_flags(p_uml)

    # 4. Top-level `biolabcalc search ...`
    p_srch = subparsers.add_parser(
        "search",
        parents=[common],
        help="Unified relevance-ranked smart search across tubes, reagents, sequences, proteins, and owners",
    )
    p_srch.add_argument("query_pos", nargs="?", default="", help="Free-text query (name, alias, composition, custom field, ref #)")
    p_srch.add_argument("--query", dest="query_flag", default=None, help="Optional explicit query flag")
    p_srch.add_argument("--owner", default=None, help="Filter by steward user_id, name, or initials")
    p_srch.add_argument("--maker", default=None, help="Filter by original maker user_id, name, or initials")
    p_srch.add_argument("--communal-only", action="store_true", help="Restrict to communal lab stocks")
    p_srch.add_argument("--personal-only", action="store_true", help="Restrict to personal stocks")
    p_srch.add_argument("--active-owners-only", action="store_true", help="Exclude tubes whose current owner left the lab")
    p_srch.add_argument("--left-lab-only", action="store_true", help="Show items owned by alumni who left the lab")
    p_srch.add_argument("--type", dest="sample_type", default=None, help="Filter by category/sample type")
    p_srch.add_argument("--cycle", default=None, help="Filter by SELEX cycle or round")
    p_srch.add_argument("--box-label", default=None, help="Filter physical tubes by box label")
    p_srch.add_argument("--freezer", default=None, help="Filter physical tubes by freezer location")
    p_srch.add_argument("--seq-query", default=None, help="Filter by nucleotide or amino-acid sequence substring")
    p_srch.add_argument("--in-stock-only", action="store_true", help="Exclude depleted or 0-volume tubes")
    p_srch.add_argument("--limit", type=int, default=100, help="Max results to return")
    p_srch.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_srch.add_argument("--db", default=None, help="Optional SQLite registry path")
    _add_json_flags(p_srch)

    # 5. Top-level `biolabcalc pi-summary ...`
    p_pi = subparsers.add_parser(
        "pi-summary",
        parents=[common],
        help="PI cold-chain capacity utilization, alert rollup, and alumni offboarding governance summary",
    )
    p_pi.add_argument("--inventory", default=None, help="Path to JSON inventory state file")
    p_pi.add_argument("--db", default=None, help="Optional SQLite registry/users DB path")
    p_pi.add_argument("--low-vol", type=float, default=15.0, help="Low-volume threshold in uL (default: 15.0)")
    p_pi.add_argument("--days", type=int, default=30, help="Expiration lookahead window in days (default: 30)")
    p_pi.add_argument("--format", choices=["text", "json", "markdown"], default="text", help="Report output format")
    p_pi.add_argument("-o", "--output", default=None, help="Optional output file path")
    _add_json_flags(p_pi)
