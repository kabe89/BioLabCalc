"""
Module: biolabcalc.eln.api.routes.search
Component: Unified Multi-Modal Search REST Endpoints
Architectural Role: REST routes exposing cross-cutting search across campaigns, daily notebook entries,
sequence constructs, cryogenic inventory tubes, FPLC fraction pools, gel records, and immutable audit logs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ...services.audit_service import get_audit_service
from ...services.campaign_service import get_campaign_service
from ...services.fplc_service import get_fplc_service
from ...services.gel_service import get_gel_service
from ...services.inventory_service import get_inventory_service
from ...services.sequence_service import get_sequence_service
from ....tube_inventory import sequence_links_match, text_matches_lab_query
from ..auth import UserSession, get_auth_service
from ..router import Router

router = Router(prefix="/api/search")
campaign_service = get_campaign_service()
sequence_service = get_sequence_service()
inventory_service = get_inventory_service()
fplc_service = get_fplc_service()
gel_service = get_gel_service()
audit_service = get_audit_service()
auth_service = get_auth_service()


@router.get("")
def search(
    q: Optional[str] = None,
    entity_type: Optional[str] = None,
    limit: int = 50,
    current_user: Optional[UserSession] = None,
) -> Dict[str, Any]:
    """
    Execute unified keyword search across all ELN/LIMS entities.

    Parameter q (Optional[str]): Search query term (case-insensitive substring match).
    Parameter entity_type (Optional[str]): Optional filter ('campaign', 'sequence', 'tube', 'fplc', 'gel', 'audit').
    Parameter limit (int): Maximum items per category (default: 50).
    Parameter current_user (Optional[UserSession]): Authenticated user.
    Return Type: Dict[str, Any]
    """
    query = (q or "").strip().lower()
    results: Dict[str, List[Dict[str, Any]]] = {
        "campaigns": [],
        "sequences": [],
        "tubes": [],
        "fraction_pools": [],
        "gels": [],
        "audit_events": [],
    }

    if not query:
        return {"status": "success", "query": "", "total_hits": 0, "results": results}

    # 1. Search Campaigns
    if entity_type is None or entity_type in ("campaign", "campaigns"):
        for cmp in campaign_service.list_campaigns():
            if len(results["campaigns"]) >= limit:
                break
            if (
                query in cmp.campaign_id.lower()
                or query in cmp.title.lower()
                or query in cmp.description.lower()
                or query in cmp.construct_id.lower()
            ):
                results["campaigns"].append(cmp.to_dict())

    # 2. Search Sequences (also reused to cross-link tubes to matching sequences/proteins)
    all_sequences = sequence_service.list_sequences()
    seq_by_id = {s.entity_id.lower(): s for s in all_sequences}
    matched_seq_ids = set()
    matched_seqs_with_aa = []
    for seq in all_sequences:
        seq_hay = " ".join(
            str(x) for x in (seq.entity_id, seq.name, seq.description, " ".join(seq.tags), seq.sequence) if x
        )
        seq_hit = text_matches_lab_query(query, seq_hay) or (
            bool(seq.sequence) and sequence_links_match(query, seq.sequence)
        )
        if seq_hit:
            matched_seq_ids.add(seq.entity_id.lower())
            if seq.sequence:
                matched_seqs_with_aa.append(seq.sequence)
            if (entity_type is None or entity_type in ("sequence", "sequences", "construct")) and len(results["sequences"]) < limit:
                results["sequences"].append(seq.to_dict())

    # 3. Search Inventory Tubes (direct metadata/sequence match + linked sequence/protein construct resolution)
    if entity_type is None or entity_type in ("tube", "tubes", "inventory"):
        with inventory_service._lock:
            inventory_service._sync_store()
            for tube in inventory_service._tubes.values():
                if len(results["tubes"]) >= limit:
                    break
                linked_ent = seq_by_id.get((tube.construct_id or "").lower()) or seq_by_id.get((tube.sequence_ref or "").lower())
                linked_hay = ""
                if linked_ent is not None:
                    linked_hay = f"{linked_ent.entity_id} {linked_ent.name} {linked_ent.description} {' '.join(linked_ent.tags)} {linked_ent.sequence}"
                tube_hay = " ".join(
                    str(x)
                    for x in (
                        tube.tube_id,
                        tube.barcode,
                        tube.sample_name,
                        " ".join(tube.alt_names or ()),
                        tube.sample_type,
                        tube.protein_type,
                        tube.construct_id,
                        tube.sequence_ref,
                        tube.sequence,
                        tube.composition_summary,
                        tube.buffer_or_solvent,
                        tube.notes,
                        " ".join(f"{k} {v}" for k, v in (tube.custom_fields or {}).items()),
                        linked_hay,
                    )
                    if x
                )
                linked_by_id = bool(tube.construct_id and tube.construct_id.lower() in matched_seq_ids) or bool(
                    tube.sequence_ref and tube.sequence_ref.lower() in matched_seq_ids
                )
                linked_by_seq = bool(tube.sequence) and any(
                    sequence_links_match(tube.sequence, m_seq) for m_seq in matched_seqs_with_aa
                )
                if linked_by_id or linked_by_seq or text_matches_lab_query(query, tube_hay):
                    results["tubes"].append(tube.to_dict())

    # 4. Search FPLC Fraction Pools
    if entity_type is None or entity_type in ("fplc", "pool", "fraction_pools"):
        with fplc_service._lock:
            fplc_service._sync_store()
            for pool in fplc_service._pools.values():
                if len(results["fraction_pools"]) >= limit:
                    break
                if (
                    query in pool.pool_id.lower()
                    or query in pool.run_id.lower()
                    or query in pool.construct_id.lower()
                ):
                    results["fraction_pools"].append(pool.to_dict())

    # 5. Search Gels
    if entity_type is None or entity_type in ("gel", "gels"):
        with gel_service._lock:
            gel_service._sync_store()
            for gel in gel_service._gels.values():
                if len(results["gels"]) >= limit:
                    break
                if query in gel.gel_id.lower() or query in gel.title.lower():
                    results["gels"].append(gel.to_dict())

    # 6. Search Audit Trail
    if entity_type is None or entity_type in ("audit", "audit_trail"):
        scan_limit = max(limit * 20, 2000) if query else limit
        for evt in audit_service.get_trail(limit=scan_limit):
            if (
                query in evt.entity_type.lower()
                or query in evt.entity_id.lower()
                or query in evt.action.lower()
                or query in evt.performed_by.lower()
            ):
                results["audit_events"].append(evt.to_dict())
                if len(results["audit_events"]) >= limit:
                    break

    total_hits = sum(len(v) for v in results.values())
    return {
        "status": "success",
        "query": query,
        "total_hits": total_hits,
        "results": results,
    }
