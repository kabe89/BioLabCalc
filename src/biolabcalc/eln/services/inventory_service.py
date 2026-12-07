"""
Module: biolabcalc.eln.services.inventory_service
Component: Spatial Freezer Hierarchy, 2D Grid Occupancy & End-to-End Sample Lineage Engine
Architectural Role: Core service governing laboratory cold-chain spatial hierarchy
(Room -> Storage Unit -> Rack -> Box -> Tube Slot), 2D box grid slot occupancy management,
tube relocation with immutable audit logging, and graph-based upstream sample lineage resolution.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .audit_service import get_audit_service
from .campaign_service import get_campaign_service
from .fplc_service import get_fplc_service
from .sequence_service import get_sequence_service
from ..storage.sqlite_store import SQLiteStore, get_sqlite_store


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
    2D coordinate cryogenic or storage box (9x9 or 10x10 grid).

    Architectural Role: Defines 2D grid slot coordinate boundaries (e.g. A1 to I9).
    """

    box_id: str
    rack_id: str
    name: str
    box_type: str  # 9x9, 10x10
    row_count: int
    col_count: int
    temperature_target: str

    def to_dict(self) -> Dict[str, Any]:
        """Serialize box to dictionary."""
        return asdict(self)


@dataclass
class Tube:
    """
    Individual sample tube placed at a specific box grid slot.

    Architectural Role: Sample entity recording lineage pointers, volume, concentration, and location.
    """

    tube_id: str
    barcode: str
    sample_name: str
    box_id: str
    slot: str  # e.g. 'A1', 'B4', 'I9'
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

    def to_dict(self) -> Dict[str, Any]:
        """Serialize tube to dictionary."""
        return asdict(self)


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
        self._store = store or get_sqlite_store()
        self._reload_from_store()

        if self._storage_path and os.path.exists(self._storage_path):
            self.load_state(self._storage_path)
        elif not self._rooms and not self._boxes and not self._tubes:
            self._seed_standard_freezer_infrastructure()

    def _sync_store(self) -> SQLiteStore:
        if self._explicit_store:
            return self._store
        current = get_sqlite_store()
        if current is not self._store:
            self._store = current
            self._reload_from_store()
            if not self._rooms and not self._boxes and not self._tubes:
                self._seed_standard_freezer_infrastructure()
        return self._store

    def _reload_from_store(self) -> None:
        self._rooms.clear()
        self._units.clear()
        self._racks.clear()
        self._boxes.clear()
        self._tubes.clear()
        try:
            for r_data in self._store.list_entities("inventory_room"):
                r = Room(**r_data)
                self._rooms[r.room_id] = r
            for u_data in self._store.list_entities("inventory_unit"):
                u = StorageUnit(**u_data)
                self._units[u.unit_id] = u
            for rk_data in self._store.list_entities("inventory_rack"):
                rk = Rack(**rk_data)
                self._racks[rk.rack_id] = rk
            for b_data in self._store.list_entities("inventory_box"):
                b = Box(**b_data)
                self._boxes[b.box_id] = b
            for t_data in self._store.list_entities("inventory_tube"):
                t = Tube(**t_data)
                self._tubes[t.tube_id] = t
        except Exception:
            pass

    def _persist_all_to_store(self) -> None:
        for r in self._rooms.values():
            self._store.put_entity("inventory_room", r.room_id, r.to_dict())
        for u in self._units.values():
            self._store.put_entity("inventory_unit", u.unit_id, u.to_dict())
        for rk in self._racks.values():
            self._store.put_entity("inventory_rack", rk.rack_id, rk.to_dict())
        for b in self._boxes.values():
            self._store.put_entity("inventory_box", b.box_id, b.to_dict())
        for t in self._tubes.values():
            self._store.put_entity("inventory_tube", t.tube_id, t.to_dict())

    def _auto_save(self) -> None:
        if self._storage_path:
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
                b = Box(**b_data)
                self._boxes[b.box_id] = b
                store.put_entity("inventory_box", b.box_id, b.to_dict())
            for t_data in state.get("tubes", []):
                t = Tube(**t_data)
                self._tubes[t.tube_id] = t
                store.put_entity("inventory_tube", t.tube_id, t.to_dict())

    def save_state(self, filepath: Optional[str] = None) -> str:
        """Persist inventory state atomically to disk."""
        target_path = filepath or self._storage_path or os.path.expanduser("~/.biolabcalc/inventory.json")
        dir_name = os.path.dirname(os.path.abspath(target_path))
        if dir_name and not os.path.exists(dir_name):
            os.makedirs(dir_name, exist_ok=True)
        data = self.export_state_dict()
        temp_fd, temp_file = tempfile.mkstemp(dir=dir_name, prefix=".tmp_inv_", suffix=".json")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(temp_file, target_path)
        except Exception:
            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except OSError:
                    pass
            raise
        return target_path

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
    ) -> Box:
        """
        Create a 2D grid storage box (9x9 or 10x10).

        Parameter rack_id (str): Rack containing box.
        Parameter name (str): Box title.
        Parameter box_type (str): '9x9' (81 slots) or '10x10' (100 slots).
        Parameter temperature_target (str): Target temperature (e.g. -80C).
        Return Type: Box
        """
        with self._lock:
            store = self._sync_store()
            if rack_id not in self._racks:
                raise KeyError(f"Rack '{rack_id}' not found.")

            rows = 10 if box_type == "10x10" else 9
            cols = 10 if box_type == "10x10" else 9
            box_id = f"BOX-{uuid.uuid4().hex[:6].upper()}"
            box = Box(
                box_id=box_id,
                rack_id=rack_id,
                name=name,
                box_type=box_type,
                row_count=rows,
                col_count=cols,
                temperature_target=temperature_target,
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
                                    "concentration_mg_ml": tube.concentration_mg_ml,
                                    "volume_ul": tube.volume_ul,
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
                "box_type": box.box_type,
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
    ) -> Tube:
        """
        Place a new sample tube into a designated box slot, verifying slot availability.

        Parameter box_id (str): Target box ID.
        Parameter slot (str): Coordinate slot (e.g. 'A1', 'I9').
        Parameter sample_name (str): Label for sample.
        Parameter volume_ul (float): Aliquot volume in microliters.
        Parameter concentration_mg_ml (Optional[float]): Concentration in mg/mL.
        Parameter barcode (Optional[str]): 2D barcode (auto-generated if omitted).
        Parameter construct_id (Optional[str]): Source construct ID.
        Parameter pool_id (Optional[str]): Source FPLC pool ID.
        Parameter daily_entry_id (Optional[str]): Origin daily notebook entry ID.
        Parameter campaign_id (Optional[str]): Origin experimental campaign ID.
        Parameter nanodrop_id (Optional[str]): Associated NanoDrop measurement ID.
        Parameter notes (str): Notes.
        Parameter user_id (str): Operator placing tube.
        Return Type: Tube
        """
        with self._lock:
            store = self._sync_store()
            box = self._boxes.get(box_id)
            if not box:
                raise KeyError(f"Box '{box_id}' not found.")

            norm_slot = self._validate_slot(slot, box.row_count, box.col_count)

            # Check if slot already occupied
            existing = next((t for t in self._tubes.values() if t.box_id == box_id and t.slot == norm_slot), None)
            if existing:
                raise ValueError(
                    f"Slot '{norm_slot}' in Box '{box_id}' is already occupied by Tube '{existing.tube_id}' ({existing.sample_name})."
                )

            tube_id = f"TUBE-{uuid.uuid4().hex[:8].upper()}"
            bc = barcode or f"BC-{uuid.uuid4().hex[:8].upper()}"
            now_iso = datetime.now(timezone.utc).isoformat()

            tube = Tube(
                tube_id=tube_id,
                barcode=bc,
                sample_name=sample_name,
                box_id=box_id,
                slot=norm_slot,
                volume_ul=volume_ul,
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

    def get_tube(self, tube_id: str) -> Optional[Tube]:
        """Retrieve tube by ID."""
        with self._lock:
            self._sync_store()
            return self._tubes.get(tube_id)

    def clear_for_testing(self) -> None:
        """Reset internal inventory state."""
        with self._lock:
            store = self._sync_store()
            for eid in list(self._rooms.keys()):
                store.delete_entity("inventory_room", eid)
            for eid in list(self._units.keys()):
                store.delete_entity("inventory_unit", eid)
            for eid in list(self._racks.keys()):
                store.delete_entity("inventory_rack", eid)
            for eid in list(self._boxes.keys()):
                store.delete_entity("inventory_box", eid)
            for eid in list(self._tubes.keys()):
                store.delete_entity("inventory_tube", eid)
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
