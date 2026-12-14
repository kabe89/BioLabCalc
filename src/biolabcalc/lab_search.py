"""Unified relevance-ranked smart search across tubes, reagents, sequences, proteins, and lab users."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Set

from .lab_users import (
    LabUser,
    list_users,
    resolve_users,
)
from .resource_registry import LabResourceRegistry, clean_sequence
from .tube_inventory import (
    TubeInventory,
    TubeRecord,
    sequence_links_match,
    text_matches_lab_query,
)

_COMMUNAL_CATEGORIES = frozenset({"buffer", "loading buffer", "reagent", "dye", "antibiotic", "media"})


def _build_user_maps(
    user_db_path: Optional[str] = None,
    registry: Optional[LabResourceRegistry] = None,
) -> Dict[str, LabUser]:
    """Load all lab_users keyed by lowercase user_id for fast enrichment."""
    users = list_users(db_path=user_db_path, registry=registry)
    return {u.user_id.lower(): u for u in users}


def _matching_user_tokens(
    query_str: Optional[str],
    user_db_path: Optional[str],
    registry: Optional[LabResourceRegistry] = None,
) -> Set[str]:
    """Resolve user filter string into lowercase matching user_ids, full names, and initials."""
    if not query_str:
        return set()
    q_low = query_str.strip().lower()
    tokens: Set[str] = {q_low}
    for u in resolve_users(query_str, db_path=user_db_path, registry=registry):
        tokens.add(u.user_id.lower())
        tokens.add(u.full_name.lower())
        if u.initials:
            tokens.add(u.initials.lower())
    return tokens


def _matches_user_tokens(
    raw_id_or_name: Optional[str],
    tokens: Set[str],
    users_by_id: Dict[str, LabUser],
) -> bool:
    """Check whether an owner/maker identifier matches resolved user tokens."""
    if not tokens:
        return True
    if not raw_id_or_name:
        return False
    val_low = raw_id_or_name.strip().lower()
    if val_low in tokens or any(tok in val_low for tok in tokens if len(tok) >= 2):
        return True
    u = users_by_id.get(val_low)
    if u is not None:
        if u.user_id.lower() in tokens or u.full_name.lower() in tokens:
            return True
        if u.initials and u.initials.lower() in tokens:
            return True
    return False


def _score_text_match(
    q_low: str,
    primary_name: str,
    aliases: List[str],
    acronym: Optional[str],
    extra_haystack: str,
) -> Optional[int]:
    """Compute relevance score: exact (100) > alias (85) > prefix (70) > name substr (60) > token (55) > metadata (50)."""
    if not q_low:
        return 40
    pname_low = (primary_name or "").strip().lower()
    acro_low = (acronym or "").strip().lower()
    alias_lows = [str(a).strip().lower() for a in aliases if str(a).strip()]

    if pname_low == q_low or (acro_low and acro_low == q_low):
        return 100
    if any(a == q_low for a in alias_lows):
        return 85
    if pname_low.startswith(q_low) or any(a.startswith(q_low) for a in alias_lows):
        return 70
    if q_low in pname_low or (acro_low and q_low in acro_low) or any(q_low in a for a in alias_lows):
        return 60
    name_space = " ".join(p for p in [primary_name, acronym, *aliases] if p)
    if name_space and text_matches_lab_query(q_low, name_space):
        return 55
    if text_matches_lab_query(q_low, extra_haystack):
        return 50
    return None


def _enrich_owner_metadata(
    maker_id: Optional[str],
    owner_id: Optional[str],
    is_communal: bool,
    users_by_id: Dict[str, LabUser],
) -> Dict[str, Any]:
    """Attach live SQLite user metadata (name, initials, Alumni/Active, successor)."""
    eff_owner = owner_id or maker_id
    eff_maker = maker_id or owner_id
    owner_rec = users_by_id.get(eff_owner.lower()) if eff_owner else None
    maker_rec = users_by_id.get(eff_maker.lower()) if eff_maker else None
    succ_rec = (
        users_by_id.get(owner_rec.successor_user_id.lower())
        if (owner_rec and owner_rec.successor_user_id)
        else None
    )

    return {
        "maker_id": eff_maker,
        "owner_id": eff_owner,
        "owner_name": owner_rec.full_name if owner_rec else eff_owner,
        "owner_initials": owner_rec.initials if owner_rec else None,
        "owner_role": owner_rec.role if owner_rec else None,
        "owner_has_left_lab": bool(owner_rec.has_left_lab) if owner_rec else False,
        "maker_has_left_lab": bool(maker_rec.has_left_lab) if maker_rec else False,
        "owner_status": owner_rec.status_label if owner_rec else ("Active" if eff_owner else None),
        "successor_user_id": owner_rec.successor_user_id if owner_rec else None,
        "successor_name": succ_rec.full_name if succ_rec else None,
        "is_communal": bool(is_communal),
    }


def _tube_location_string(tube: TubeRecord) -> str:
    parts = [p for p in (tube.freezer_location, tube.box_label, tube.slot) if p]
    return " > ".join(parts) if parts else "-"


def _catalog_item_haystack(item: Dict[str, Any]) -> str:
    return " ".join(
        str(p)
        for p in (
            item.get("name"),
            item.get("acronym"),
            " ".join(item.get("alt_names") or []),
            item.get("category"),
            item.get("protein_type"),
            item.get("cycle_number"),
            item.get("composition_summary"),
            item.get("vendor"),
            item.get("reference_number"),
            item.get("notes"),
            item.get("sequence"),
            json.dumps(item.get("custom_fields") or {}),
        )
        if p
    )


def search_lab_inventory(
    query: str = "",
    inventory: Optional[TubeInventory] = None,
    registry: Optional[LabResourceRegistry] = None,
    user_db_path: Optional[str] = None,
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
    extra_catalog: Optional[List[Dict[str, Any]]] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Unified relevance-ranked search across freezer tubes, general reagents, and registry items."""
    effective_db_path = user_db_path or (registry.db_path if registry is not None else None)
    shared_reg = registry if (registry is not None and (user_db_path is None or registry.db_path == user_db_path)) else None
    users_by_id = _build_user_maps(effective_db_path, registry=shared_reg)

    owner_tokens = _matching_user_tokens(owner, effective_db_path, registry=shared_reg)
    maker_tokens = _matching_user_tokens(maker, effective_db_path, registry=shared_reg)

    q_low = (query or "").strip().lower()
    seq_q = clean_sequence(seq_query).lower() if seq_query else ""
    st_low = (sample_type or "").strip().lower()
    cyc_low = (cycle_number or "").strip().lower()
    box_low = (box_label or "").strip().lower()
    frz_low = (freezer or "").strip().lower()

    catalog_items: List[Dict[str, Any]] = []
    if registry is not None:
        catalog_items.extend(registry.search_catalog(query="", category=None, include_sequence_match=True))
    if extra_catalog:
        seen_names = {str(it.get("name") or "").strip().lower() for it in catalog_items}
        for ec in extra_catalog:
            ec_name = str(ec.get("name") or "").strip().lower()
            if ec_name and ec_name not in seen_names:
                catalog_items.append(ec)
                seen_names.add(ec_name)

    matched_cat_names: Set[str] = set()
    matched_cat_seqs: List[str] = []
    for item in catalog_items:
        item_hay = _catalog_item_haystack(item)
        item_seq = item.get("sequence")
        q_ok = (not q_low) or text_matches_lab_query(q_low, item_hay)
        s_ok = (not seq_q) or (
            bool(item_seq)
            and (
                seq_q in clean_sequence(str(item_seq)).lower()
                or sequence_links_match(seq_q, str(item_seq))
            )
        )
        if q_ok and s_ok and (q_low or seq_q):
            for nm in [item.get("name"), item.get("acronym"), *(item.get("alt_names") or [])]:
                if nm and str(nm).strip():
                    matched_cat_names.add(str(nm).strip().lower())
            if item_seq:
                matched_cat_seqs.append(str(item_seq))

    hits: List[Dict[str, Any]] = []

    # 1. Physical tubes & general reagent bottles
    if inventory is not None:
        for tube in inventory.tubes:
            eff_status = tube.effective_status
            if in_stock_only and (eff_status in ("Depleted", "Empty") or (tube.volume_ul is not None and tube.volume_ul <= 0)):
                continue
            if st_low and st_low not in (tube.sample_type or "").lower() and st_low not in (tube.protein_type or "").lower():
                continue
            if cyc_low and (tube.cycle_number or "").lower() != cyc_low:
                continue
            if box_low and box_low not in (tube.box_label or "").lower() and box_low != (tube.box_id or "").lower():
                continue
            if frz_low and frz_low not in (tube.freezer_location or "").lower():
                continue

            cf_dict = tube.custom_fields_dict()
            tube_refs = {
                str(x).strip().lower()
                for x in (
                    tube.sample_name,
                    tube.sequence_ref,
                    cf_dict.get("construct_id"),
                    *tube.alt_names,
                )
                if x and str(x).strip()
            }
            linked_items: List[Dict[str, Any]] = []
            for item in catalog_items:
                item_keys = {
                    str(k).strip().lower()
                    for k in [item.get("name"), item.get("acronym")] + list(item.get("alt_names") or [])
                    if k and str(k).strip()
                }
                if (tube_refs & item_keys) or (
                    tube.sequence and item.get("sequence") and sequence_links_match(tube.sequence, str(item["sequence"]))
                ):
                    linked_items.append(item)

            if seq_q:
                direct_seq_ok = bool(
                    tube.sequence
                    and (
                        seq_q in clean_sequence(tube.sequence).lower()
                        or sequence_links_match(seq_q, tube.sequence)
                    )
                )
                linked_seq_ok = any(
                    bool(li.get("sequence"))
                    and (
                        seq_q in clean_sequence(str(li["sequence"])).lower()
                        or sequence_links_match(seq_q, str(li["sequence"]))
                    )
                    for li in linked_items
                )
                if not (direct_seq_ok or linked_seq_ok):
                    continue

            owner_meta = _enrich_owner_metadata(
                tube.maker_id,
                tube.owner_id or tube.owner,
                bool(tube.is_communal),
                users_by_id,
            )

            if owner_tokens and not _matches_user_tokens(owner_meta["owner_id"], owner_tokens, users_by_id):
                continue
            if maker_tokens and not _matches_user_tokens(owner_meta["maker_id"], maker_tokens, users_by_id):
                continue
            if communal_only and not owner_meta["is_communal"]:
                continue
            if personal_only and owner_meta["is_communal"]:
                continue
            if active_owners_only and owner_meta["owner_has_left_lab"]:
                continue
            if left_lab_only:
                check_left = owner_meta["maker_has_left_lab"] if maker_tokens else owner_meta["owner_has_left_lab"]
                if not check_left:
                    continue

            cf_json = json.dumps(cf_dict) if tube.custom_fields else ""
            linked_hay = " ".join(_catalog_item_haystack(li) for li in linked_items)
            haystack = " ".join(
                str(p)
                for p in (
                    tube.tube_id,
                    tube.sample_name,
                    " ".join(tube.alt_names),
                    tube.sample_type,
                    tube.protein_type,
                    tube.cycle_number,
                    tube.composition_summary,
                    tube.buffer_or_solvent,
                    tube.reference_number,
                    tube.vendor,
                    tube.box_label,
                    tube.freezer_location,
                    tube.slot,
                    tube.notes,
                    tube.sequence_ref,
                    tube.sequence,
                    owner_meta.get("owner_name"),
                    owner_meta.get("owner_initials"),
                    cf_json,
                    linked_hay,
                )
                if p
            )
            score = _score_text_match(q_low, tube.sample_name, list(tube.alt_names), None, haystack)
            matched_via = None
            if score is None and q_low:
                if (tube_refs & matched_cat_names) or (
                    tube.sequence and any(sequence_links_match(tube.sequence, cs) for cs in matched_cat_seqs)
                ):
                    score = 52
                    matched_via = "Linked sequence/protein"
            if score is None:
                continue
            if matched_via is None and linked_items and q_low and not text_matches_lab_query(q_low, tube.sample_name):
                matched_via = f"Linked {linked_items[0].get('name')}"

            row = {
                "entity_type": "tube",
                "score": score,
                "id": tube.tube_id,
                "name": tube.sample_name,
                "alt_names": list(tube.alt_names),
                "category": tube.sample_type or "General",
                "protein_type": tube.protein_type,
                "cycle_number": tube.cycle_number,
                "location": _tube_location_string(tube),
                "freezer_location": tube.freezer_location,
                "box_id": tube.box_id,
                "box_label": tube.box_label,
                "box_color": tube.box_color,
                "slot": tube.slot,
                "volume_ul": tube.volume_ul,
                "volume_unit": tube.volume_unit,
                "concentration_value": tube.concentration_value,
                "concentration_unit": tube.concentration_unit,
                "mw_da": tube.effective_mw_da,
                "composition_summary": tube.composition_summary,
                "buffer_or_solvent": tube.buffer_or_solvent,
                "sequence_ref": tube.sequence_ref,
                "sequence": tube.sequence,
                "linked_resources": [str(li.get("name")) for li in linked_items if li.get("name")],
                "matched_via": matched_via,
                "custom_fields": cf_dict,
                "reference_number": tube.reference_number,
                "status": eff_status,
            }
            row.update(owner_meta)
            hits.append(row)

    # 2. Registry items (sequences, proteins, lab_resources, standard acronyms)
    # Physical box/freezer/stock filters only apply to actual tubes
    if (registry is not None or extra_catalog) and not box_low and not frz_low and not in_stock_only:
        for item in catalog_items:
            cat = str(item.get("category") or "resource")
            if st_low and st_low not in cat.lower() and st_low not in str(item.get("protein_type") or "").lower():
                continue
            item_cyc = item.get("cycle_number")
            if cyc_low and (str(item_cyc or "").lower() != cyc_low):
                continue
            item_seq = item.get("sequence")
            if seq_q and (
                not item_seq
                or (
                    seq_q not in clean_sequence(str(item_seq)).lower()
                    and not sequence_links_match(seq_q, str(item_seq))
                )
            ):
                continue

            item_author = item.get("author_name") or item.get("owner_id")
            item_comm = bool(
                item.get("is_communal")
                if item.get("is_communal") is not None
                else (cat.lower() in _COMMUNAL_CATEGORIES)
            )
            owner_meta = _enrich_owner_metadata(item_author, item_author, item_comm, users_by_id)

            if owner_tokens and not _matches_user_tokens(owner_meta["owner_id"], owner_tokens, users_by_id):
                continue
            if maker_tokens and not _matches_user_tokens(owner_meta["maker_id"], maker_tokens, users_by_id):
                continue
            if communal_only and not owner_meta["is_communal"]:
                continue
            if personal_only and owner_meta["is_communal"]:
                continue
            if active_owners_only and owner_meta["owner_has_left_lab"]:
                continue
            if left_lab_only and not owner_meta["owner_has_left_lab"]:
                continue

            haystack = _catalog_item_haystack(item)
            score = _score_text_match(
                q_low,
                str(item.get("name") or ""),
                list(item.get("alt_names") or []),
                item.get("acronym"),
                haystack,
            )
            if score is None:
                continue

            entity_kind = "resource"
            if cat.lower() in ("dna", "rna", "aptamer", "primer", "plasmid"):
                entity_kind = "sequence"
            elif "protein" in cat.lower() or "enzyme" in cat.lower() or "antibody" in cat.lower():
                entity_kind = "protein"

            row = {
                "entity_type": entity_kind,
                "score": score,
                "id": item.get("name"),
                "name": item.get("name"),
                "acronym": item.get("acronym"),
                "alt_names": list(item.get("alt_names") or []),
                "category": cat,
                "cycle_number": item_cyc,
                "location": "Registry Catalog",
                "freezer_location": None,
                "box_id": None,
                "box_label": None,
                "box_color": None,
                "slot": None,
                "volume_ul": None,
                "volume_unit": None,
                "concentration_value": item.get("concentration_value"),
                "concentration_unit": item.get("concentration_unit"),
                "mw_da": item.get("mw_da"),
                "composition_summary": item.get("composition_summary"),
                "sequence": item_seq,
                "custom_fields": item.get("custom_fields") or {},
                "reference_number": item.get("reference_number"),
                "status": "Catalog",
            }
            row.update(owner_meta)
            hits.append(row)

    hits.sort(key=lambda r: (-int(r.get("score", 0)), str(r.get("name") or "").lower()))
    if limit and limit > 0:
        return hits[:limit]
    return hits
