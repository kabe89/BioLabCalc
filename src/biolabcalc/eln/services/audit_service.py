"""
Module: biolabcalc.eln.services.audit_service
Component: Immutable Audit Logging Service for 21 CFR Part 11 Compliance
Architectural Role: Core service providing tamper-evident, append-only, SHA-256 cryptographically
chained audit logging for every lifecycle event, state transition, SOP fork, and inventory movement.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..storage.sqlite_store import SQLiteStore, get_sqlite_store


def _get_audit_log_path() -> Optional[str]:
    env_path = os.environ.get("BIOLABCALC_AUDIT_LOG")
    if env_path:
        return env_path
    storage_dir = os.environ.get("BIOLABCALC_STORAGE_DIR")
    if not storage_dir:
        storage_dir = os.path.join(os.getcwd(), ".biolabcalc_data")
    try:
        os.makedirs(storage_dir, exist_ok=True)
        return os.path.join(storage_dir, "audit_ledger.jsonl")
    except Exception:
        import tempfile
        tmp = os.path.join(tempfile.gettempdir(), "biolabcalc_data")
        try:
            os.makedirs(tmp, exist_ok=True)
            return os.path.join(tmp, "audit_ledger.jsonl")
        except Exception:
            return None


@dataclass(frozen=True)
class AuditEvent:
    """
    Data model representing a single immutable audit event in the ELN/LIMS pipeline.

    Architectural Role: Immutable audit event entity containing full before/after state
    snapshots, actor attribution, timestamp, and cryptographic hash chain links.
    """

    event_id: str
    timestamp: str
    entity_type: str
    entity_id: str
    action: str
    performed_by: str
    previous_state: Optional[Dict[str, Any]]
    new_state: Optional[Dict[str, Any]]
    metadata: Dict[str, Any]
    prev_hash: str
    event_hash: str

    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize audit event to dictionary representation.

        Return Type: Dict[str, Any]
        """
        return asdict(self)


class AuditService:
    """
    Service responsible for maintaining an append-only, cryptographically linked audit ledger.

    Architectural Role: Manages thread-safe audit record persistence, SHA-256 hash chaining,
    querying by entity type/id, and mathematical verification of ledger immutability.
    """

    GENESIS_HASH: str = "0" * 64

    def __init__(self, log_path: Optional[str] = None, store: Optional[SQLiteStore] = None) -> None:
        """
        Initialize the audit service with SQLite persistence and thread lock.
        """
        self._lock = threading.RLock()
        self._events: List[AuditEvent] = []
        self._seq_counter: int = 0
        self._explicit_log_path = log_path is not None
        self._log_path = log_path
        self._explicit_store = store is not None
        self._store = store or get_sqlite_store()
        self._reload_from_store()

    def _sync_store(self) -> SQLiteStore:
        if self._explicit_store:
            return self._store
        current = get_sqlite_store()
        if current is not self._store:
            self._store = current
            self._reload_from_store()
        return self._store

    def _reload_from_store(self) -> None:
        self._events = []
        self._seq_counter = 0
        if self._explicit_log_path and self._log_path and os.path.isfile(self._log_path):
            self._load_from_disk()
            return
        try:
            items = self._store.list_entities("audit_event")
            parsed: List[Tuple[int, AuditEvent]] = []
            for idx, item in enumerate(items):
                seq = int(item.get("seq", idx)) if isinstance(item, dict) and "event" in item else idx
                data = item["event"] if isinstance(item, dict) and "event" in item else item
                event = AuditEvent(
                    event_id=data["event_id"],
                    timestamp=data["timestamp"],
                    entity_type=data["entity_type"],
                    entity_id=data["entity_id"],
                    action=data["action"],
                    performed_by=data["performed_by"],
                    previous_state=data.get("previous_state"),
                    new_state=data.get("new_state"),
                    metadata=data.get("metadata", {}),
                    prev_hash=data["prev_hash"],
                    event_hash=data["event_hash"],
                )
                parsed.append((seq, event))
            parsed.sort(key=lambda pair: pair[0])
            self._events = [pair[1] for pair in parsed]
            if parsed:
                self._seq_counter = max(pair[0] for pair in parsed) + 1
        except Exception:
            pass

    def export_state_dict(self) -> Dict[str, Any]:
        with self._lock:
            self._sync_store()
            return {"events": [e.to_dict() for e in self._events]}

    def import_state_dict(self, state: Dict[str, Any]) -> None:
        with self._lock:
            store = self._sync_store()
            for idx, data in enumerate(state.get("events", [])):
                event = AuditEvent(
                    event_id=data["event_id"],
                    timestamp=data["timestamp"],
                    entity_type=data["entity_type"],
                    entity_id=data["entity_id"],
                    action=data["action"],
                    performed_by=data["performed_by"],
                    previous_state=data.get("previous_state"),
                    new_state=data.get("new_state"),
                    metadata=data.get("metadata", {}),
                    prev_hash=data["prev_hash"],
                    event_hash=data["event_hash"],
                )
                self._events.append(event)
                store.put_entity("audit_event", event.event_id, {"seq": self._seq_counter, "event": event.to_dict()})
                self._seq_counter += 1

    def _load_from_disk(self) -> None:
        if not self._log_path or not os.path.isfile(self._log_path):
            return
        try:
            with open(self._log_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    event = AuditEvent(
                        event_id=data["event_id"],
                        timestamp=data["timestamp"],
                        entity_type=data["entity_type"],
                        entity_id=data["entity_id"],
                        action=data["action"],
                        performed_by=data["performed_by"],
                        previous_state=data.get("previous_state"),
                        new_state=data.get("new_state"),
                        metadata=data.get("metadata", {}),
                        prev_hash=data["prev_hash"],
                        event_hash=data["event_hash"],
                    )
                    self._events.append(event)
        except Exception:
            pass

    def _calculate_hash(
        self,
        event_id: str,
        timestamp: str,
        entity_type: str,
        entity_id: str,
        action: str,
        performed_by: str,
        previous_state: Optional[Dict[str, Any]],
        new_state: Optional[Dict[str, Any]],
        metadata: Dict[str, Any],
        prev_hash: str,
    ) -> str:
        """
        Calculate deterministic SHA-256 hash for audit event payload.

        Parameter event_id (str): Unique identifier for event.
        Parameter timestamp (str): ISO 8601 UTC timestamp.
        Parameter entity_type (str): Type of entity affected.
        Parameter entity_id (str): Identifier of entity affected.
        Parameter action (str): Action performed (e.g. CREATE, UPDATE, TUBE_MOVE).
        Parameter performed_by (str): Username or role of actor.
        Parameter previous_state (Optional[Dict[str, Any]]): State prior to mutation.
        Parameter new_state (Optional[Dict[str, Any]]): State following mutation.
        Parameter metadata (Dict[str, Any]): Additional operational context.
        Parameter prev_hash (str): Hash of preceding audit event in ledger.
        Return Type: str (hex-encoded 64 character SHA-256 string).
        """
        canonical_repr = json.dumps(
            {
                "event_id": event_id,
                "timestamp": timestamp,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "action": action,
                "performed_by": performed_by,
                "previous_state": previous_state,
                "new_state": new_state,
                "metadata": metadata,
                "prev_hash": prev_hash,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical_repr.encode("utf-8")).hexdigest()

    def record_event(
        self,
        entity_type: str,
        entity_id: str,
        action: str,
        performed_by: str,
        previous_state: Optional[Dict[str, Any]] = None,
        new_state: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AuditEvent:
        """
        Record a new immutable audit event in the ledger.

        Parameter entity_type (str): Category of entity (e.g. campaign, daily_entry, tube, sop).
        Parameter entity_id (str): Unique identifier of target entity.
        Parameter action (str): Action verb (CREATE, UPDATE, DELETE, TUBE_MOVE, SOP_FORK, POOL).
        Parameter performed_by (str): Actor attributing identity (e.g. pi_admin, active_researcher).
        Parameter previous_state (Optional[Dict[str, Any]]): State snapshot before change.
        Parameter new_state (Optional[Dict[str, Any]]): State snapshot after change.
        Parameter metadata (Optional[Dict[str, Any]]): Ancillary metadata.
        Return Type: AuditEvent (the committed immutable record).
        """
        with self._lock:
            store = self._sync_store()
            event_id = str(uuid.uuid4())
            timestamp = datetime.now(timezone.utc).isoformat()
            prev_hash = self._events[-1].event_hash if self._events else self.GENESIS_HASH
            meta = metadata or {}

            event_hash = self._calculate_hash(
                event_id=event_id,
                timestamp=timestamp,
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                performed_by=performed_by,
                previous_state=previous_state,
                new_state=new_state,
                metadata=meta,
                prev_hash=prev_hash,
            )

            event = AuditEvent(
                event_id=event_id,
                timestamp=timestamp,
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                performed_by=performed_by,
                previous_state=previous_state,
                new_state=new_state,
                metadata=meta,
                prev_hash=prev_hash,
                event_hash=event_hash,
            )
            self._events.append(event)
            try:
                store.put_entity(
                    "audit_event",
                    event_id,
                    {"seq": self._seq_counter, "event": event.to_dict()},
                )
                self._seq_counter += 1
            except Exception as exc:
                logging.getLogger(__name__).error("Failed to persist audit event %s to SQLite: %s", event_id, exc)
            if self._log_path:
                try:
                    with open(self._log_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(event.to_dict()) + "\n")
                except Exception as exc:
                    logging.getLogger(__name__).error("Failed to append audit event %s to log file: %s", event_id, exc)
            return event

    def get_trail(
        self,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[AuditEvent]:
        """
        Retrieve audit trail records filtered by entity criteria, reverse chronological.

        Parameter entity_type (Optional[str]): Optional filter by entity type.
        Parameter entity_id (Optional[str]): Optional filter by entity ID.
        Parameter limit (int): Maximum records to retrieve (default: 100).
        Return Type: List[AuditEvent]
        """
        with self._lock:
            self._sync_store()
            out: List[AuditEvent] = []
            for e in reversed(self._events):
                if entity_type is not None and e.entity_type != entity_type:
                    continue
                if entity_id is not None and e.entity_id != entity_id:
                    continue
                out.append(e)
                if limit > 0 and len(out) >= limit:
                    break
            return out

    def verify_integrity(self) -> Tuple[bool, Optional[str]]:
        """
        Verify the mathematical integrity and unbroken cryptographic chain of the ledger.

        Return Type: Tuple[bool, Optional[str]]
            - bool: True if ledger is intact, False if tampering or broken hash chain detected.
            - Optional[str]: Detailed diagnostic error message if corrupted, None if valid.
        """
        with self._lock:
            self._sync_store()
            if not self._events:
                return True, None

            expected_prev_hash = self.GENESIS_HASH
            for index, event in enumerate(self._events):
                if event.prev_hash != expected_prev_hash:
                    return (
                        False,
                        f"Hash chain broken at index {index}: event {event.event_id} "
                        f"expected prev_hash {expected_prev_hash}, found {event.prev_hash}",
                    )

                recalculated = self._calculate_hash(
                    event_id=event.event_id,
                    timestamp=event.timestamp,
                    entity_type=event.entity_type,
                    entity_id=event.entity_id,
                    action=event.action,
                    performed_by=event.performed_by,
                    previous_state=event.previous_state,
                    new_state=event.new_state,
                    metadata=event.metadata,
                    prev_hash=event.prev_hash,
                )
                if recalculated != event.event_hash:
                    return (
                        False,
                        f"Event payload tampering detected at index {index}: event {event.event_id} "
                        f"computed {recalculated}, stored {event.event_hash}",
                    )
                expected_prev_hash = event.event_hash

            return True, None

    def clear_for_testing(self) -> None:
        """
        Reset internal audit ledger state. For unit testing harness use only.

        """
        with self._lock:
            store = self._sync_store()
            for ev in list(self._events):
                try:
                    store.delete_entity("audit_event", ev.event_id)
                except Exception:
                    pass
            self._events.clear()
            self._seq_counter = 0
            if self._log_path and os.path.exists(self._log_path):
                try:
                    os.remove(self._log_path)
                except Exception:
                    pass


_global_audit_service = AuditService()


def get_audit_service() -> AuditService:
    """
    Get the process-level singleton instance of AuditService.

    Return Type: AuditService
    """
    return _global_audit_service
