"""
Module: biolabcalc.eln.services.inventory_service
Component: Spatial Freezer Hierarchy, 2D Grid Occupancy & End-to-End Sample Lineage Engine
Architectural Role: Core service governing laboratory cold-chain spatial hierarchy
(Room -> Storage Unit -> Rack -> Box -> Tube Slot), 2D box grid slot occupancy management,
tube relocation with immutable audit logging, and graph-based upstream sample lineage resolution.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import logging
import math
import os
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from .audit_service import get_audit_service
from .campaign_service import get_campaign_service
from .fplc_service import get_fplc_service
from .sequence_service import get_sequence_service
from ..storage.sqlite_store import SQLiteStore, get_sqlite_store
from ..svg_sanitizer import escape_formula_cell
from ...inventory_analytics import (
    compute_burndown_forecast,
    compute_expiry_horizon,
    compute_freezer_fossil_heatmap,
    compute_freeze_thaw_risk_matrix,
    render_analytics_svg_bundle,
)
from ...inventory_visualizer import (
    build_visual_snapshot,
    compute_tube_volume_gauge,
    normalize_unit_type,
    render_inventory_workbench_html,
    resolve_container_asset,
    resolve_unit_asset,
)
from ...lab_profiles import (
    VALID_QUANTITY_MODES,
    VALID_QUANTITY_PRECISIONS,
    get_builtin_lab_profile,
    list_builtin_lab_profiles,
)
from ...lab_users import list_users
from ...resource_registry import LabResourceRegistry, _find_acronym_spec, parse_aliases
from ...tube_inventory import (
    FreezerBoxSpec,
    TubeInventory as CoreTubeInventory,
    TubeRecord as CoreTubeRecord,
    _atomic_write_text,
    enrich_from_registry,
    normalize_storage_buffer_fields,
    normalize_volume_unit,
    parse_reagent_shorthand,
    resolve_box_dimensions,
    sequence_links_match,
    text_matches_lab_query,
)


@dataclass
class Room:
    """
    Physical room or facility location.

    Architectural Role: Top-level spatial boundary for storage units.
    """

    room_id: str
    name: str
    building: str
    floor: str

    def to_dict(self) -> Dict[str, Any]:
        """Serialize room to dictionary."""
        return asdict(self)


@dataclass
class StorageUnit:
    """
    Cold-chain temperature unit (-80C, -20C, 4C, LN2, ambient).

    Architectural Role: Governs storage units housed within physical laboratory rooms.
    """

    unit_id: str
    room_id: str
    name: str
    unit_type: str  # -80C, -20C, 4C, LN2, ambient
    model_number: str

    def to_dict(self) -> Dict[str, Any]:
        """Serialize unit to dictionary."""
        return asdict(self)


@dataclass
class Rack:
    """
    Sub-compartment rack or shelf within a storage unit.

    Architectural Role: Intermediate physical grouping holding multiple freezer storage boxes.
    """

    rack_id: str
    unit_id: str
    name: str
    shelf_level: int

    def to_dict(self) -> Dict[str, Any]:
        """Serialize rack to dictionary."""
        return asdict(self)


@dataclass
class Box:
    """
    2D coordinate cryogenic, half-box, tray, or general_reagents storage container.

    Architectural Role: Defines 2D grid slot coordinate boundaries (e.g. A1-I9, half-box 5x9, trays 4x6/6x8/8x12) or general reagent storage.
    """

    box_id: str
    rack_id: str
    name: str
    box_type: str  # 9x9, 10x10, 5x9 (half-box), 4x6/6x8/8x12 (trays), general_reagents
    row_count: int
    col_count: int
    temperature_target: str
    box_label: Optional[str] = None
    color_tag: str = "blue"
    tube_type: Optional[str] = None
    description: str = ""

    def __post_init__(self) -> None:
        if not self.box_label:
            self.box_label = self.name
        self.color_tag = (self.color_tag or "blue").lower()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize box to dictionary."""
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Box":
        """Backward-compatible deserialization from SQLite or JSON dicts."""
        norm_type, norm_rows, norm_cols = resolve_box_dimensions(
            box_type=str(data.get("box_type") or "9x9"),
            rows=data.get("row_count"),
            cols=data.get("col_count"),
        )
        return cls(
            box_id=str(data["box_id"]),
            rack_id=str(data.get("rack_id") or "RACK-A"),
            name=str(data.get("name") or data.get("box_label") or "Box"),
            box_type=norm_type,
            row_count=norm_rows,
            col_count=norm_cols,
            temperature_target=str(data.get("temperature_target") or "-80C"),
            box_label=data.get("box_label") or data.get("name"),
            color_tag=str(data.get("color_tag") or "blue"),
            tube_type=data.get("tube_type"),
            description=str(data.get("description") or ""),
        )


@dataclass
class Tube:
    """
    Individual sample tube or general reagent bottle placed in inventory.

    Architectural Role: Sample entity recording lineage pointers, volume, concentration, composition, and location.
    """

    tube_id: str
    barcode: str
    sample_name: str
    box_id: str
    slot: str  # e.g. 'A1', 'B4', 'I9', or bottle label for general_reagents
    volume_ul: float
    concentration_mg_ml: Optional[float] = None
    construct_id: Optional[str] = None
    pool_id: Optional[str] = None
    daily_entry_id: Optional[str] = None
    campaign_id: Optional[str] = None
    nanodrop_id: Optional[str] = None
    notes: str = ""
    created_by: str = "unknown"
    created_at: str = ""
    updated_at: str = ""
    sample_type: Optional[str] = None
    alt_names: List[str] = field(default_factory=list)
    sequence_ref: Optional[str] = None
    sequence: Optional[str] = None
    cycle_number: Optional[str] = None
    concentration_value: Optional[float] = None
    concentration_unit: Optional[str] = None
    volume_unit: str = "uL"
    initial_volume_ul: Optional[float] = None
    mw_da: Optional[float] = None
    molecular_weight_kda: Optional[float] = None
    length_bp: Optional[int] = None
    date_made: Optional[str] = None
    expiration_date: Optional[str] = None
    contents: Optional[str] = None
    buffer_or_solvent: Optional[str] = None
    composition_summary: Optional[str] = None
    composition_json: Optional[str] = None
    protein_type: Optional[str] = None
    prep_scale: Optional[str] = None
    is_large_scale: Optional[bool] = None
    is_purified_single_band: Optional[bool] = None
    ph: Optional[float] = None
    ph_temp_c: Optional[float] = None
    tube_type: Optional[str] = None
    is_commercial: Optional[bool] = None
    vendor: Optional[str] = None
    reference_number: Optional[str] = None
    lot_number: Optional[str] = None
    modifiers: Dict[str, Any] = field(default_factory=dict)
    custom_fields: Dict[str, Any] = field(default_factory=dict)
    freeze_thaw_cycles: int = 0
    max_freeze_thaw: Optional[int] = None
    status: str = "Active"
    version: int = 1
    deleted_at: Optional[str] = None
    quantity_mode: str = "volume_ul"
    quantity_precision: str = "exact"
    layout_geometry: Optional[str] = None

    def __post_init__(self) -> None:
        self.volume_unit = normalize_volume_unit(self.volume_unit)
        buf, comp, ph_val, ph_temp = normalize_storage_buffer_fields(
            self.buffer_or_solvent,
            self.composition_summary,
            self.ph,
            self.ph_temp_c,
        )
        self.buffer_or_solvent = buf
        self.composition_summary = comp
        self.ph = ph_val
        self.ph_temp_c = ph_temp

    def to_dict(self) -> Dict[str, Any]:
        """Serialize tube to dictionary."""
        d = dict(self.__dict__)
        d["alt_names"] = list(self.alt_names)
        d["modifiers"] = dict(self.modifiers) if self.modifiers else {}
        d["custom_fields"] = dict(self.custom_fields) if self.custom_fields else {}
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Tube":
        """Backward-compatible deserialization from SQLite or JSON dicts."""
        raw_alts = data.get("alt_names") or []
        alts = list(parse_aliases(raw_alts)) if isinstance(raw_alts, (str, list, tuple)) else []
        raw_mods = data.get("modifiers") or {}
        raw_cf = data.get("custom_fields") or {}
        vol_ul = float(data.get("volume_ul") if data.get("volume_ul") is not None else 0.0)
        return cls(
            tube_id=str(data["tube_id"]),
            barcode=str(data.get("barcode") or ""),
            sample_name=str(data.get("sample_name") or ""),
            box_id=str(data.get("box_id") or ""),
            slot=str(data.get("slot") or ""),
            volume_ul=vol_ul,
            concentration_mg_ml=data.get("concentration_mg_ml"),
            construct_id=data.get("construct_id"),
            pool_id=data.get("pool_id"),
            daily_entry_id=data.get("daily_entry_id"),
            campaign_id=data.get("campaign_id"),
            nanodrop_id=data.get("nanodrop_id"),
            notes=str(data.get("notes") or ""),
            created_by=str(data.get("created_by") or "unknown"),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            sample_type=data.get("sample_type"),
            alt_names=alts,
            sequence_ref=data.get("sequence_ref"),
            sequence=data.get("sequence"),
            cycle_number=data.get("cycle_number"),
            concentration_value=data.get("concentration_value"),
            concentration_unit=data.get("concentration_unit"),
            volume_unit=str(data.get("volume_unit") or "uL"),
            initial_volume_ul=data.get("initial_volume_ul") if data.get("initial_volume_ul") is not None else vol_ul,
            mw_da=data.get("mw_da"),
            molecular_weight_kda=data.get("molecular_weight_kda"),
            length_bp=data.get("length_bp"),
            date_made=data.get("date_made"),
            expiration_date=data.get("expiration_date"),
            contents=data.get("contents"),
            buffer_or_solvent=data.get("buffer_or_solvent"),
            composition_summary=data.get("composition_summary"),
            composition_json=data.get("composition_json"),
            protein_type=data.get("protein_type"),
            prep_scale=data.get("prep_scale"),
            is_large_scale=data.get("is_large_scale"),
            is_purified_single_band=data.get("is_purified_single_band"),
            ph=data.get("ph"),
            ph_temp_c=data.get("ph_temp_c"),
            tube_type=data.get("tube_type"),
            is_commercial=data.get("is_commercial"),
            vendor=data.get("vendor"),
            reference_number=data.get("reference_number"),
            lot_number=data.get("lot_number"),
            modifiers=dict(raw_mods) if isinstance(raw_mods, dict) else {},
            custom_fields=dict(raw_cf) if isinstance(raw_cf, dict) else {},
            freeze_thaw_cycles=int(data.get("freeze_thaw_cycles") or 0),
            max_freeze_thaw=data.get("max_freeze_thaw"),
            status=str(data.get("status") or "Active"),
            version=int(data.get("version") or 1),
            deleted_at=data.get("deleted_at"),
            quantity_mode=str(data.get("quantity_mode") or "volume_ul"),
            quantity_precision=str(data.get("quantity_precision") or "exact"),
            layout_geometry=data.get("layout_geometry"),
        )

    def to_core_record(
        self,
        box: Optional[Box] = None,
        freezer_location: Optional[str] = None,
        rack_or_shelf: Optional[str] = None,
    ) -> CoreTubeRecord:
        conc_val = self.concentration_value
        conc_unit = self.concentration_unit
        if conc_val is None and self.concentration_mg_ml is not None:
            conc_val = self.concentration_mg_ml
            conc_unit = "mg/mL"
        return CoreTubeRecord(
            tube_id=self.tube_id,
            sample_name=self.sample_name,
            sample_type=self.sample_type,
            alt_names=tuple(self.alt_names),
            sequence_ref=self.sequence_ref,
            sequence=self.sequence,
            cycle_number=self.cycle_number,
            box_id=self.box_id,
            box_label=(box.box_label or box.name) if box else None,
            box_color=box.color_tag if box else None,
            freezer_location=freezer_location or (box.temperature_target if box else None),
            rack_or_shelf=rack_or_shelf,
            slot=self.slot,
            barcode=self.barcode,
            tube_type=self.tube_type or (box.tube_type if box else None),
            volume_ul=self.volume_ul,
            initial_volume_ul=self.initial_volume_ul,
            volume_unit=self.volume_unit or "uL",
            concentration_value=conc_val,
            concentration_unit=conc_unit,
            mw_da=self.mw_da,
            molecular_weight_kda=self.molecular_weight_kda,
            length_bp=self.length_bp,
            composition_summary=self.composition_summary,
            composition_json=self.composition_json,
            buffer_or_solvent=self.buffer_or_solvent,
            ph=self.ph,
            ph_temp_c=self.ph_temp_c,
            protein_type=self.protein_type,
            prep_scale=self.prep_scale,
            is_large_scale=self.is_large_scale,
            is_purified_single_band=self.is_purified_single_band,
            is_commercial=self.is_commercial,
            vendor=self.vendor,
            reference_number=self.reference_number,
            lot_number=self.lot_number,
            date_made=self.date_made,
            expiration_date=self.expiration_date,
            freeze_thaw_cycles=self.freeze_thaw_cycles,
            max_freeze_thaw=self.max_freeze_thaw,
            contents=self.contents,
            owner=self.created_by,
            notes=self.notes,
            modifiers=tuple(self.modifiers.items()),
            custom_fields=tuple(self.custom_fields.items()),
            status=self.status,
        )


class VersionConflictError(Exception):
    """Raised when an optimistic-locking tube update fails due to stale version."""

    def __init__(self, tube_id: str, expected_version: int, current_version: int, current_tube: Dict[str, Any]) -> None:
        self.tube_id = tube_id
        self.expected_version = expected_version
        self.current_version = current_version
        self.current_tube = current_tube
        super().__init__(
            f"Version conflict on tube '{tube_id}': expected v{expected_version}, current v{current_version}"
        )


class InventoryService:
    """
    Service managing multi-tier freezer spatial hierarchy, 2D box grid occupancy, and sample lineage.

    Architectural Role: Orchestrates Room -> StorageUnit -> Rack -> Box -> Tube navigation,
    slot occupancy collision checks, audited tube movements, and graph-based lineage resolution.
    """

    def __init__(self, storage_path: Optional[str] = None, store: Optional[SQLiteStore] = None) -> None:
        """
        Initialize inventory service with SQLite persistence, restoring or seeding spatial infrastructure.
        """
        self._lock = threading.RLock()
        self._rooms: Dict[str, Room] = {}
        self._units: Dict[str, StorageUnit] = {}
        self._racks: Dict[str, Rack] = {}
        self._boxes: Dict[str, Box] = {}
        self._tubes: Dict[str, Tube] = {}
        self._audit_service = get_audit_service()
        self._campaign_service = get_campaign_service()
        self._fplc_service = get_fplc_service()
        self._sequence_service = get_sequence_service()
        self._storage_path = storage_path or os.environ.get("BIOLABCALC_INVENTORY_STORE")
        self._explicit_store = store is not None
        self._batch_autosave_depth = 0
        self._store = store or get_sqlite_store()
        self._last_data_version = self._store.data_version()
        self._reload_from_store()

        if self._storage_path and os.path.exists(self._storage_path):
            self.load_state(self._storage_path)
        elif self._is_brand_new_empty_db(self._store):
            self._seed_standard_freezer_infrastructure()

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[None]:
        """Run multi-step inventory writes inside a single atomic SQLite transaction."""
        store = self._sync_store()
        with store.transaction():
            yield

    @staticmethod
    def _is_non_grid_box(box: Box) -> bool:
        btype = (box.box_type or "").strip().lower()
        return btype in (
            "general_reagents",
            "shelf",
            "fridge",
            "cabinet",
            "ln2_cane",
            "freeform_shelf",
            "desiccator",
            "bulk_rack",
        )

    def _is_brand_new_empty_db(self, store: SQLiteStore) -> bool:
        """Return True only when both RAM caches and persisted SQLite inventory tables are empty."""
        if self._rooms or self._units or self._racks or self._boxes or self._tubes:
            return False
        for etype in ("inventory_room", "inventory_unit", "inventory_rack", "inventory_box", "inventory_tube"):
            if store.list_entities(etype):
                return False
        return True

    def _sync_store(self) -> SQLiteStore:
        if self._explicit_store:
            cur_dv = self._store.data_version()
            if cur_dv != getattr(self, "_last_data_version", cur_dv):
                self._last_data_version = cur_dv
                self._reload_from_store()
            return self._store
        current = get_sqlite_store()
        cur_dv = current.data_version()
        if current is not self._store or cur_dv != getattr(self, "_last_data_version", None):
            self._store = current
            self._last_data_version = cur_dv
            self._reload_from_store()
            if self._is_brand_new_empty_db(self._store):
                self._seed_standard_freezer_infrastructure()
        return self._store

    def _reload_from_store(self) -> None:
        logger = logging.getLogger(__name__)
        new_rooms: Dict[str, Room] = {}
        new_units: Dict[str, StorageUnit] = {}
        new_racks: Dict[str, Rack] = {}
        new_boxes: Dict[str, Box] = {}
        new_tubes: Dict[str, Tube] = {}
        try:
            for r_data in self._store.list_entities("inventory_room"):
                r = Room(**r_data)
                new_rooms[r.room_id] = r
            for u_data in self._store.list_entities("inventory_unit"):
                u = StorageUnit(**u_data)
                new_units[u.unit_id] = u
            for rk_data in self._store.list_entities("inventory_rack"):
                rk = Rack(**rk_data)
                new_racks[rk.rack_id] = rk
            for b_data in self._store.list_entities("inventory_box"):
                b = Box.from_dict(b_data)
                new_boxes[b.box_id] = b
            for t_data in self._store.list_entities("inventory_tube"):
                t = Tube.from_dict(t_data)
                new_tubes[t.tube_id] = t
        except Exception as exc:
            logger.exception("Failed to reload inventory state from SQLiteStore: %s", exc)
            raise
        self._rooms = new_rooms
        self._units = new_units
        self._racks = new_racks
        self._boxes = new_boxes
        self._tubes = new_tubes

    def _persist_all_to_store(self) -> None:
        rows: List[Tuple[str, str, Dict[str, Any]]] = []
        for r in self._rooms.values():
            rows.append(("inventory_room", r.room_id, r.to_dict()))
        for u in self._units.values():
            rows.append(("inventory_unit", u.unit_id, u.to_dict()))
        for rk in self._racks.values():
            rows.append(("inventory_rack", rk.rack_id, rk.to_dict()))
        for b in self._boxes.values():
            rows.append(("inventory_box", b.box_id, b.to_dict()))
        for t in self._tubes.values():
            rows.append(("inventory_tube", t.tube_id, t.to_dict()))
        if rows:
            with self._store.transaction():
                self._store.put_entities_bulk(rows)

    def _auto_save(self) -> None:
        if self._storage_path and self._batch_autosave_depth == 0:
            self.save_state(self._storage_path)

    def export_state_dict(self) -> Dict[str, Any]:
        with self._lock:
            self._sync_store()
            return {
                "rooms": [r.to_dict() for r in self._rooms.values()],
                "units": [u.to_dict() for u in self._units.values()],
                "racks": [rk.to_dict() for rk in self._racks.values()],
                "boxes": [b.to_dict() for b in self._boxes.values()],
                "tubes": [t.to_dict() for t in self._tubes.values()],
            }

    def import_state_dict(self, state: Dict[str, Any]) -> None:
        with self._lock:
            store = self._sync_store()
            with self._transaction():
                for r_data in state.get("rooms", []):
                    r = Room(**r_data)
                    self._rooms[r.room_id] = r
                    store.put_entity("inventory_room", r.room_id, r.to_dict())
                for u_data in state.get("units", []):
                    u = StorageUnit(**u_data)
                    self._units[u.unit_id] = u
                    store.put_entity("inventory_unit", u.unit_id, u.to_dict())
                for rk_data in state.get("racks", []):
                    rk = Rack(**rk_data)
                    self._racks[rk.rack_id] = rk
                    store.put_entity("inventory_rack", rk.rack_id, rk.to_dict())
                for b_data in state.get("boxes", []):
                    b = Box.from_dict(b_data)
                    self._boxes[b.box_id] = b
                    store.put_entity("inventory_box", b.box_id, b.to_dict())
                for t_data in state.get("tubes", []):
                    t = Tube.from_dict(t_data)
                    self._tubes[t.tube_id] = t
                    store.put_entity("inventory_tube", t.tube_id, t.to_dict())

    def save_state(self, filepath: Optional[str] = None) -> str:
        """Persist inventory state atomically to disk."""
        target_path = filepath or self._storage_path or os.path.expanduser("~/.biolabcalc/inventory.json")
        data = self.export_state_dict()
        return _atomic_write_text(target_path, json.dumps(data, indent=2), prefix=".tmp_inv_")

    def load_state(self, filepath: Optional[str] = None) -> bool:
        """Load inventory state from disk."""
        target_path = filepath or self._storage_path or os.path.expanduser("~/.biolabcalc/inventory.json")
        if not os.path.exists(target_path) or os.path.getsize(target_path) == 0:
            return False
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.import_state_dict(data)
            return True
        except Exception:
            return False

    def _seed_standard_freezer_infrastructure(self) -> None:
        """
        Pre-seed baseline freezer spatial hierarchy: Room 402 -> -80C Freezer 1 -> Rack A -> Box-T7RNAP (9x9).

        """
        room = Room(room_id="ROOM-402", name="Bioprocessing Suite 402", building="BioSciences South", floor="4")
        self._rooms[room.room_id] = room

        unit = StorageUnit(
            unit_id="UNIT-FREEZER-80-01",
            room_id=room.room_id,
            name="-80°C Ultra-Low Freezer #1",
            unit_type="-80C",
            model_number="Thermo Forma 88000",
        )
        self._units[unit.unit_id] = unit

        rack = Rack(rack_id="RACK-A", unit_id=unit.unit_id, name="Rack Alpha - Shelf 2", shelf_level=2)
        self._racks[rack.rack_id] = rack

        box = Box(
            box_id="BOX-T7RNAP-01",
            rack_id=rack.rack_id,
            name="Purified T7 RNA Polymerase Stocks",
            box_type="9x9",
            row_count=9,
            col_count=9,
            temperature_target="-80C",
        )
        self._boxes[box.box_id] = box

        # Seed initial tube
        now_iso = datetime.now(timezone.utc).isoformat()
        tube = Tube(
            tube_id="TUBE-T7RNAP-001",
            barcode="BC-T7-0001",
            sample_name="T7RNAP Fraction Pool Eluate",
            box_id=box.box_id,
            slot="A1",
            volume_ul=1000.0,
            concentration_mg_ml=2.85,
            construct_id="pET-28a-T7RNAP",
            pool_id="POOL-RUN-01-B4-B8",
            daily_entry_id="ENTRY-CMP-001-D3-0001",
            campaign_id="CMP-001",
            notes="Reference stock aliquot in 50% glycerol storage buffer.",
            created_by="pi_admin",
            created_at=now_iso,
            updated_at=now_iso,
        )
        self._tubes[tube.tube_id] = tube
        self._persist_all_to_store()

    # -------------------------------------------------------------------------
    # SPATIAL HIERARCHY NAVIGATION
    # -------------------------------------------------------------------------

    def create_room(self, name: str, building: str, floor: str) -> Room:
        """Create a room."""
        with self._lock:
            store = self._sync_store()
            room_id = f"ROOM-{uuid.uuid4().hex[:6].upper()}"
            room = Room(room_id=room_id, name=name, building=building, floor=floor)
            self._rooms[room_id] = room
            store.put_entity("inventory_room", room_id, room.to_dict())
            self._auto_save()
            return room

    def create_storage_unit(self, room_id: str, name: str, unit_type: str, model_number: str = "") -> StorageUnit:
        """Create a storage unit (-80C, -20C, 4C, LN2)."""
        with self._lock:
            store = self._sync_store()
            if room_id not in self._rooms:
                raise KeyError(f"Room '{room_id}' not found.")
            unit_id = f"UNIT-{uuid.uuid4().hex[:6].upper()}"
            unit = StorageUnit(unit_id=unit_id, room_id=room_id, name=name, unit_type=unit_type, model_number=model_number)
            self._units[unit_id] = unit
            store.put_entity("inventory_unit", unit_id, unit.to_dict())
            self._auto_save()
            return unit

    def create_rack(self, unit_id: str, name: str, shelf_level: int = 1) -> Rack:
        """Create a rack/shelf."""
        with self._lock:
            store = self._sync_store()
            if unit_id not in self._units:
                raise KeyError(f"Storage unit '{unit_id}' not found.")
            rack_id = f"RACK-{uuid.uuid4().hex[:6].upper()}"
            rack = Rack(rack_id=rack_id, unit_id=unit_id, name=name, shelf_level=shelf_level)
            self._racks[rack_id] = rack
            store.put_entity("inventory_rack", rack_id, rack.to_dict())
            self._auto_save()
            return rack

    def create_box(
        self,
        rack_id: str,
        name: str,
        box_type: str = "9x9",
        temperature_target: str = "-80C",
        box_label: Optional[str] = None,
        color_tag: str = "blue",
        tube_type: Optional[str] = None,
        description: str = "",
        row_count: Optional[int] = None,
        col_count: Optional[int] = None,
    ) -> Box:
        """
        Create a 2D grid storage box (9x9, 10x10, half-box 5x9/5x10, tray 4x6/6x8/8x12/16x24, or general_reagents).
        """
        with self._lock:
            store = self._sync_store()
            if rack_id not in self._racks:
                raise KeyError(f"Rack '{rack_id}' not found.")

            norm_type, rows, cols = resolve_box_dimensions(
                box_type=box_type,
                rows=row_count,
                cols=col_count,
            )
            box_id = f"BOX-{uuid.uuid4().hex[:6].upper()}"
            box = Box(
                box_id=box_id,
                rack_id=rack_id,
                name=name,
                box_type=norm_type,
                row_count=rows,
                col_count=cols,
                temperature_target=temperature_target,
                box_label=box_label or name,
                color_tag=color_tag,
                tube_type=tube_type,
                description=description,
            )
            self._boxes[box_id] = box
            store.put_entity("inventory_box", box_id, box.to_dict())
            self._auto_save()
            return box

    def get_full_hierarchy(self) -> List[Dict[str, Any]]:
        """
        Return the complete nested spatial hierarchy tree (Room -> Unit -> Rack -> Box).

        Return Type: List[Dict[str, Any]]
        """
        with self._lock:
            self._sync_store()
            hierarchy: List[Dict[str, Any]] = []
            for room in self._rooms.values():
                r_dict = room.to_dict()
                r_dict["units"] = []
                for unit in [u for u in self._units.values() if u.room_id == room.room_id]:
                    u_dict = unit.to_dict()
                    u_dict["racks"] = []
                    for rack in [rk for rk in self._racks.values() if rk.unit_id == unit.unit_id]:
                        rk_dict = rack.to_dict()
                        rk_dict["boxes"] = [b.to_dict() for b in self._boxes.values() if b.rack_id == rack.rack_id]
                        u_dict["racks"].append(rk_dict)
                    r_dict["units"].append(u_dict)
                hierarchy.append(r_dict)
            return hierarchy

    # -------------------------------------------------------------------------
    # 2D BOX GRID OCCUPANCY MANAGEMENT
    # -------------------------------------------------------------------------

    @staticmethod
    def _validate_slot(slot: str, max_rows: int, max_cols: int) -> str:
        """
        Validate and normalize coordinate string (e.g. 'a1' -> 'A1').

        """
        slot_clean = slot.strip().upper()
        match = re.match(r"^([A-Z])(\d+)$", slot_clean)
        if not match:
            raise ValueError(f"Invalid coordinate format '{slot}'. Must be letter row + number col (e.g. A1, I9).")

        row_letter, col_num_str = match.groups()
        row_idx = ord(row_letter) - ord("A")
        col_idx = int(col_num_str) - 1

        if not (0 <= row_idx < max_rows):
            raise ValueError(f"Row '{row_letter}' is out of bounds for box with {max_rows} rows.")
        if not (0 <= col_idx < max_cols):
            raise ValueError(f"Column '{col_num_str}' is out of bounds for box with {max_cols} columns.")

        return f"{row_letter}{col_num_str}"

    def get_box_grid(self, box_id: str) -> Dict[str, Any]:
        """
        Generate 2D matrix of box slots showing occupancy, tube details, and percentage full.

        Parameter box_id (str): Target box ID.
        Return Type: Dict[str, Any]
        """
        with self._lock:
            self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")

            # Find all tubes residing in this box
            box_tubes = {t.slot: t for t in self._tubes.values() if t.box_id == box_id}

            row_letters = [chr(ord("A") + r) for r in range(box.row_count)]
            col_numbers = list(range(1, box.col_count + 1))

            grid: List[List[Dict[str, Any]]] = []
            occupied_count = 0

            for r_letter in row_letters:
                row_slots: List[Dict[str, Any]] = []
                for c_num in col_numbers:
                    slot_coord = f"{r_letter}{c_num}"
                    tube = box_tubes.get(slot_coord)
                    if tube:
                        occupied_count += 1
                        row_slots.append(
                            {
                                "slot": slot_coord,
                                "status": "occupied",
                                "tube": {
                                    "tube_id": tube.tube_id,
                                    "barcode": tube.barcode,
                                    "sample_name": tube.sample_name,
                                    "sample_type": tube.sample_type,
                                    "alt_names": list(tube.alt_names),
                                    "cycle_number": tube.cycle_number,
                                    "concentration_mg_ml": tube.concentration_mg_ml,
                                    "concentration_value": tube.concentration_value,
                                    "concentration_unit": tube.concentration_unit,
                                    "volume_ul": tube.volume_ul,
                                    "volume_unit": tube.volume_unit,
                                    "buffer_or_solvent": tube.buffer_or_solvent,
                                    "composition_summary": tube.composition_summary,
                                    "ph": tube.ph,
                                    "ph_temp_c": tube.ph_temp_c,
                                    "custom_fields": dict(tube.custom_fields),
                                    "tube_status": tube.status,
                                    "construct_id": tube.construct_id,
                                },
                            }
                        )
                    else:
                        row_slots.append({"slot": slot_coord, "status": "empty", "tube": None})
                grid.append(row_slots)

            total_slots = box.row_count * box.col_count
            free_count = total_slots - occupied_count
            occupancy_pct = round((occupied_count / total_slots) * 100.0, 1)

            return {
                "box_id": box.box_id,
                "name": box.name,
                "box_label": box.box_label or box.name,
                "color_tag": box.color_tag,
                "tube_type": box.tube_type,
                "description": box.description,
                "box_type": box.box_type,
                "dimensions": f"{box.row_count}x{box.col_count}",
                "temperature_target": box.temperature_target,
                "row_count": box.row_count,
                "col_count": box.col_count,
                "total_slots": total_slots,
                "occupied_count": occupied_count,
                "free_count": free_count,
                "occupancy_percent": occupancy_pct,
                "grid": grid,
            }

    def place_tube(
        self,
        box_id: str,
        slot: str,
        sample_name: str,
        volume_ul: float,
        concentration_mg_ml: Optional[float] = None,
        barcode: Optional[str] = None,
        construct_id: Optional[str] = None,
        pool_id: Optional[str] = None,
        daily_entry_id: Optional[str] = None,
        campaign_id: Optional[str] = None,
        nanodrop_id: Optional[str] = None,
        notes: str = "",
        user_id: str = "active_researcher",
        sample_type: Optional[str] = None,
        alt_names: Optional[Sequence[str]] = None,
        sequence_ref: Optional[str] = None,
        sequence: Optional[str] = None,
        cycle_number: Optional[str] = None,
        concentration_value: Optional[float] = None,
        concentration_unit: Optional[str] = None,
        volume_unit: str = "uL",
        mw_da: Optional[float] = None,
        molecular_weight_kda: Optional[float] = None,
        length_bp: Optional[int] = None,
        date_made: Optional[str] = None,
        expiration_date: Optional[str] = None,
        contents: Optional[str] = None,
        buffer_or_solvent: Optional[str] = None,
        composition_summary: Optional[str] = None,
        composition_json: Optional[str] = None,
        protein_type: Optional[str] = None,
        prep_scale: Optional[str] = None,
        is_large_scale: Optional[bool] = None,
        is_purified_single_band: Optional[bool] = None,
        ph: Optional[float] = None,
        ph_temp_c: Optional[float] = None,
        tube_type: Optional[str] = None,
        is_commercial: Optional[bool] = None,
        vendor: Optional[str] = None,
        reference_number: Optional[str] = None,
        lot_number: Optional[str] = None,
        modifiers: Optional[Dict[str, Any]] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
        max_freeze_thaw: Optional[int] = None,
    ) -> Tube:
        """Place a new sample tube or reagent bottle into a box slot with shorthand auto-parsing."""
        with self._lock:
            store = self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")

            if self._is_non_grid_box(box):
                norm_slot = slot.strip() or f"B-{len(self._tubes) + 1}"
            else:
                norm_slot = self._validate_slot(slot, box.row_count, box.col_count)

            # Check if slot already occupied
            existing = next((t for t in self._tubes.values() if t.box_id == box_id and t.slot == norm_slot), None)
            if existing:
                raise ValueError(
                    f"Slot '{norm_slot}' in Box '{box_id}' is already occupied by Tube '{existing.tube_id}' ({existing.sample_name})."
                )

            shorthand = parse_reagent_shorthand(sample_name)
            eff_conc_val = concentration_value
            eff_conc_unit = concentration_unit
            if eff_conc_val is None and concentration_mg_ml is not None:
                eff_conc_val = float(concentration_mg_ml)
                eff_conc_unit = eff_conc_unit or "mg/mL"
            elif eff_conc_val is None and shorthand.get("conc_value") is not None:
                eff_conc_val = shorthand["conc_value"]
                eff_conc_unit = eff_conc_unit or shorthand["conc_unit"]

            eff_ph = ph if ph is not None else shorthand.get("ph")
            eff_mw_da = mw_da
            eff_alts = list(parse_aliases(list(alt_names) if alt_names else None))
            eff_comp = composition_summary
            acro_hit = shorthand.get("acronym_hit") or _find_acronym_spec(sample_name)
            if acro_hit is not None:
                if eff_mw_da is None and acro_hit.get("mw_da") is not None:
                    eff_mw_da = float(acro_hit["mw_da"])
                for cand in [acro_hit.get("name"), acro_hit.get("acronym")] + list(acro_hit.get("alt_names") or ()):
                    if cand and str(cand).lower() != sample_name.lower() and str(cand) not in eff_alts:
                        eff_alts.append(str(cand))

            tube_id = f"TUBE-{uuid.uuid4().hex[:8].upper()}"
            bc = barcode or f"BC-{uuid.uuid4().hex[:8].upper()}"
            now_iso = datetime.now(timezone.utc).isoformat()

            tube = Tube(
                tube_id=tube_id,
                barcode=bc,
                sample_name=sample_name,
                box_id=box_id,
                slot=norm_slot,
                volume_ul=float(volume_ul),
                concentration_mg_ml=concentration_mg_ml,
                construct_id=construct_id,
                pool_id=pool_id,
                daily_entry_id=daily_entry_id,
                campaign_id=campaign_id,
                nanodrop_id=nanodrop_id,
                notes=notes,
                created_by=user_id,
                created_at=now_iso,
                updated_at=now_iso,
                sample_type=sample_type,
                alt_names=eff_alts,
                sequence_ref=sequence_ref,
                sequence=sequence,
                cycle_number=cycle_number,
                concentration_value=eff_conc_val,
                concentration_unit=eff_conc_unit,
                volume_unit=volume_unit or "uL",
                initial_volume_ul=float(volume_ul),
                mw_da=eff_mw_da,
                molecular_weight_kda=molecular_weight_kda,
                length_bp=length_bp,
                date_made=date_made,
                expiration_date=expiration_date,
                contents=contents,
                buffer_or_solvent=buffer_or_solvent,
                composition_summary=eff_comp,
                composition_json=composition_json,
                protein_type=protein_type,
                prep_scale=prep_scale,
                is_large_scale=is_large_scale,
                is_purified_single_band=is_purified_single_band,
                ph=eff_ph,
                ph_temp_c=ph_temp_c,
                tube_type=tube_type or box.tube_type,
                is_commercial=is_commercial,
                vendor=vendor,
                reference_number=reference_number,
                lot_number=lot_number,
                modifiers=dict(modifiers or {}),
                custom_fields=dict(custom_fields or {}),
                max_freeze_thaw=max_freeze_thaw,
                status="Active" if float(volume_ul) > 0 else "Depleted",
            )
            self._tubes[tube_id] = tube
            store.put_entity("inventory_tube", tube_id, tube.to_dict())

            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="PLACE_TUBE",
                performed_by=user_id,
                previous_state=None,
                new_state=tube.to_dict(),
                metadata={"box_id": box_id, "slot": norm_slot, "barcode": bc},
            )
            self._auto_save()
            return tube

    def place_aliquots(
        self,
        box_id: str,
        slots: Sequence[str],
        sample_name: str,
        volume_each_ul: float,
        user_id: str = "active_researcher",
        **kwargs: Any,
    ) -> List[Tube]:
        """Place identical aliquots across multiple slots in a single atomic SQLite transaction."""
        if not slots:
            raise ValueError("slots must be non-empty")
        with self._lock:
            self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")

            norm_slots: List[str] = []
            seen_slots = set()
            is_non_grid = self._is_non_grid_box(box)
            for idx, raw_slot in enumerate(slots):
                if is_non_grid:
                    clean_s = str(raw_slot or "").strip()
                    if not clean_s:
                        raise ValueError("Target slot cannot be empty.")
                    ns = clean_s
                else:
                    ns = self._validate_slot(str(raw_slot), box.row_count, box.col_count)
                if ns in seen_slots:
                    raise ValueError(f"Duplicate target slot '{ns}' in aliquot batch.")
                seen_slots.add(ns)
                existing = next((t for t in self._tubes.values() if t.box_id == box_id and t.slot == ns), None)
                if existing:
                    raise ValueError(
                        f"Slot '{ns}' in Box '{box_id}' is already occupied by Tube '{existing.tube_id}' ({existing.sample_name})."
                    )
                norm_slots.append(ns)

            prev_tubes = dict(self._tubes)
            created: List[Tube] = []
            self._batch_autosave_depth += 1
            try:
                with self._transaction():
                    for ns in norm_slots:
                        t = self.place_tube(
                            box_id=box_id,
                            slot=ns,
                            sample_name=sample_name,
                            volume_ul=volume_each_ul,
                            user_id=user_id,
                            **kwargs,
                        )
                        created.append(t)
            except Exception:
                self._tubes = prev_tubes
                raise
            finally:
                self._batch_autosave_depth -= 1
            self._auto_save()
        return created

    def update_tube(
        self,
        tube_id: str,
        updates: Dict[str, Any],
        user_id: str = "active_researcher",
    ) -> Tube:
        """Update mutable metadata, custom_fields, coordinates, or concentrations on an existing tube."""
        with self._lock:
            store = self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")
            expected_raw = (updates or {}).get("expected_version")
            if expected_raw is None and updates and "version" in updates:
                expected_raw = updates.get("version")
            if expected_raw is not None:
                expected_ver = int(expected_raw)
                if expected_ver != int(tube.version):
                    raise VersionConflictError(
                        tube_id=tube_id,
                        expected_version=expected_ver,
                        current_version=int(tube.version),
                        current_tube=tube.to_dict(),
                    )
            prev_state = tube.to_dict()
            merged = dict(prev_state)
            for k, v in (updates or {}).items():
                if k in ("tube_id", "created_at", "created_by", "expected_version", "version", "deleted_at"):
                    continue
                if k == "custom_fields" and isinstance(v, dict):
                    cf = dict(merged.get("custom_fields") or {})
                    cf.update(v)
                    merged["custom_fields"] = cf
                elif k == "alt_names":
                    merged["alt_names"] = list(parse_aliases(v))
                else:
                    merged[k] = v

            new_box_id = str(merged.get("box_id") or tube.box_id)
            new_slot_raw = str(merged.get("slot") or tube.slot)
            if new_box_id != tube.box_id or new_slot_raw != tube.slot:
                target_box = self._boxes.get(new_box_id)
                if not target_box:
                    raise KeyError(f"Box '{new_box_id}' not found.")
                if self._is_non_grid_box(target_box):
                    norm_slot = new_slot_raw.strip()
                    if not norm_slot:
                        raise ValueError("Target slot cannot be empty for non-grid container.")
                else:
                    norm_slot = self._validate_slot(new_slot_raw, target_box.row_count, target_box.col_count)
                occupied_by = next(
                    (
                        t
                        for t in self._tubes.values()
                        if t.box_id == new_box_id and t.slot == norm_slot and t.tube_id != tube_id
                    ),
                    None,
                )
                if occupied_by:
                    raise ValueError(
                        f"Slot '{norm_slot}' in Box '{new_box_id}' is already occupied by Tube '{occupied_by.tube_id}'."
                    )
                merged["box_id"] = new_box_id
                merged["slot"] = norm_slot

            merged["version"] = int(tube.version) + 1
            merged["updated_at"] = datetime.now(timezone.utc).isoformat()
            updated = Tube.from_dict(merged)
            self._tubes[tube_id] = updated
            store.put_entity("inventory_tube", tube_id, updated.to_dict())
            self._record_inv_audit(
                store,
                action="UPDATE_TUBE",
                tube_id=tube_id,
                user_id=user_id,
                before=prev_state,
                after=updated.to_dict(),
            )
            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="UPDATE_TUBE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=updated.to_dict(),
            )
            self._auto_save()
            return updated

    def consume_volume(
        self,
        tube_id: str,
        volume_ul: float,
        increment_freeze_thaw: bool = True,
        user_id: str = "active_researcher",
    ) -> Tube:
        """Deduct volume from a tube and optionally increment freeze-thaw counter."""
        consume = float(volume_ul)
        if consume < 0:
            raise ValueError("Cannot consume a negative volume.")
        with self._lock:
            store = self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")
            prev_state = tube.to_dict()
            current_vol = float(tube.volume_ul) if tube.volume_ul is not None else 0.0
            remaining = max(0.0, round(current_vol - consume, 4))
            tube.volume_ul = remaining
            if increment_freeze_thaw:
                tube.freeze_thaw_cycles = int(tube.freeze_thaw_cycles or 0) + 1
            if remaining <= 0.0:
                tube.status = "Depleted"
            elif tube.initial_volume_ul and tube.initial_volume_ul > 0 and (remaining / tube.initial_volume_ul) <= 0.15:
                tube.status = "Low Vol"
            tube.updated_at = datetime.now(timezone.utc).isoformat()
            store.put_entity("inventory_tube", tube_id, tube.to_dict())
            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="CONSUME_TUBE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=tube.to_dict(),
                metadata={"consumed_ul": consume},
            )
            self._auto_save()
            return tube

    def _record_inv_audit(
        self,
        store: SQLiteStore,
        *,
        action: str,
        tube_id: str,
        user_id: str,
        before: Optional[Dict[str, Any]],
        after: Optional[Dict[str, Any]],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        eid = f"aud_{uuid.uuid4().hex[:16]}"
        store.put_entity(
            "inventory_audit_log",
            eid,
            {
                "audit_id": eid,
                "timestamp": now,
                "actor": user_id,
                "action": action,
                "tube_id": tube_id,
                "before_json": before,
                "after_json": after,
                "metadata": metadata or {},
            },
        )

    def delete_tube(
        self,
        tube_id: str,
        user_id: str = "active_researcher",
        hard_delete: bool = False,
    ) -> bool:
        """Soft-delete a tube into 30-day Trash (or hard delete) with audit trail."""
        with self._lock:
            store = self._sync_store()
            tube = self._tubes.pop(tube_id, None)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")
            prev_state = tube.to_dict()
            store.delete_entity("inventory_tube", tube_id)
            if not hard_delete:
                tube.deleted_at = datetime.now(timezone.utc).isoformat()
                tube.version = int(tube.version) + 1
                store.put_entity("inventory_tube_trash", tube_id, tube.to_dict())
            self._record_inv_audit(
                store,
                action="DELETE_TUBE",
                tube_id=tube_id,
                user_id=user_id,
                before=prev_state,
                after=tube.to_dict() if not hard_delete else None,
            )
            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="DELETE_TUBE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=None,
            )
            self._auto_save()
            return True

    def restore_tube(self, tube_id: str, user_id: str = "active_researcher") -> Tube:
        """Restore a soft-deleted tube from the 30-day Trash back into inventory."""
        with self._lock:
            store = self._sync_store()
            trashed = store.get_entity("inventory_tube_trash", tube_id)
            if not trashed:
                raise KeyError(f"Deleted tube '{tube_id}' not found in Trash.")
            deleted_at_str = trashed.get("deleted_at")
            if deleted_at_str:
                try:
                    dt = datetime.fromisoformat(str(deleted_at_str).replace("Z", "+00:00"))
                    if datetime.now(timezone.utc) - dt > timedelta(days=30):
                        store.delete_entity("inventory_tube_trash", tube_id)
                        raise KeyError(f"Tube '{tube_id}' trash retention window (30 days) expired.")
                except ValueError:
                    pass
            trashed["deleted_at"] = None
            trashed["version"] = int(trashed.get("version") or 1) + 1
            trashed["updated_at"] = datetime.now(timezone.utc).isoformat()
            restored = Tube.from_dict(trashed)
            self._tubes[tube_id] = restored
            store.put_entity("inventory_tube", tube_id, restored.to_dict())
            store.delete_entity("inventory_tube_trash", tube_id)
            self._record_inv_audit(
                store,
                action="RESTORE_TUBE",
                tube_id=tube_id,
                user_id=user_id,
                before=None,
                after=restored.to_dict(),
            )
            self._auto_save()
            return restored

    def list_trash_tubes(self) -> List[Dict[str, Any]]:
        """List all soft-deleted tubes currently inside 30-day Trash."""
        with self._lock:
            store = self._sync_store()
            return list(store.list_entities("inventory_tube_trash"))

    def get_inventory_audit_log(
        self,
        limit: int = 100,
        tube_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return newest-first SQLite-persisted inventory audit log events."""
        with self._lock:
            store = self._sync_store()
            entries = list(store.list_entities("inventory_audit_log"))
        if tube_id:
            entries = [e for e in entries if e.get("tube_id") == tube_id]
        entries.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
        return entries[: max(1, int(limit))]

    def batch_upsert_tubes(
        self,
        items: List[Dict[str, Any]],
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """High-throughput atomic batch upsert (96+ wells in a single SQLite pass) with duplicate detection."""
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list of tube payloads")

        inserted = 0
        updated = 0
        warnings: List[str] = []
        created_tubes: List[Dict[str, Any]] = []

        with self._lock:
            store = self._sync_store()
            self._batch_autosave_depth += 1
            try:
                existing_communal_names: Dict[str, str] = {}
                slot_lookup: Dict[Tuple[str, str], Tube] = {}
                for t in self._tubes.values():
                    core = t.to_core_record()
                    if core.is_communal and t.sample_name:
                        existing_communal_names[t.sample_name.strip().lower()] = t.tube_id
                    if t.box_id and t.slot:
                        slot_lookup[(t.box_id, t.slot)] = t

                staged_tubes: List[Tube] = []
                now_iso = datetime.now(timezone.utc).isoformat()
                for row in items:
                    bid = str(row.get("box_id") or "")
                    box = self._boxes.get(bid)
                    if not box:
                        raise KeyError(f"Box '{bid}' not found.")
                    slot_norm = self._validate_slot(str(row.get("slot") or "A1"), box.row_count, box.col_count)
                    sname = str(row.get("sample_name") or "").strip()
                    if not sname:
                        raise ValueError("Each batch tube item requires 'sample_name'.")

                    if sname.lower() in existing_communal_names:
                        warnings.append(
                            f"Communal stock already exists for '{sname}' (tube {existing_communal_names[sname.lower()]})"
                        )

                    tid = str(row.get("tube_id") or "")
                    existing = self._tubes.get(tid) if tid else slot_lookup.get((bid, slot_norm))

                    vol_val = float(row.get("volume_ul") if row.get("volume_ul") is not None else 0.0)
                    if existing is not None:
                        merged = existing.to_dict()
                        merged.update(
                            {
                                "sample_name": sname,
                                "sample_type": row.get("sample_type", existing.sample_type),
                                "volume_ul": vol_val,
                                "concentration_value": row.get("concentration_value", existing.concentration_value),
                                "concentration_unit": row.get("concentration_unit", existing.concentration_unit),
                                "notes": row.get("notes", existing.notes),
                                "vendor": row.get("vendor", existing.vendor),
                                "reference_number": row.get("reference_number", existing.reference_number),
                                "sequence": row.get("sequence", existing.sequence),
                                "tube_type": row.get("tube_type", existing.tube_type),
                                "version": int(existing.version) + 1,
                                "updated_at": now_iso,
                            }
                        )
                        tube_obj = Tube.from_dict(merged)
                        updated += 1
                    else:
                        new_id = tid or f"TUB-{uuid.uuid4().hex[:8].upper()}"
                        tube_obj = Tube.from_dict(
                            {
                                "tube_id": new_id,
                                "barcode": str(row.get("barcode") or f"BC-{new_id[-6:]}"),
                                "sample_name": sname,
                                "sample_type": row.get("sample_type"),
                                "box_id": bid,
                                "slot": slot_norm,
                                "volume_ul": vol_val,
                                "initial_volume_ul": row.get("initial_volume_ul") if row.get("initial_volume_ul") is not None else vol_val,
                                "concentration_value": row.get("concentration_value"),
                                "concentration_unit": row.get("concentration_unit"),
                                "notes": str(row.get("notes") or ""),
                                "vendor": row.get("vendor"),
                                "reference_number": row.get("reference_number"),
                                "sequence": row.get("sequence"),
                                "tube_type": row.get("tube_type") or box.tube_type,
                                "created_by": user_id,
                                "created_at": now_iso,
                                "updated_at": now_iso,
                                "version": 1,
                            }
                        )
                        inserted += 1

                    slot_lookup[(bid, slot_norm)] = tube_obj
                    staged_tubes.append(tube_obj)

                bulk_rows: List[Tuple[str, str, Dict[str, Any]]] = []
                for tube_obj in staged_tubes:
                    tube_dict = tube_obj.to_dict()
                    created_tubes.append(tube_dict)
                    bulk_rows.append(("inventory_tube", tube_obj.tube_id, tube_dict))

                audit_id = f"aud_{uuid.uuid4().hex[:16]}"
                bulk_rows.append(
                    (
                        "inventory_audit_log",
                        audit_id,
                        {
                            "audit_id": audit_id,
                            "timestamp": now_iso,
                            "actor": user_id,
                            "action": "BATCH_UPSERT",
                            "tube_id": "batch",
                            "before_json": None,
                            "after_json": {"inserted": inserted, "updated": updated},
                            "metadata": {},
                        },
                    )
                )
                with store.transaction():
                    for tube_obj in staged_tubes:
                        self._tubes[tube_obj.tube_id] = tube_obj
                    store.put_entities_bulk(bulk_rows)
            finally:
                self._batch_autosave_depth -= 1
            self._auto_save()

        return {
            "inserted": inserted,
            "updated": updated,
            "count": len(created_tubes),
            "warnings": warnings,
            "tubes": created_tubes,
        }

    def import_tabular_text(
        self,
        text: str,
        box_id: Optional[str] = None,
        fmt: str = "auto",
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Fast CSV/TSV paste-import supporting Excel, IDT, Twist, Addgene, and Quartzy exports."""
        raw = (text or "").strip()
        if not raw:
            raise ValueError("Tabular import text is empty")
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        if fmt == "tsv" or (fmt == "auto" and "\t" in lines[0]):
            delimiter = "\t"
        else:
            delimiter = ","

        reader = csv.DictReader(io.StringIO(raw), delimiter=delimiter)
        target_box_id = box_id
        if not target_box_id:
            with self._lock:
                self._sync_store()
                if not self._boxes:
                    raise ValueError("No box_id provided and no freezer box exists.")
                target_box_id = next(iter(self._boxes.keys()))

        batch_items: List[Dict[str, Any]] = []
        for idx, row in enumerate(reader, start=1):
            norm = {str(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            sample_name = (
                norm.get("sample_name")
                or norm.get("sample")
                or norm.get("sequence name")
                or norm.get("oligo name")
                or norm.get("name")
                or f"Imported_{idx:02d}"
            )
            slot = (
                norm.get("slot")
                or norm.get("well")
                or norm.get("well position")
                or norm.get("position")
                or f"{chr(65 + ((idx - 1) // 12))}{((idx - 1) % 12) + 1}"
            )
            vol_raw = norm.get("volume_ul") or norm.get("volume (ul)") or norm.get("volume") or "50"
            try:
                vol_ul = float(vol_raw)
            except ValueError:
                vol_ul = 50.0
            conc_raw = norm.get("concentration_value") or norm.get("concentration (um)") or norm.get("conc") or ""
            conc_val = None
            if conc_raw:
                try:
                    conc_val = float(conc_raw)
                except ValueError:
                    conc_val = None
            batch_items.append(
                {
                    "box_id": target_box_id,
                    "slot": slot.upper(),
                    "sample_name": sample_name,
                    "sample_type": norm.get("sample_type") or norm.get("type") or None,
                    "volume_ul": vol_ul,
                    "concentration_value": conc_val,
                    "concentration_unit": norm.get("concentration_unit") or norm.get("conc unit") or ("uM" if conc_val is not None else None),
                    "sequence": norm.get("sequence") or None,
                    "vendor": norm.get("vendor") or None,
                    "reference_number": norm.get("catalog #") or norm.get("reference_number") or None,
                    "notes": norm.get("notes") or "",
                }
            )
        return self.batch_upsert_tubes(batch_items, user_id=user_id)

    def relocate_box(
        self,
        box_id: str,
        target_rack_id: str,
        user_id: str = "active_researcher",
        reason: str = "",
    ) -> Dict[str, Any]:
        """Relocate an entire cryo box (and update storage target temp) to another rack."""
        with self._lock:
            store = self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")
            target_rack = self._racks.get(target_rack_id)
            if not target_rack:
                raise KeyError(f"Target rack '{target_rack_id}' not found.")
            prev_rack_id = box.rack_id
            unit = self._units.get(target_rack.unit_id)
            with self._transaction():
                box.rack_id = target_rack_id
                if unit and unit.unit_type:
                    box.temperature_target = unit.unit_type
                store.put_entity("inventory_box", box_id, box.to_dict())
                self._record_inv_audit(
                    store,
                    action="RELOCATE_BOX",
                    tube_id=box_id,
                    user_id=user_id,
                    before={"rack_id": prev_rack_id},
                    after={"rack_id": target_rack_id, "reason": reason},
                )
            self._auto_save()
            return {"box": box.to_dict(), "previous_rack_id": prev_rack_id, "target_rack_id": target_rack_id}

    def defrost_transfer_unit(
        self,
        source_unit_id: str,
        backup_unit_id: str,
        mode: str = "transfer",
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Temporarily relocate all boxes in a freezer undergoing defrost to a backup unit (or restore)."""
        with self._lock:
            store = self._sync_store()
            if source_unit_id not in self._units:
                raise KeyError(f"Source unit '{source_unit_id}' not found.")
            if backup_unit_id not in self._units:
                raise KeyError(f"Backup unit '{backup_unit_id}' not found.")

            map_key = f"defrost_{source_unit_id}"
            if mode == "restore":
                saved = store.get_entity("inventory_defrost_map", map_key)
                if not saved:
                    raise KeyError(f"No active defrost transfer map found for unit '{source_unit_id}'.")
                moved_count = 0
                with self._transaction():
                    for bid, orig_rack_id in (saved.get("box_rack_map") or {}).items():
                        if bid in self._boxes and orig_rack_id in self._racks:
                            self._boxes[bid].rack_id = orig_rack_id
                            self._boxes[bid].temperature_target = self._units[source_unit_id].unit_type
                            store.put_entity("inventory_box", bid, self._boxes[bid].to_dict())
                            moved_count += 1
                    store.delete_entity("inventory_defrost_map", map_key)
                self._auto_save()
                return {"mode": "restore", "source_unit_id": source_unit_id, "restored_boxes": moved_count}

            src_rack_ids = {rk.rack_id for rk in self._racks.values() if rk.unit_id == source_unit_id}
            with self._transaction():
                backup_racks = [rk for rk in self._racks.values() if rk.unit_id == backup_unit_id]
                if not backup_racks:
                    rk = Rack(rack_id=f"RACK-DEFROST-{uuid.uuid4().hex[:6]}", unit_id=backup_unit_id, name="Defrost Backup Shelf", shelf_level=1)
                    self._racks[rk.rack_id] = rk
                    store.put_entity("inventory_rack", rk.rack_id, rk.to_dict())
                    backup_racks = [rk]
                target_rack = backup_racks[0]

                box_map: Dict[str, str] = {}
                for box in self._boxes.values():
                    if box.rack_id in src_rack_ids:
                        box_map[box.box_id] = box.rack_id
                        box.rack_id = target_rack.rack_id
                        box.temperature_target = self._units[backup_unit_id].unit_type
                        store.put_entity("inventory_box", box.box_id, box.to_dict())

                store.put_entity(
                    "inventory_defrost_map",
                    map_key,
                    {
                        "source_unit_id": source_unit_id,
                        "backup_unit_id": backup_unit_id,
                        "box_rack_map": box_map,
                        "user_id": user_id,
                    },
                )
            self._auto_save()
            return {
                "mode": "transfer",
                "source_unit_id": source_unit_id,
                "backup_unit_id": backup_unit_id,
                "transferred_boxes": len(box_map),
            }

    def get_visual_analytics(self, theme: str = "minimal-light", tube_id: Optional[str] = None) -> Dict[str, Any]:
        """Compute quantitative burn-down, freezer-fossil age buckets, F/T risk, and 30/60/90d expiry + SVGs."""
        with self._lock:
            self._sync_store()
            inv = self._to_core_inventory()
        fossil = compute_freezer_fossil_heatmap(inv)
        ft = compute_freeze_thaw_risk_matrix(inv)
        expiry = compute_expiry_horizon(inv)
        forecasts = [asdict(compute_burndown_forecast(t)) for t in inv.tubes[:25]]
        charts = render_analytics_svg_bundle(inv, theme=theme, tube_id=tube_id)
        return {
            "theme": theme,
            "fossil": asdict(fossil),
            "freeze_thaw": {
                "danger_quadrant_count": ft.danger_quadrant_count,
                "points": [asdict(p) for p in ft.points[:150]],
            },
            "expiry_horizon": asdict(expiry),
            "forecasts": forecasts,
            "charts": charts,
        }

    def get_profiles_state(self) -> Dict[str, Any]:
        """Return built-in discipline presets and the SQLite-persisted active lab profile."""
        with self._lock:
            store = self._sync_store()
            active_rec = store.get_entity("inventory_profile", "active")
        active_id = (active_rec or {}).get("profile_id") or "molecular_biology"
        active_prof = get_builtin_lab_profile(active_id).to_dict()
        return {
            "active_profile": active_prof,
            "profiles": list_builtin_lab_profiles(),
            "valid_quantity_modes": list(VALID_QUANTITY_MODES),
            "valid_quantity_precisions": list(VALID_QUANTITY_PRECISIONS),
        }

    def set_active_profile(self, profile_id: str, user_id: str = "active_researcher") -> Dict[str, Any]:
        """Switch and persist the active multi-discipline lab profile in SQLite."""
        prof = get_builtin_lab_profile(profile_id)
        with self._lock:
            store = self._sync_store()
            store.put_entity(
                "inventory_profile",
                "active",
                {
                    "profile_id": prof.profile_id,
                    "updated_by": user_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            self._auto_save()
        return {"active_profile": prof.to_dict()}

    def deduct_from_calculator(
        self,
        tube_id: str,
        required_ul: float,
        reagent_query: str = "",
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Check stock sufficiency for a calculator run and atomically deduct required volume."""
        req = float(required_ul)
        if not math.isfinite(req) or req <= 0.0:
            raise ValueError("required_ul must be strictly > 0 and finite")
        with self._lock:
            self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")
            avail = float(tube.volume_ul or 0.0)
            sufficient = avail >= req
        if not sufficient:
            return {
                "sufficient": False,
                "deducted": False,
                "available_ul": avail,
                "required_ul": req,
                "tube": tube.to_dict(),
            }
        note = f"Calculator deduction ({reagent_query})" if reagent_query else "Calculator deduction"
        res = self.quick_pipette(tube_id=tube_id, volume_ul=req, increment_freeze_thaw=False, user_id=user_id, note=note)
        return {
            "sufficient": True,
            "deducted": True,
            "available_ul": avail,
            "required_ul": req,
            "tube": res["tube"],
            "undo_token": res["undo_token"],
        }

    def export_safe_csv(self, box_id: Optional[str] = None) -> str:
        """Export formula-injection-neutralized CSV of tubes."""
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["tube_id", "box_id", "slot", "sample_name", "sample_type", "volume_ul", "concentration", "notes"])
        with self._lock:
            self._sync_store()
            tubes = sorted(self._tubes.values(), key=lambda t: (t.box_id, t.slot, t.tube_id))
            for t in tubes:
                if box_id and t.box_id != box_id:
                    continue
                conc_str = f"{t.concentration_value or ''} {t.concentration_unit or ''}".strip()
                writer.writerow(
                    [
                        escape_formula_cell(t.tube_id),
                        escape_formula_cell(t.box_id),
                        escape_formula_cell(t.slot),
                        escape_formula_cell(t.sample_name),
                        escape_formula_cell(t.sample_type),
                        t.volume_ul,
                        escape_formula_cell(conc_str),
                        escape_formula_cell(t.notes),
                    ]
                )
        return out.getvalue()

    def search_tubes(
        self,
        query: str = "",
        sample_type: Optional[str] = None,
        protein_type: Optional[str] = None,
        cycle_number: Optional[str] = None,
        box_id: Optional[str] = None,
        box_label: Optional[str] = None,
        status: Optional[str] = None,
        seq_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search tubes across name, aliases, cycle, composition, custom fields, ref #, sequence, and linked constructs."""
        with self._lock:
            self._sync_store()
            q = (query or "").strip()
            st_q = (sample_type or "").strip().lower()
            pt_q = (protein_type or "").strip().lower()
            cyc_q = (cycle_number or "").strip().lower()
            bid_q = (box_id or "").strip().lower()
            blab_q = (box_label or "").strip().lower()
            stat_q = (status or "").strip().lower()
            seq_q = re.sub(r"[^A-Za-z*]", "", seq_query or "").lower()

            seq_entities = []
            if hasattr(self, "_sequence_service") and self._sequence_service is not None:
                try:
                    seq_entities = self._sequence_service.list_sequences()
                except Exception:
                    seq_entities = []
            seq_by_id = {s.entity_id.lower(): s for s in seq_entities}

            results: List[Dict[str, Any]] = []
            for t in self._tubes.values():
                box = self._boxes.get(t.box_id)
                b_label = (box.box_label or box.name) if box else ""
                if st_q and (t.sample_type or "").lower() != st_q:
                    continue
                if pt_q and pt_q not in (t.protein_type or "").lower():
                    continue
                if cyc_q and (t.cycle_number or "").lower() != cyc_q:
                    continue
                if bid_q and t.box_id.lower() != bid_q:
                    continue
                if blab_q and blab_q not in b_label.lower():
                    continue
                if stat_q and (t.status or "active").lower() != stat_q:
                    continue

                linked_seqs = []
                for ref in (t.construct_id, t.sequence_ref):
                    if ref and ref.strip().lower() in seq_by_id:
                        ent = seq_by_id[ref.strip().lower()]
                        if ent not in linked_seqs:
                            linked_seqs.append(ent)
                if t.sequence:
                    for ent in seq_entities:
                        if ent not in linked_seqs and ent.sequence and sequence_links_match(t.sequence, ent.sequence):
                            linked_seqs.append(ent)

                if seq_q:
                    seq_hit = bool(
                        t.sequence and (seq_q in t.sequence.lower() or sequence_links_match(seq_q, t.sequence))
                    ) or any(
                        bool(ent.sequence) and (seq_q in ent.sequence.lower() or sequence_links_match(seq_q, ent.sequence))
                        for ent in linked_seqs
                    )
                    if not seq_hit:
                        continue

                if q:
                    cf_str = " ".join(f"{k} {v}" for k, v in (t.custom_fields or {}).items())
                    linked_str = " ".join(
                        f"{ent.entity_id} {ent.name} {ent.entity_type} {ent.description} {' '.join(ent.tags)} {ent.sequence}"
                        for ent in linked_seqs
                    )
                    hay = " ".join(
                        str(x)
                        for x in (
                            t.tube_id,
                            t.barcode,
                            t.sample_name,
                            t.sample_type,
                            t.protein_type,
                            " ".join(t.alt_names or ()),
                            t.construct_id,
                            t.sequence_ref,
                            t.sequence,
                            t.cycle_number,
                            t.composition_summary,
                            t.buffer_or_solvent,
                            t.reference_number,
                            t.lot_number,
                            t.vendor,
                            t.contents,
                            b_label,
                            t.slot,
                            t.notes,
                            cf_str,
                            linked_str,
                        )
                        if x
                    )
                    if not text_matches_lab_query(q, hay):
                        continue
                d = t.to_dict()
                d["box_label"] = b_label
                d["box_color"] = box.color_tag if box else "blue"
                if linked_seqs:
                    d["linked_sequences"] = [s.entity_id for s in linked_seqs]
                results.append(d)
            return results

    def _build_box_spec(self, box: Box) -> FreezerBoxSpec:
        rack = self._racks.get(box.rack_id)
        unit = self._units.get(rack.unit_id) if rack else None
        return FreezerBoxSpec(
            box_id=box.box_id,
            box_label=box.box_label or box.name,
            freezer_name=unit.name if unit else box.temperature_target,
            box_type=box.box_type,
            rows=box.row_count,
            cols=box.col_count,
            color_tag=box.color_tag or "blue",
            rack_or_shelf=rack.name if rack else None,
            storage_temp=box.temperature_target,
            tube_type=box.tube_type,
            description=box.description or None,
        )

    def _to_core_inventory(self) -> CoreTubeInventory:
        box_specs = tuple(self._build_box_spec(b) for b in self._boxes.values())
        tube_recs = []
        for t in self._tubes.values():
            box = self._boxes.get(t.box_id)
            rack = self._racks.get(box.rack_id) if box else None
            unit = self._units.get(rack.unit_id) if rack else None
            tube_recs.append(
                t.to_core_record(
                    box=box,
                    freezer_location=unit.name if unit else (box.temperature_target if box else None),
                    rack_or_shelf=rack.name if rack else None,
                )
            )
        return CoreTubeInventory(boxes=box_specs, tubes=tuple(tube_recs))

    def export_inventory_excel_bytes(self) -> bytes:
        """Export entire ELN tube inventory to binary Excel workbook bytes."""
        from ...excel_extension import export_tube_inventory_to_excel_bytes

        with self._lock:
            self._sync_store()
            inv = self._to_core_inventory()
        return export_tube_inventory_to_excel_bytes(inv)

    def export_box_logging_sheet_bytes(
        self,
        box_id: str,
        include_sequence_column: bool = True,
        empty_template: bool = False,
    ) -> bytes:
        """Export a single box Excel logging sheet (populated or empty template) as bytes."""
        from ...excel_extension import generate_box_logging_sheet_bytes

        with self._lock:
            self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")
            spec = self._build_box_spec(box)
            rack = self._racks.get(box.rack_id)
            unit = self._units.get(rack.unit_id) if rack else None
            existing: List[CoreTubeRecord] = []
            if not empty_template:
                for t in self._tubes.values():
                    if t.box_id == box_id:
                        existing.append(
                            t.to_core_record(
                                box=box,
                                freezer_location=unit.name if unit else box.temperature_target,
                                rack_or_shelf=rack.name if rack else None,
                            )
                        )
        return generate_box_logging_sheet_bytes(
            box_spec=spec,
            include_sequence_column=include_sequence_column,
            existing_tubes=existing,
        )

    def export_general_reagents_excel_bytes(self) -> bytes:
        """Export General Reagents & Buffers Excel workbook as bytes."""
        from ...excel_extension import generate_general_reagents_sheet_bytes

        with self._lock:
            self._sync_store()
            reagents: List[CoreTubeRecord] = []
            for t in self._tubes.values():
                box = self._boxes.get(t.box_id)
                is_reagent_box = bool(box and box.box_type in ("general_reagents", "shelf", "fridge", "cabinet"))
                is_reagent_type = (t.sample_type or "") in (
                    "Buffer",
                    "Loading Buffer",
                    "Loading Dye",
                    "Reagent",
                    "Antibiotic",
                    "Detergent",
                    "Reducing Agent",
                    "Media",
                )
                if is_reagent_box or is_reagent_type:
                    reagents.append(t.to_core_record(box=box))
        return generate_general_reagents_sheet_bytes(existing_reagents=reagents)

    def export_mass_boxes_excel_bytes(
        self,
        box_ids: Optional[Sequence[str]] = None,
        include_sequence_column: bool = True,
    ) -> bytes:
        """Export multiple boxes + General Reagents into a combined multi-sheet Excel workbook."""
        from ...excel_extension import generate_mass_box_logging_sheets_bytes

        with self._lock:
            self._sync_store()
            target_boxes = [
                b
                for bid, b in self._boxes.items()
                if (box_ids is None or bid in box_ids)
            ]
            if not target_boxes:
                raise KeyError("No matching freezer boxes found.")
            specs = [self._build_box_spec(b) for b in target_boxes]
            tubes_by_box: Dict[str, List[CoreTubeRecord]] = {}
            for b in target_boxes:
                tubes_by_box[b.box_id] = [
                    t.to_core_record(box=b) for t in self._tubes.values() if t.box_id == b.box_id
                ]
        return generate_mass_box_logging_sheets_bytes(
            box_specs=specs,
            include_sequence_column=include_sequence_column,
            include_general_reagents_folder=True,
            tubes_by_box=tubes_by_box,
        )

    def _ensure_box_for_import(
        self,
        store: SQLiteStore,
        box_id: Optional[str],
        box_label: Optional[str],
        freezer_location: Optional[str] = None,
        box_color: Optional[str] = None,
        spec: Optional[FreezerBoxSpec] = None,
    ) -> Optional[str]:
        """Find matching ELN Box or create one on-the-fly during Excel/CSV import."""
        if box_id and box_id in self._boxes:
            return box_id
        lbl = (box_label or (spec.box_label if spec else "") or "").strip()
        if lbl:
            for b in self._boxes.values():
                if (b.box_label or b.name).lower() == lbl.lower() or b.box_id.lower() == lbl.lower():
                    return b.box_id
        if spec is None and not lbl:
            return None

        default_rack_id = next(iter(self._racks.keys()), None)
        if default_rack_id is None:
            room_id = next(iter(self._rooms.keys()), None)
            if room_id is None:
                rm = Room(room_id=f"ROOM-{uuid.uuid4().hex[:6].upper()}", name="Main Lab", building="BioLab", floor="1")
                self._rooms[rm.room_id] = rm
                store.put_entity("inventory_room", rm.room_id, rm.to_dict())
                room_id = rm.room_id
            unit_id = next(iter(self._units.keys()), None)
            if unit_id is None:
                un = StorageUnit(
                    unit_id=f"UNIT-{uuid.uuid4().hex[:6].upper()}",
                    room_id=room_id,
                    name=freezer_location or (spec.freezer_name if spec else "-80C Freezer"),
                    unit_type="-80C",
                )
                self._units[un.unit_id] = un
                store.put_entity("inventory_unit", un.unit_id, un.to_dict())
                unit_id = un.unit_id
            rk = Rack(rack_id=f"RACK-{uuid.uuid4().hex[:6].upper()}", unit_id=unit_id, name="Rack 1")
            self._racks[rk.rack_id] = rk
            store.put_entity("inventory_rack", rk.rack_id, rk.to_dict())
            default_rack_id = rk.rack_id

        new_bid = (box_id or (spec.box_id if spec else "") or f"BOX-{uuid.uuid4().hex[:6].upper()}").strip()
        if new_bid in self._boxes:
            new_bid = f"BOX-{uuid.uuid4().hex[:6].upper()}"
        box_type = spec.box_type if spec else ("general_reagents" if lbl.lower() == "general reagents" else "9x9")
        rows = spec.rows if spec else 9
        cols = spec.cols if spec else 9
        temp = (spec.storage_temp if spec and spec.storage_temp else None) or freezer_location or "-80C"
        new_box = Box(
            box_id=new_bid,
            rack_id=default_rack_id,
            name=lbl or new_bid,
            box_type=box_type,
            row_count=rows,
            col_count=cols,
            temperature_target=temp,
            box_label=lbl or new_bid,
            color_tag=(spec.color_tag if spec else None) or box_color or "blue",
            tube_type=spec.tube_type if spec else None,
            description=(spec.description or "") if spec else "",
        )
        self._boxes[new_bid] = new_box
        store.put_entity("inventory_box", new_bid, new_box.to_dict())
        return new_bid

    def _merge_core_tubes(
        self,
        records: Sequence[CoreTubeRecord],
        default_box_id: Optional[str] = None,
        conflict_policy: str = "upsert",
        user_id: str = "active_researcher",
        box_specs: Sequence[FreezerBoxSpec] = (),
        auto_register_sequences: bool = True,
    ) -> Dict[str, Any]:
        policy = conflict_policy.lower().strip()
        if policy not in ("upsert", "skip", "error"):
            raise ValueError(f"Unsupported conflict_policy: {conflict_policy}")

        inserted = 0
        updated = 0
        skipped = 0
        boxes_created = 0
        with self._lock:
            store = self._sync_store()
            spec_by_key: Dict[str, FreezerBoxSpec] = {}
            for sp in box_specs:
                pre_count = len(self._boxes)
                self._ensure_box_for_import(store, sp.box_id, sp.box_label, sp.freezer_name, sp.color_tag, spec=sp)
                if len(self._boxes) > pre_count:
                    boxes_created += 1
                if sp.box_id:
                    spec_by_key[sp.box_id.lower()] = sp
                if sp.box_label:
                    spec_by_key[sp.box_label.lower()] = sp

            fallback_box_id = default_box_id or next(iter(self._boxes.keys()), None)
            self._batch_autosave_depth += 1
            try:
                for rec in records:
                    matched_spec = spec_by_key.get((rec.box_id or "").lower()) or spec_by_key.get((rec.box_label or "").lower())
                    box_id = rec.box_id if (rec.box_id and rec.box_id in self._boxes) else None
                    if box_id is None and (rec.box_label or rec.box_id or matched_spec):
                        pre_count = len(self._boxes)
                        box_id = self._ensure_box_for_import(
                            store,
                            rec.box_id,
                            rec.box_label,
                            rec.freezer_location,
                            rec.box_color,
                            spec=matched_spec,
                        )
                        if len(self._boxes) > pre_count:
                            boxes_created += 1
                    if box_id is None:
                        box_id = fallback_box_id
                    if box_id is None:
                        raise KeyError("No target box available for imported tube.")

                    box_obj = self._boxes.get(box_id)
                    raw_slot = (rec.slot or "").strip()
                    if box_obj and box_obj.box_type not in ("general_reagents", "shelf", "fridge", "cabinet") and raw_slot:
                        slot = self._validate_slot(raw_slot, box_obj.row_count, box_obj.col_count)
                    else:
                        slot = raw_slot or f"IMP-{len(self._tubes) + 1}"

                    existing = self._tubes.get(rec.tube_id)
                    if existing is None:
                        existing = next(
                            (t for t in self._tubes.values() if t.box_id == box_id and t.slot == slot),
                            None,
                        )

                    cf_merged = rec.custom_fields_dict()
                    if rec.owner_id:
                        cf_merged.setdefault("owner_id", rec.owner_id)
                    if rec.maker_id:
                        cf_merged.setdefault("maker_id", rec.maker_id)
                    if rec.is_communal is not None:
                        cf_merged.setdefault("is_communal", bool(rec.is_communal))

                    construct_id_val = (
                        str(cf_merged.get("construct_id") or "").strip()
                        or rec.sequence_ref
                        or None
                    )
                    if auto_register_sequences and rec.sequence and hasattr(self, "_sequence_service"):
                        seq_key = construct_id_val or re.sub(r"[^A-Za-z0-9._-]+", "-", rec.sample_name).strip("-")
                        if seq_key:
                            construct_id_val = seq_key
                            if self._sequence_service.get_sequence(seq_key) is None:
                                stype_low = (rec.sample_type or "").lower()
                                etype = (
                                    "protein_construct"
                                    if any(tok in stype_low for tok in ("protein", "enzyme", "antibody"))
                                    else ("primer" if "primer" in stype_low or "oligo" in stype_low else (
                                        "aptamer" if "aptamer" in stype_low or "rna" in stype_low else "plasmid"
                                    ))
                                )
                                try:
                                    self._sequence_service.register_sequence(
                                        entity_id=seq_key,
                                        name=rec.sample_name,
                                        entity_type=etype,
                                        sequence=rec.sequence,
                                        description=rec.notes or rec.composition_summary or "",
                                        tags=list(rec.alt_names),
                                        created_by=rec.owner_id or rec.maker_id or user_id,
                                    )
                                except Exception:
                                    pass

                    now_iso = datetime.now(timezone.utc).isoformat()
                    if existing is not None:
                        if policy == "error":
                            raise ValueError(f"Slot '{slot}' in Box '{box_id}' already occupied.")
                        if policy == "skip":
                            skipped += 1
                            continue
                        update_payload: Dict[str, Any] = {
                            "sample_name": rec.sample_name,
                            "sample_type": rec.sample_type,
                            "protein_type": rec.protein_type,
                            "alt_names": list(rec.alt_names),
                            "sequence": rec.sequence if rec.sequence is not None else existing.sequence,
                            "sequence_ref": rec.sequence_ref if rec.sequence_ref is not None else existing.sequence_ref,
                            "construct_id": construct_id_val if construct_id_val is not None else existing.construct_id,
                            "cycle_number": rec.cycle_number,
                            "volume_ul": rec.volume_ul if rec.volume_ul is not None else existing.volume_ul,
                            "volume_unit": rec.volume_unit,
                            "concentration_value": rec.concentration_value,
                            "concentration_unit": rec.concentration_unit,
                            "mw_da": rec.mw_da,
                            "molecular_weight_kda": rec.molecular_weight_kda,
                            "length_bp": rec.length_bp,
                            "buffer_or_solvent": rec.buffer_or_solvent,
                            "composition_summary": rec.composition_summary,
                            "ph": rec.ph,
                            "ph_temp_c": rec.ph_temp_c,
                            "tube_type": rec.tube_type if rec.tube_type is not None else existing.tube_type,
                            "prep_scale": rec.prep_scale if rec.prep_scale is not None else existing.prep_scale,
                            "is_large_scale": rec.is_large_scale if rec.is_large_scale is not None else existing.is_large_scale,
                            "is_purified_single_band": rec.is_purified_single_band if rec.is_purified_single_band is not None else existing.is_purified_single_band,
                            "is_commercial": rec.is_commercial if rec.is_commercial is not None else existing.is_commercial,
                            "vendor": rec.vendor,
                            "reference_number": rec.reference_number,
                            "lot_number": rec.lot_number if rec.lot_number is not None else existing.lot_number,
                            "date_made": rec.date_made if rec.date_made is not None else existing.date_made,
                            "expiration_date": rec.expiration_date if rec.expiration_date is not None else existing.expiration_date,
                            "freeze_thaw_cycles": rec.freeze_thaw_cycles if rec.freeze_thaw_cycles is not None else existing.freeze_thaw_cycles,
                            "max_freeze_thaw": rec.max_freeze_thaw if rec.max_freeze_thaw is not None else existing.max_freeze_thaw,
                            "status": rec.status or rec.effective_status,
                            "custom_fields": cf_merged,
                            "notes": rec.notes if rec.notes is not None else existing.notes,
                        }
                        if (box_id != existing.box_id or slot != existing.slot) and slot:
                            occupant = next(
                                (t for t in self._tubes.values() if t.box_id == box_id and t.slot == slot and t.tube_id != existing.tube_id),
                                None,
                            )
                            if occupant is None:
                                update_payload["box_id"] = box_id
                                update_payload["slot"] = slot
                        t_obj = self.update_tube(
                            existing.tube_id,
                            update_payload,
                            user_id=user_id,
                        )
                        updated += 1
                        _ = t_obj
                    else:
                        tid = rec.tube_id or f"TUBE-{uuid.uuid4().hex[:8].upper()}"
                        t_new = Tube(
                            tube_id=tid,
                            barcode=rec.barcode or f"BC-{uuid.uuid4().hex[:8].upper()}",
                            sample_name=rec.sample_name,
                            box_id=box_id,
                            slot=slot,
                            volume_ul=rec.volume_ul if rec.volume_ul is not None else 0.0,
                            sample_type=rec.sample_type,
                            protein_type=rec.protein_type,
                            alt_names=list(rec.alt_names),
                            sequence_ref=rec.sequence_ref,
                            sequence=rec.sequence,
                            construct_id=construct_id_val,
                            cycle_number=rec.cycle_number,
                            concentration_value=rec.concentration_value,
                            concentration_unit=rec.concentration_unit,
                            volume_unit=rec.volume_unit,
                            initial_volume_ul=rec.initial_volume_ul if rec.initial_volume_ul is not None else rec.volume_ul,
                            mw_da=rec.mw_da,
                            molecular_weight_kda=rec.molecular_weight_kda,
                            length_bp=rec.length_bp,
                            buffer_or_solvent=rec.buffer_or_solvent,
                            composition_summary=rec.composition_summary,
                            ph=rec.ph,
                            ph_temp_c=rec.ph_temp_c,
                            tube_type=rec.tube_type,
                            prep_scale=rec.prep_scale,
                            is_large_scale=rec.is_large_scale,
                            is_purified_single_band=rec.is_purified_single_band,
                            is_commercial=rec.is_commercial,
                            vendor=rec.vendor,
                            reference_number=rec.reference_number,
                            lot_number=rec.lot_number,
                            date_made=rec.date_made,
                            expiration_date=rec.expiration_date,
                            freeze_thaw_cycles=rec.freeze_thaw_cycles,
                            max_freeze_thaw=rec.max_freeze_thaw,
                            custom_fields=cf_merged,
                            notes=rec.notes or "",
                            created_by=rec.owner_id or rec.maker_id or user_id,
                            created_at=now_iso,
                            updated_at=now_iso,
                            status=rec.effective_status,
                        )
                        self._tubes[tid] = t_new
                        store.put_entity("inventory_tube", tid, t_new.to_dict())
                        inserted += 1
            finally:
                self._batch_autosave_depth -= 1
            self._auto_save()
        return {
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "boxes_created": boxes_created,
            "total": inserted + updated,
        }

    def import_tubes_csv(
        self,
        csv_text: str,
        box_id: Optional[str] = None,
        conflict_policy: str = "upsert",
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Import tube/reagent rows from CSV text into ELN SQLite inventory."""
        reader = csv.DictReader(io.StringIO(csv_text))
        records: List[CoreTubeRecord] = []
        known_keys = {
            "tube_id", "sample_name", "alt_names", "sample_type", "protein_type", "cycle_number",
            "sequence", "sequence_ref", "box_id", "box_label", "slot", "volume_ul", "volume",
            "volume_unit", "concentration_value", "concentration_unit", "ph",
            "ph_temp_c", "buffer_or_solvent", "composition_summary",
            "maker_id", "owner_id", "is_communal",
            "notes", "vendor", "reference_number", "lot_number", "date_made", "expiration_date",
        }
        for raw in reader:
            cleaned = {
                k: (v[1:] if isinstance(v, str) and v.startswith("'") and len(v) > 1 and v[1] in ("=", "+", "-", "@") else v)
                for k, v in raw.items()
            }
            if not cleaned.get("sample_name"):
                continue
            cf = {k: v for k, v in cleaned.items() if k and k not in known_keys and v not in (None, "")}
            cleaned["custom_fields"] = cf
            if box_id and not cleaned.get("box_id"):
                cleaned["box_id"] = box_id
            rec = CoreTubeRecord.from_dict(cleaned)
            rec = enrich_from_registry(rec)
            records.append(rec)
        return self._merge_core_tubes(records, default_box_id=box_id, conflict_policy=conflict_policy, user_id=user_id)

    def import_tubes_excel_bytes(
        self,
        xlsx_bytes: bytes,
        conflict_policy: str = "upsert",
        user_id: str = "active_researcher",
        auto_register_sequences: bool = True,
        registry_db_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import and update tubes/boxes/sequences from raw .xlsx bytes into ELN SQLite inventory."""
        from ...excel_extension import _auto_register_tube_sequences, parse_excel_inventory_bytes
        from ...resource_registry import LabResourceRegistry

        parsed = parse_excel_inventory_bytes(xlsx_bytes, registry_db_path=registry_db_path)
        records = parsed["tubes"]
        box_specs = parsed["boxes"]
        stats = self._merge_core_tubes(
            records,
            conflict_policy=conflict_policy,
            user_id=user_id,
            box_specs=box_specs,
            auto_register_sequences=auto_register_sequences,
        )
        if auto_register_sequences and registry_db_path:
            reg = LabResourceRegistry(registry_db_path)
            reg.init_db()
            stats["registered_sequences"] = _auto_register_tube_sequences(reg, records)
        return stats

    def move_tube(
        self,
        tube_id: str,
        target_box_id: str,
        target_slot: str,
        user_id: str = "active_researcher",
        reason: str = "Routine inventory relocation",
    ) -> Dict[str, Any]:
        """
        Relocate a tube to a new box coordinate with an immutable audit log entry.

        Parameter tube_id (str): Target tube ID.
        Parameter target_box_id (str): Destination box ID.
        Parameter target_slot (str): Destination coordinate (e.g. 'C4').
        Parameter user_id (str): Operator executing move.
        Parameter reason (str): Scientific or operational reason for movement.
        Return Type: Dict[str, Any]
        """
        with self._lock:
            store = self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")

            target_box = self._boxes.get(target_box_id)
            if not target_box:
                raise KeyError(f"Destination Box '{target_box_id}' not found.")

            if self._is_non_grid_box(target_box):
                norm_slot = (target_slot or "").strip() or f"B-{len(self._tubes) + 1}"
            else:
                norm_slot = self._validate_slot(target_slot, target_box.row_count, target_box.col_count)

            # Check if target slot occupied
            occupied_by = next(
                (t for t in self._tubes.values() if t.box_id == target_box_id and t.slot == norm_slot and t.tube_id != tube_id),
                None,
            )
            if occupied_by:
                raise ValueError(
                    f"Destination slot '{norm_slot}' in Box '{target_box_id}' is occupied by Tube '{occupied_by.tube_id}'."
                )

            prev_state = tube.to_dict()
            old_box_id = tube.box_id
            old_slot = tube.slot

            tube.box_id = target_box_id
            tube.slot = norm_slot
            tube.updated_at = datetime.now(timezone.utc).isoformat()
            store.put_entity("inventory_tube", tube_id, tube.to_dict())

            audit_evt = self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="TUBE_MOVE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=tube.to_dict(),
                metadata={
                    "from_box": old_box_id,
                    "from_slot": old_slot,
                    "to_box": target_box_id,
                    "to_slot": norm_slot,
                    "reason": reason,
                },
            )

            self._auto_save()
            return {
                "tube_id": tube_id,
                "from_box": old_box_id,
                "from_slot": old_slot,
                "to_box": target_box_id,
                "to_slot": norm_slot,
                "reason": reason,
                "audit_event_id": audit_evt.event_id,
                "timestamp": tube.updated_at,
            }

    # -------------------------------------------------------------------------
    # SAMPLE LINEAGE RESOLUTION
    # -------------------------------------------------------------------------

    def resolve_lineage(self, tube_id: str) -> Dict[str, Any]:
        """
        Resolve the complete upstream sample lineage tree for a given tube.

        Traverses relationships:
            Tube -> Spatial Location (Room, Storage Unit, Rack, Box, Slot)
            Tube -> Origin Daily Notebook Entry (Day #, SOP fork, Observations)
            Tube -> FPLC Fraction Pool (Ve, mean UV280, pooled volume, yield)
            Tube -> Target Construct / Sequence Record (pI, MW, e280)
            Tube -> Master Experimental Campaign (Campaign ID, status, final yields)

        Parameter tube_id (str): Unique tube identifier.
        Return Type: Dict[str, Any]
        """
        with self._lock:
            self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")

            # Resolve Spatial Hierarchy
            box = self._boxes.get(tube.box_id)
            rack = self._racks.get(box.rack_id) if box else None
            unit = self._units.get(rack.unit_id) if rack else None
            room = self._rooms.get(unit.room_id) if unit else None

            location_hierarchy = {
                "room": room.to_dict() if room else None,
                "storage_unit": unit.to_dict() if unit else None,
                "rack": rack.to_dict() if rack else None,
                "box": box.to_dict() if box else None,
                "slot": tube.slot,
                "full_path": (
                    f"{room.name if room else '?'} > {unit.name if unit else '?'} > "
                    f"{rack.name if rack else '?'} > {box.name if box else '?'} > Slot {tube.slot}"
                ),
            }

            # Resolve Campaign & Daily Entry
            campaign_dict: Optional[Dict[str, Any]] = None
            daily_entry_dict: Optional[Dict[str, Any]] = None

            if tube.campaign_id:
                campaign = self._campaign_service.get_campaign(tube.campaign_id)
                if campaign:
                    campaign_dict = campaign.to_dict()
                    if tube.daily_entry_id:
                        entry = next((e for e in campaign.daily_entries if e.entry_id == tube.daily_entry_id), None)
                        if entry:
                            daily_entry_dict = entry.to_dict()

            # Resolve FPLC Fraction Pool
            fraction_pool_dict: Optional[Dict[str, Any]] = None
            if tube.pool_id:
                pool = self._fplc_service.get_pool(tube.pool_id)
                if pool:
                    fraction_pool_dict = pool.to_dict()

            # Resolve Sequence Construct
            construct_dict: Optional[Dict[str, Any]] = None
            construct_id = tube.construct_id or (fraction_pool_dict.get("construct_id") if fraction_pool_dict else None)
            if construct_id:
                construct = self._sequence_service.get_sequence(construct_id)
                if construct:
                    construct_dict = construct.to_dict()

            # Audit history for this tube
            audit_events = [e.to_dict() for e in self._audit_service.get_trail(entity_type="tube", entity_id=tube_id)]

            return {
                "tube": tube.to_dict(),
                "location": location_hierarchy,
                "campaign": campaign_dict,
                "daily_entry": daily_entry_dict,
                "fraction_pool": fraction_pool_dict,
                "construct": construct_dict,
                "nanodrop_id": tube.nanodrop_id,
                "audit_trail": audit_events,
            }

    def get_alerts(
        self,
        low_volume_threshold_ul: float = 15.0,
        expiring_within_days: int = 30,
        user_db_path: Optional[str] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Compute categorized alerts (expired, expiring, low vol, F/T, duplicates, alumni handoff)."""
        with self._lock:
            self._sync_store()
            inv = self._to_core_inventory()
            return inv.detect_alerts(
                low_volume_threshold_ul=low_volume_threshold_ul,
                expiring_within_days=expiring_within_days,
                user_db_path=user_db_path,
            )

    def unified_search(
        self,
        query: str = "",
        *,
        owner: Optional[str] = None,
        maker: Optional[str] = None,
        communal_only: bool = False,
        personal_only: bool = False,
        active_owners_only: bool = False,
        left_lab_only: bool = False,
        sample_type: Optional[str] = None,
        cycle_number: Optional[str] = None,
        box_label: Optional[str] = None,
        freezer: Optional[str] = None,
        seq_query: Optional[str] = None,
        in_stock_only: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Run unified relevance-ranked smart search across ELN inventory, constructs, and registry."""
        from ...lab_search import search_lab_inventory
        from ...resource_registry import LabResourceRegistry

        with self._lock:
            self._sync_store()
            inv = self._to_core_inventory()
            extra_catalog: List[Dict[str, Any]] = []
            if hasattr(self, "_sequence_service") and self._sequence_service is not None:
                for seq_ent in self._sequence_service.list_sequences():
                    cat = (
                        "Protein"
                        if seq_ent.entity_type == "protein_construct"
                        else (seq_ent.entity_type or "Sequence").title()
                    )
                    extra_catalog.append(
                        {
                            "name": seq_ent.name,
                            "acronym": seq_ent.entity_id,
                            "alt_names": [seq_ent.entity_id, *(seq_ent.tags or [])],
                            "category": cat,
                            "protein_type": "Enzyme" if seq_ent.entity_type == "protein_construct" else None,
                            "sequence": seq_ent.sequence,
                            "mw_da": seq_ent.molecular_weight_da,
                            "notes": seq_ent.description,
                            "author_name": seq_ent.created_by,
                        }
                    )
        reg = LabResourceRegistry()
        reg.init_db()
        return search_lab_inventory(
            query=query,
            inventory=inv,
            registry=reg,
            user_db_path=reg.db_path,
            owner=owner,
            maker=maker,
            communal_only=communal_only,
            personal_only=personal_only,
            active_owners_only=active_owners_only,
            left_lab_only=left_lab_only,
            sample_type=sample_type,
            cycle_number=cycle_number,
            box_label=box_label,
            freezer=freezer,
            seq_query=seq_query,
            in_stock_only=in_stock_only,
            extra_catalog=extra_catalog,
            limit=limit,
        )

    def clone_tube(
        self,
        tube_id: str,
        target_slot: Optional[str] = None,
        overrides: Optional[Dict[str, Any]] = None,
        user_id: str = "active_researcher",
    ) -> Tube:
        """Clone an existing tube into the next free slot (or target_slot) with overrides."""
        with self._lock:
            self._sync_store()
            src = self._tubes.get(tube_id)
            if not src:
                raise KeyError(f"Tube '{tube_id}' not found.")
            ov = dict(overrides or {})
            target_box_id = ov.get("box_id") or src.box_id
            chosen_slot = target_slot
            if not chosen_slot:
                core_inv = self._to_core_inventory()
                chosen_slot = core_inv.next_free_slot(target_box_id)
            if not chosen_slot:
                raise ValueError(f"No free slots available in box '{target_box_id}'.")

            return self.place_tube(
                box_id=target_box_id,
                slot=chosen_slot,
                sample_name=ov.get("sample_name", src.sample_name),
                volume_ul=float(ov.get("volume_ul", src.volume_ul)),
                concentration_mg_ml=ov.get("concentration_mg_ml", src.concentration_mg_ml),
                construct_id=ov.get("construct_id", src.construct_id),
                pool_id=ov.get("pool_id", src.pool_id),
                daily_entry_id=ov.get("daily_entry_id", src.daily_entry_id),
                campaign_id=ov.get("campaign_id", src.campaign_id),
                nanodrop_id=ov.get("nanodrop_id", src.nanodrop_id),
                notes=str(ov.get("notes", src.notes)),
                user_id=user_id,
                sample_type=ov.get("sample_type", src.sample_type),
                alt_names=ov.get("alt_names", src.alt_names),
                sequence_ref=ov.get("sequence_ref", src.sequence_ref),
                sequence=ov.get("sequence", src.sequence),
                cycle_number=ov.get("cycle_number", src.cycle_number),
                concentration_value=ov.get("concentration_value", src.concentration_value),
                concentration_unit=ov.get("concentration_unit", src.concentration_unit),
                volume_unit=ov.get("volume_unit", src.volume_unit),
                mw_da=ov.get("mw_da", src.mw_da),
                molecular_weight_kda=ov.get("molecular_weight_kda", src.molecular_weight_kda),
                length_bp=ov.get("length_bp", src.length_bp),
                date_made=ov.get("date_made", src.date_made),
                expiration_date=ov.get("expiration_date", src.expiration_date),
                contents=ov.get("contents", src.contents),
                buffer_or_solvent=ov.get("buffer_or_solvent", src.buffer_or_solvent),
                composition_summary=ov.get("composition_summary", src.composition_summary),
                composition_json=ov.get("composition_json", src.composition_json),
                protein_type=ov.get("protein_type", src.protein_type),
                prep_scale=ov.get("prep_scale", src.prep_scale),
                is_large_scale=ov.get("is_large_scale", src.is_large_scale),
                is_purified_single_band=ov.get("is_purified_single_band", src.is_purified_single_band),
                ph=ov.get("ph", src.ph),
                ph_temp_c=ov.get("ph_temp_c", src.ph_temp_c),
                tube_type=ov.get("tube_type", src.tube_type),
                is_commercial=ov.get("is_commercial", src.is_commercial),
                vendor=ov.get("vendor", src.vendor),
                reference_number=ov.get("reference_number", src.reference_number),
                lot_number=ov.get("lot_number", src.lot_number),
                modifiers=ov.get("modifiers", src.modifiers),
                custom_fields=ov.get("custom_fields", src.custom_fields),
                max_freeze_thaw=ov.get("max_freeze_thaw", src.max_freeze_thaw),
            )

    def _tube_gauge_dict(self, tube: Tube, box: Optional[Box] = None, low_volume_threshold_ul: float = 15.0, query: str = "") -> Dict[str, Any]:
        rack = self._racks.get(box.rack_id) if box else None
        unit = self._units.get(rack.unit_id) if rack else None
        rec = tube.to_core_record(
            box=box,
            freezer_location=unit.name if unit else (box.temperature_target if box else None),
            rack_or_shelf=rack.name if rack else None,
        )
        g = compute_tube_volume_gauge(rec, low_vol_threshold_ul=low_volume_threshold_ul, query=query)
        gd = asdict(g)
        gd["status_flags"] = list(g.status_flags)
        return gd

    def get_visual_summary(
        self,
        query: str = "",
        owner_filter: str = "all",
        low_volume_threshold_ul: float = 15.0,
    ) -> Dict[str, Any]:
        """Aggregate Room -> StorageUnit -> Rack -> Box occupancy and alert metrics in one call."""
        with self._lock:
            self._sync_store()
            users_map = {u.user_id.lower(): u for u in list_users()}
            filter_low = (owner_filter or "all").strip().lower()
            q_clean = (query or "").strip()

            matching_tube_ids: List[str] = []
            rooms_out: List[Dict[str, Any]] = []
            unit_summaries: List[Dict[str, Any]] = []

            for room in self._rooms.values():
                room_units = [u for u in self._units.values() if u.room_id == room.room_id]
                rooms_out.append({"room_id": room.room_id, "name": room.name, "unit_ids": [u.unit_id for u in room_units]})

            for unit in self._units.values():
                unit_racks = sorted(
                    [rk for rk in self._racks.values() if rk.unit_id == unit.unit_id],
                    key=lambda rk: int(getattr(rk, "shelf_level", 1) or 1),
                )
                canon_type = normalize_unit_type(unit.unit_type)
                unit_asset, accent_hex = resolve_unit_asset(canon_type)
                u_occ = 0
                u_tot = 0
                u_vol = 0.0
                u_low = 0
                u_exp = 0
                u_dep = 0
                u_alm = 0
                u_match_ids: List[str] = []
                racks_out: List[Dict[str, Any]] = []
                box_count = 0

                for rack in unit_racks:
                    rack_boxes = [b for b in self._boxes.values() if b.rack_id == rack.rack_id]
                    boxes_out: List[Dict[str, Any]] = []
                    for box in rack_boxes:
                        box_count += 1
                        raw_tubes = [t for t in self._tubes.values() if t.box_id == box.box_id]
                        btubes_pairs: List[Tuple[Tube, Dict[str, Any], bool, str]] = []
                        for t in raw_tubes:
                            rec = t.to_core_record(
                                box=box,
                                freezer_location=unit.name,
                                rack_or_shelf=rack.name,
                            )
                            owner_key = (rec.owner_id or rec.maker_id or t.created_by or "").strip().lower()
                            owner_obj = users_map.get(owner_key)
                            is_alm = bool(owner_obj and owner_obj.has_left_lab)
                            if filter_low == "communal" and not rec.is_communal:
                                continue
                            if filter_low == "alumni" and not is_alm:
                                continue
                            if filter_low not in ("all", "communal", "alumni", "mine") and owner_key != filter_low:
                                continue
                            g = compute_tube_volume_gauge(
                                rec,
                                low_vol_threshold_ul=float(low_volume_threshold_ul),
                                query=q_clean,
                            )
                            gd = asdict(g)
                            gd["status_flags"] = list(g.status_flags)
                            btubes_pairs.append((t, gd, is_alm, owner_key))

                        total_slots = max(1, int(box.row_count) * int(box.col_count))
                        occupied = len(btubes_pairs)
                        occ_pct = round((occupied / float(total_slots)) * 100.0, 2)
                        b_vol = 0.0
                        b_low = 0
                        b_exp = 0
                        b_dep = 0
                        b_alm = 0
                        b_matches: List[str] = []

                        for t, gd, is_alm, _owner_key in btubes_pairs:
                            if t.volume_ul and t.volume_ul > 0:
                                b_vol += float(t.volume_ul)
                            flags = gd["status_flags"]
                            if "LOW_VOL" in flags:
                                b_low += 1
                            if "EXPIRED" in flags:
                                b_exp += 1
                            if "DEPLETED" in flags:
                                b_dep += 1
                            if is_alm:
                                b_alm += 1
                            if gd["is_search_match"]:
                                b_matches.append(t.tube_id)
                                matching_tube_ids.append(t.tube_id)
                                u_match_ids.append(t.tube_id)

                        u_occ += occupied
                        u_tot += total_slots
                        u_vol += b_vol
                        u_low += b_low
                        u_exp += b_exp
                        u_dep += b_dep
                        u_alm += b_alm

                        boxes_out.append(
                            {
                                "box_id": box.box_id,
                                "box_label": box.box_label or box.name,
                                "name": box.name,
                                "box_type": box.box_type,
                                "container_asset": resolve_container_asset(box.box_type),
                                "rows": box.row_count,
                                "cols": box.col_count,
                                "color_tag": box.color_tag,
                                "temperature_target": box.temperature_target,
                                "occupied_slots": occupied,
                                "total_slots": total_slots,
                                "occupancy_pct": occ_pct,
                                "total_volume_ul": round(b_vol, 3),
                                "low_vol_count": b_low,
                                "expired_count": b_exp,
                                "depleted_count": b_dep,
                                "alumni_count": b_alm,
                                "matching_tube_ids": b_matches,
                            }
                        )
                    racks_out.append(
                        {
                            "rack_id": rack.rack_id,
                            "name": rack.name,
                            "shelf_level": rack.shelf_level,
                            "boxes": boxes_out,
                        }
                    )

                u_occ_pct = round((u_occ / float(u_tot)) * 100.0, 2) if u_tot > 0 else 0.0
                unit_summaries.append(
                    {
                        "unit_id": unit.unit_id,
                        "room_id": unit.room_id,
                        "name": unit.name,
                        "unit_type": canon_type,
                        "unit_asset": unit_asset,
                        "accent_hex": accent_hex,
                        "model_number": unit.model_number,
                        "rack_count": len(unit_racks),
                        "box_count": box_count,
                        "occupied_slots": u_occ,
                        "total_slots": u_tot,
                        "occupancy_pct": u_occ_pct,
                        "total_volume_ul": round(u_vol, 3),
                        "low_vol_count": u_low,
                        "expired_count": u_exp,
                        "depleted_count": u_dep,
                        "alumni_count": u_alm,
                        "matching_tube_ids": u_match_ids,
                        "racks": racks_out,
                    }
                )

            return {
                "query": q_clean,
                "owner_filter": owner_filter,
                "rooms": rooms_out,
                "units": unit_summaries,
                "matching_tube_ids": matching_tube_ids,
                "total_units": len(unit_summaries),
                "total_tubes": len(self._tubes),
            }

    def get_unit_layout(self, unit_id: str) -> Dict[str, Any]:
        """Return shelf-sorted racks with box summaries and bottle/carboy tube gauges for a unit."""
        with self._lock:
            self._sync_store()
            unit = self._units.get(unit_id)
            if not unit:
                raise KeyError(f"Storage unit '{unit_id}' not found.")
            canon_type = normalize_unit_type(unit.unit_type)
            unit_asset, accent_hex = resolve_unit_asset(canon_type)

            unit_racks = sorted(
                [rk for rk in self._racks.values() if rk.unit_id == unit_id],
                key=lambda rk: int(getattr(rk, "shelf_level", 1) or 1),
            )
            racks_out: List[Dict[str, Any]] = []
            for rack in unit_racks:
                rack_boxes = [b for b in self._boxes.values() if b.rack_id == rack.rack_id]
                boxes_out: List[Dict[str, Any]] = []
                for box in rack_boxes:
                    btubes = [t for t in self._tubes.values() if t.box_id == box.box_id]
                    gauges = [self._tube_gauge_dict(t, box=box) for t in btubes]
                    total_slots = max(1, int(box.row_count) * int(box.col_count))
                    occupied = len(btubes)
                    boxes_out.append(
                        {
                            "box_id": box.box_id,
                            "box_label": box.box_label or box.name,
                            "name": box.name,
                            "box_type": box.box_type,
                            "container_asset": resolve_container_asset(box.box_type),
                            "rows": box.row_count,
                            "cols": box.col_count,
                            "color_tag": box.color_tag,
                            "occupied_slots": occupied,
                            "total_slots": total_slots,
                            "occupancy_pct": round((occupied / float(total_slots)) * 100.0, 2),
                            "low_vol_count": sum(1 for g in gauges if "LOW_VOL" in g["status_flags"]),
                            "expired_count": sum(1 for g in gauges if "EXPIRED" in g["status_flags"]),
                            "depleted_count": sum(1 for g in gauges if "DEPLETED" in g["status_flags"]),
                            "gauges": gauges,
                        }
                    )
                racks_out.append(
                    {
                        "rack_id": rack.rack_id,
                        "name": rack.name,
                        "shelf_level": rack.shelf_level,
                        "boxes": boxes_out,
                    }
                )

            return {
                "unit": unit.to_dict(),
                "unit_type": canon_type,
                "unit_asset": unit_asset,
                "accent_hex": accent_hex,
                "racks": racks_out,
            }

    def quick_pipette(
        self,
        tube_id: str,
        volume_ul: float,
        increment_freeze_thaw: bool = True,
        user_id: str = "active_researcher",
        note: str = "",
    ) -> Dict[str, Any]:
        """Atomically deduct pipetted volume with SQLite-persisted undo token."""
        try:
            consume = float(volume_ul)
        except (TypeError, ValueError) as exc:
            raise ValueError("volume_ul must be a finite positive number") from exc
        if not math.isfinite(consume) or consume <= 0.0:
            raise ValueError("volume_ul must be strictly > 0 and finite")

        with self._lock:
            store = self._sync_store()
            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")

            prev_state = tube.to_dict()
            prev_vol = tube.volume_ul
            prev_ft = int(tube.freeze_thaw_cycles or 0)
            prev_status = tube.status

            current_vol = float(prev_vol) if prev_vol is not None else 0.0
            overdraw_warning = consume > current_vol
            remaining = max(0.0, round(current_vol - consume, 4))

            tube.volume_ul = remaining
            if increment_freeze_thaw:
                tube.freeze_thaw_cycles = prev_ft + 1
            if remaining <= 0.0:
                tube.status = "Depleted"
            elif tube.initial_volume_ul and tube.initial_volume_ul > 0 and (remaining / tube.initial_volume_ul) <= 0.15:
                tube.status = "Low Vol"
            tube.updated_at = datetime.now(timezone.utc).isoformat()
            store.put_entity("inventory_tube", tube_id, tube.to_dict())

            undo_token = f"undo_{uuid.uuid4().hex[:16]}"
            store.put_entity(
                "inventory_pipette_undo",
                undo_token,
                {
                    "undo_token": undo_token,
                    "tube_id": tube_id,
                    "previous_volume_ul": prev_vol,
                    "previous_freeze_thaw_cycles": prev_ft,
                    "previous_status": prev_status,
                    "consumed_ul": consume,
                    "created_at": tube.updated_at,
                    "user_id": user_id,
                },
            )

            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="QUICK_PIPETTE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=tube.to_dict(),
                metadata={"consumed_ul": consume, "undo_token": undo_token, "note": note},
            )
            self._auto_save()
            box = self._boxes.get(tube.box_id)
            gauge = self._tube_gauge_dict(tube, box=box)
            return {
                "tube": tube.to_dict(),
                "gauge": gauge,
                "undo_token": undo_token,
                "overdraw_warning": overdraw_warning,
            }

    def undo_pipette(
        self,
        tube_id: str,
        undo_token: str,
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Revert a quick_pipette deduction in SQLite and invalidate the undo token."""
        tok = (undo_token or "").strip()
        if not tok:
            raise ValueError("undo_token is required")

        with self._lock:
            store = self._sync_store()
            rec = store.get_entity("inventory_pipette_undo", tok)
            if not rec or rec.get("tube_id") != tube_id:
                raise KeyError(f"Undo token '{tok}' not found or expired for tube '{tube_id}'.")

            tube = self._tubes.get(tube_id)
            if not tube:
                raise KeyError(f"Tube '{tube_id}' not found.")

            prev_state = tube.to_dict()
            tube.volume_ul = rec.get("previous_volume_ul")
            tube.freeze_thaw_cycles = int(rec.get("previous_freeze_thaw_cycles") or 0)
            tube.status = rec.get("previous_status") or "Active"
            tube.updated_at = datetime.now(timezone.utc).isoformat()
            store.put_entity("inventory_tube", tube_id, tube.to_dict())
            store.delete_entity("inventory_pipette_undo", tok)

            self._audit_service.record_event(
                entity_type="tube",
                entity_id=tube_id,
                action="UNDO_PIPETTE",
                performed_by=user_id,
                previous_state=prev_state,
                new_state=tube.to_dict(),
                metadata={"undo_token": tok},
            )
            self._auto_save()
            box = self._boxes.get(tube.box_id)
            gauge = self._tube_gauge_dict(tube, box=box)
            return {
                "tube": tube.to_dict(),
                "gauge": gauge,
                "restored": True,
                "undo_token": tok,
            }

    def undo_last_mutation(
        self,
        tube_id: Optional[str] = None,
        event_id: Optional[str] = None,
        user_id: str = "active_researcher",
    ) -> Dict[str, Any]:
        """Restore previous_state from the AuditService ledger for the last reversible tube mutation."""
        reversible_actions = (
            "CONSUME_TUBE",
            "CONSUME_VOLUME",
            "QUICK_PIPETTE",
            "TUBE_MOVE",
            "UPDATE_TUBE",
            "PLACE_TUBE",
            "DELETE_TUBE",
        )
        with self._lock:
            store = self._sync_store()
            undone_ids = {
                str(row.get("event_id"))
                for row in store.list_entities("inventory_undone_event")
                if row.get("event_id")
            }
            events = self._audit_service.get_trail(entity_type="tube", entity_id=tube_id, limit=200)
            target_evt = None
            for evt in events:
                if evt.event_id in undone_ids:
                    continue
                if event_id is not None and evt.event_id != event_id:
                    continue
                if evt.action in reversible_actions:
                    target_evt = evt
                    break
            if target_evt is None:
                raise KeyError("No reversible tube mutation found to undo.")

            target_tid = target_evt.entity_id
            prev_state = target_evt.previous_state
            current_tube = self._tubes.get(target_tid)
            current_snapshot = current_tube.to_dict() if current_tube else None

            restored_dict: Optional[Dict[str, Any]] = None
            with self._transaction():
                if target_evt.action == "PLACE_TUBE" and prev_state is None:
                    self._tubes.pop(target_tid, None)
                    store.delete_entity("inventory_tube", target_tid)
                elif prev_state is not None:
                    restored_payload = dict(prev_state)
                    restored_payload["version"] = int((current_snapshot or {}).get("version") or restored_payload.get("version") or 1) + 1
                    restored_payload["updated_at"] = datetime.now(timezone.utc).isoformat()
                    restored_obj = Tube.from_dict(restored_payload)
                    self._tubes[target_tid] = restored_obj
                    store.put_entity("inventory_tube", target_tid, restored_obj.to_dict())
                    if target_evt.action == "DELETE_TUBE":
                        store.delete_entity("inventory_tube_trash", target_tid)
                    restored_dict = restored_obj.to_dict()
                else:
                    raise ValueError(f"Audit event '{target_evt.event_id}' lacks a restorable previous_state.")

                store.put_entity(
                    "inventory_undone_event",
                    target_evt.event_id,
                    {
                        "event_id": target_evt.event_id,
                        "action": target_evt.action,
                        "tube_id": target_tid,
                        "undone_by": user_id,
                        "undone_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                self._audit_service.record_event(
                    entity_type="tube",
                    entity_id=target_tid,
                    action="UNDO_TUBE_MUTATION",
                    performed_by=user_id,
                    previous_state=current_snapshot,
                    new_state=restored_dict,
                    metadata={"reverted_event_id": target_evt.event_id, "reverted_action": target_evt.action},
                )
            self._auto_save()
            return {
                "restored": True,
                "undone_event_id": target_evt.event_id,
                "undone_action": target_evt.action,
                "tube_id": target_tid,
                "tube": restored_dict,
            }

    def export_standalone_visual_html(self, theme: str = "minimal-light") -> bytes:
        """Render a standalone offline HTML visual inventory map from SQLite state."""
        with self._lock:
            self._sync_store()
            inv = self._to_core_inventory()
        snap = build_visual_snapshot(inv, theme=theme)
        return render_inventory_workbench_html(snap, theme=theme).encode("utf-8")

    def export_box_labels_csv(self, box_id: str) -> str:
        """Export printable cryo-label CSV for all occupied tubes in a box."""
        from ...tube_usability import export_cryo_labels_csv

        with self._lock:
            self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")
            box_tubes = [
                t.to_core_record(box=box)
                for t in self._tubes.values()
                if t.box_id == box_id
            ]
            return export_cryo_labels_csv(box_tubes)

    def get_tube(self, tube_id: str) -> Optional[Tube]:
        """Retrieve tube by ID."""
        with self._lock:
            self._sync_store()
            return self._tubes.get(tube_id)

    def clear_for_testing(self) -> None:
        """Reset internal inventory state."""
        with self._lock:
            store = self._sync_store()
            with store.transaction():
                store.delete_entities_by_types(
                    (
                        "inventory_room",
                        "inventory_unit",
                        "inventory_rack",
                        "inventory_box",
                        "inventory_tube",
                        "inventory_tube_trash",
                        "inventory_audit_log",
                        "inventory_defrost_map",
                        "inventory_pipette_undo",
                        "inventory_profile",
                    )
                )
                self._rooms.clear()
                self._units.clear()
                self._racks.clear()
                self._boxes.clear()
                self._tubes.clear()
                self._seed_standard_freezer_infrastructure()


_global_inventory_service = InventoryService()


def get_inventory_service() -> InventoryService:
    """
    Get the process-level singleton instance of InventoryService.

    Return Type: InventoryService
    """
    return _global_inventory_service
