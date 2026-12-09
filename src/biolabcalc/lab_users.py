"""Offline SQLite Lab User / Owner Registry, Set-Once Config, and Alumni Offboarding."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import date as _date
from pathlib import Path
from typing import Any, Dict, List, Optional

from .resource_registry import (
    LabResourceRegistry,
    _sanitize_nullable_text,
    get_default_registry_db_path,
)

DEFAULT_USER_CONFIG_REL = os.path.join(".biolabcalc_data", "user_config.json")


def normalize_user_id(raw: str) -> str:
    """Normalize a full name or user identifier into a stable lowercase slug."""
    cleaned = (_sanitize_nullable_text(raw) or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    if not slug:
        raise ValueError(f"Cannot derive valid user_id from {raw!r}")
    return slug


def derive_initials(full_name: str) -> str:
    """Derive 1-4 character uppercase initials from a person's full name."""
    parts = [p for p in re.split(r"[\s_\-]+", (full_name or "").strip()) if p]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0][:2].upper()
    return "".join(p[0].upper() for p in parts[:4])


def get_default_user_config_path(custom_path: Optional[str] = None) -> str:
    """Resolve the set-once local user config file path."""
    if custom_path:
        return str(custom_path)
    env_p = os.environ.get("BIOLABCALC_USER_CONFIG")
    if env_p:
        return env_p
    return os.path.abspath(DEFAULT_USER_CONFIG_REL)


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> str:
    """Atomically write JSON configuration file to disk."""
    target = os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".blc_user_", suffix=".json", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return target


def _is_existing_file(path: Optional[str]) -> bool:
    """Cross-platform safe Path.is_file() guard against multiline or >255 char strings."""
    if not path or "\n" in path or "\r" in path or len(path) >= 255:
        return False
    try:
        return Path(path).is_file()
    except OSError:
        return False


@dataclass(frozen=True)
class LabUser:
    """Immutable lab researcher / steward record with alumni & communal metadata."""

    user_id: str
    full_name: str
    initials: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    default_communal: bool = False
    has_left_lab: bool = False
    left_lab_date: Optional[str] = None
    successor_user_id: Optional[str] = None
    notes: Optional[str] = None

    def __post_init__(self) -> None:
        fname = _sanitize_nullable_text(self.full_name)
        uid_raw = _sanitize_nullable_text(self.user_id)
        if not fname and uid_raw:
            fname = uid_raw
        if not fname:
            raise ValueError("LabUser.full_name is required")
        uid = normalize_user_id(uid_raw or fname)
        init = _sanitize_nullable_text(self.initials) or derive_initials(fname)
        succ = _sanitize_nullable_text(self.successor_user_id)
        succ_norm = normalize_user_id(succ) if succ else None

        object.__setattr__(self, "user_id", uid)
        object.__setattr__(self, "full_name", fname)
        object.__setattr__(self, "initials", init.upper() if init else None)
        object.__setattr__(self, "email", _sanitize_nullable_text(self.email))
        object.__setattr__(self, "role", _sanitize_nullable_text(self.role))
        object.__setattr__(self, "default_communal", bool(self.default_communal))
        object.__setattr__(self, "has_left_lab", bool(self.has_left_lab))
        object.__setattr__(self, "left_lab_date", _sanitize_nullable_text(self.left_lab_date))
        object.__setattr__(self, "successor_user_id", succ_norm)
        object.__setattr__(self, "notes", _sanitize_nullable_text(self.notes))

    @property
    def status_label(self) -> str:
        """Human-readable live status tag (Active or Alumni)."""
        if self.has_left_lab:
            if self.left_lab_date:
                return f"Alumni — Left {self.left_lab_date}"
            return "Alumni"
        return "Active"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id,
            "full_name": self.full_name,
            "initials": self.initials,
            "email": self.email,
            "role": self.role,
            "default_communal": self.default_communal,
            "has_left_lab": self.has_left_lab,
            "left_lab_date": self.left_lab_date,
            "successor_user_id": self.successor_user_id,
            "status_label": self.status_label,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LabUser":
        return cls(
            user_id=str(data.get("user_id") or data.get("active_user_id") or data.get("full_name") or ""),
            full_name=str(data.get("full_name") or data.get("name") or data.get("user_id") or ""),
            initials=data.get("initials"),
            email=data.get("email"),
            role=data.get("role"),
            default_communal=bool(data.get("default_communal", False)),
            has_left_lab=bool(data.get("has_left_lab", False)),
            left_lab_date=data.get("left_lab_date"),
            successor_user_id=data.get("successor_user_id"),
            notes=data.get("notes"),
        )


def _row_to_user(row: Any) -> LabUser:
    return LabUser(
        user_id=row["user_id"],
        full_name=row["full_name"],
        initials=row["initials"],
        email=row["email"],
        role=row["role"],
        default_communal=bool(row["default_communal"]),
        has_left_lab=bool(row["has_left_lab"]),
        left_lab_date=row["left_lab_date"],
        successor_user_id=row["successor_user_id"],
        notes=row["notes"],
    )


def _open_registry(
    db_path: Optional[str] = None,
    registry: Optional[LabResourceRegistry] = None,
) -> LabResourceRegistry:
    return registry if registry is not None else LabResourceRegistry(db_path)


def upsert_user(user: LabUser, db_path: Optional[str] = None) -> LabUser:
    """Insert or update a LabUser record in offline SQLite `lab_users`."""
    reg = _open_registry(db_path)
    conn = reg._connect()
    try:
        conn.execute(
            """
            INSERT INTO lab_users (
                user_id, full_name, initials, email, role,
                default_communal, has_left_lab, left_lab_date,
                successor_user_id, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                full_name=excluded.full_name,
                initials=excluded.initials,
                email=excluded.email,
                role=excluded.role,
                default_communal=excluded.default_communal,
                has_left_lab=excluded.has_left_lab,
                left_lab_date=excluded.left_lab_date,
                successor_user_id=excluded.successor_user_id,
                notes=excluded.notes,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                user.user_id,
                user.full_name,
                user.initials,
                user.email,
                user.role,
                1 if user.default_communal else 0,
                1 if user.has_left_lab else 0,
                user.left_lab_date,
                user.successor_user_id,
                user.notes,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM lab_users WHERE user_id = ?",
            (user.user_id,),
        ).fetchone()
        return _row_to_user(row)
    finally:
        conn.close()


def get_user(
    identifier: str,
    db_path: Optional[str] = None,
    registry: Optional[LabResourceRegistry] = None,
) -> Optional[LabUser]:
    """Lookup a single LabUser by exact user_id, case-insensitive full_name, or initials."""
    q = (_sanitize_nullable_text(identifier) or "").strip()
    if not q:
        return None
    q_low = q.lower()
    slug_cand = re.sub(r"[^a-z0-9]+", "_", q_low).strip("_")

    reg = _open_registry(db_path, registry=registry)
    conn = reg._connect()
    try:
        row = conn.execute(
            "SELECT * FROM lab_users WHERE LOWER(user_id) IN (?, ?) OR LOWER(full_name) = ? OR LOWER(initials) = ? LIMIT 1",
            (q_low, slug_cand, q_low, q_low),
        ).fetchone()
        return _row_to_user(row) if row is not None else None
    finally:
        conn.close()


def resolve_users(
    query: str,
    db_path: Optional[str] = None,
    registry: Optional[LabResourceRegistry] = None,
) -> List[LabUser]:
    """Return all LabUsers matching user_id, full_name, or initials (exact or substring)."""
    q = (_sanitize_nullable_text(query) or "").strip().lower()
    if not q:
        return list_users(db_path=db_path, registry=registry)
    all_users = list_users(db_path=db_path, registry=registry)
    matched: List[LabUser] = []
    for u in all_users:
        if (
            u.user_id.lower() == q
            or (u.initials or "").lower() == q
            or q in u.full_name.lower()
            or q in u.user_id.lower()
        ):
            matched.append(u)
    return matched


def list_users(
    db_path: Optional[str] = None,
    active_only: bool = False,
    alumni_only: bool = False,
    registry: Optional[LabResourceRegistry] = None,
) -> List[LabUser]:
    """List registered lab users filtered optionally by active or alumni status."""
    reg = _open_registry(db_path, registry=registry)
    conn = reg._connect()
    try:
        sql = "SELECT * FROM lab_users"
        clauses: List[str] = []
        if active_only:
            clauses.append("has_left_lab = 0")
        elif alumni_only:
            clauses.append("has_left_lab = 1")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY full_name ASC"
        rows = conn.execute(sql).fetchall()
        return [_row_to_user(r) for r in rows]
    finally:
        conn.close()


def set_active_user(
    user: LabUser,
    db_path: Optional[str] = None,
    config_path: Optional[str] = None,
) -> LabUser:
    """Set the local active researcher ONCE: upserts to SQLite and saves set-once config."""
    saved = upsert_user(user, db_path=db_path)
    cfg_target = get_default_user_config_path(config_path)
    _atomic_write_json(
        cfg_target,
        {
            "active_user_id": saved.user_id,
            "full_name": saved.full_name,
            "initials": saved.initials,
            "role": saved.role,
            "default_communal": saved.default_communal,
        },
    )
    return saved


def get_active_user(
    db_path: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Optional[LabUser]:
    """Resolve active researcher from BIOLABCALC_USER or set-once JSON, hydrated from SQLite."""
    env_user = _sanitize_nullable_text(os.environ.get("BIOLABCALC_USER"))
    if env_user:
        found = get_user(env_user, db_path=db_path)
        if found is not None:
            return found
        return LabUser(user_id=normalize_user_id(env_user), full_name=env_user)

    cfg_file = get_default_user_config_path(config_path)
    if not _is_existing_file(cfg_file):
        return None
    try:
        raw = json.loads(Path(cfg_file).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None

    uid = _sanitize_nullable_text(raw.get("active_user_id") or raw.get("user_id"))
    if uid:
        live = get_user(uid, db_path=db_path)
        if live is not None:
            return live
    if raw.get("full_name") or uid:
        return LabUser.from_dict(raw)
    return None


def mark_user_left_lab(
    user_id: str,
    left_date: Optional[str] = None,
    auto_make_communal: bool = True,
    successor_user_id: Optional[str] = None,
    inventory: Optional[Any] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Mark a researcher as Alumni and optionally promote/reassign their tubes while preserving maker_id."""
    existing = get_user(user_id, db_path=db_path)
    if existing is None:
        raise KeyError(f"Lab user {user_id!r} not found in lab_users registry")

    succ_id: Optional[str] = None
    if successor_user_id:
        succ_rec = get_user(successor_user_id, db_path=db_path)
        succ_id = succ_rec.user_id if succ_rec is not None else normalize_user_id(successor_user_id)

    date_val = _sanitize_nullable_text(left_date) or _date.today().isoformat()
    updated_user = replace(
        existing,
        has_left_lab=True,
        left_lab_date=date_val,
        successor_user_id=succ_id,
    )
    saved_user = upsert_user(updated_user, db_path=db_path)

    tubes_updated_count = 0
    communal_promoted_count = 0
    reassigned_count = 0
    new_inventory = inventory

    if inventory is not None and hasattr(inventory, "tubes"):
        updated_tubes = []
        for tube in inventory.tubes:
            t_owner = (tube.owner_id or "").lower()
            t_maker = (tube.maker_id or "").lower()
            target_uid = saved_user.user_id.lower()
            is_users_tube = (t_owner == target_uid) or (not t_owner and t_maker == target_uid)
            if not is_users_tube:
                updated_tubes.append(tube)
                continue

            changes: Dict[str, Any] = {}
            # Preserve immutable maker_id provenance if previously implicit
            if not tube.maker_id:
                changes["maker_id"] = saved_user.user_id
            if auto_make_communal and not tube.is_communal:
                changes["is_communal"] = True
                communal_promoted_count += 1
            if succ_id and tube.owner_id != succ_id:
                changes["owner_id"] = succ_id
                reassigned_count += 1
            if changes:
                tubes_updated_count += 1
                updated_tubes.append(replace(tube, **changes))
            else:
                updated_tubes.append(tube)
        new_inventory = replace(inventory, tubes=tuple(updated_tubes))

    return {
        "user": saved_user,
        "inventory": new_inventory,
        "tubes_updated_count": tubes_updated_count,
        "communal_promoted_count": communal_promoted_count,
        "reassigned_count": reassigned_count,
    }
