"""
Module: biolabcalc.eln.services.document_vault_service
Component: Laboratory Document Vault & CAS Knowledge Base Service
Architectural Role: Core service managing storage, cataloging, full-text retrieval,
and lifecycle of lab documentation (SOP PDFs, instrument manuals, chemical safety sheets,
published papers, experimental protocols) backed by Content-Addressable Storage (CAS)
with SHA-256 deduplication and manifest export/import capabilities.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

try:
    from biolabcalc.eln.storage.blob_store import BlobMetadata, BlobStore
    from biolabcalc.eln.storage.sqlite_store import SQLiteStore, get_sqlite_store
    from biolabcalc.eln.services.audit_service import get_audit_service
except ImportError:
    from ..storage.blob_store import BlobMetadata, BlobStore
    from ..storage.sqlite_store import SQLiteStore, get_sqlite_store
    from .audit_service import get_audit_service

# Standard regulatory and laboratory documentation categories
STANDARD_CATEGORIES: Tuple[str, ...] = (
    "SOP",
    "Instrument Manual",
    "Safety Sheet",
    "Paper",
    "Protocol",
)


@dataclass
class DocumentRecord:
    """
    Catalog metadata entity representing a registered lab documentation artifact.

    Architectural Role: Canonical catalog record indexing documentation assets
    stored in the Content-Addressable Storage (CAS) layer.

    Attributes:
        id (str): Unique document identifier (e.g. DOC-SOP-001 or DOC-A1B2C3D4).
        title (str): Human-readable document title or descriptive headline.
        category (str): Document classification (SOP, Instrument Manual, Safety Sheet, Paper, Protocol).
        tags (List[str]): Categorical keywords and metadata tags for faceted searching.
        sha256 (str): Hex-encoded SHA-256 digest referencing the CAS blob storage.
        filename (str): Original or canonical filename (e.g. 'AKTA_Pure_Manual.pdf').
        file_size_bytes (int): Total payload size in bytes.
        uploaded_by (str): Operator or researcher username who ingested the artifact.
        created_at (str): ISO 8601 UTC timestamp recording catalog insertion time.
        description (str): Detailed summary, abstract, or contextual notes.
        mime_type (str): Media MIME type of the document.
        metadata (Dict[str, Any]): Supplementary domain-specific or instrument metadata.
    """

    id: str
    title: str
    category: str
    tags: List[str]
    sha256: str
    filename: str
    file_size_bytes: int
    uploaded_by: str
    created_at: str
    description: str = ""
    mime_type: str = "application/octet-stream"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize document catalog entry to dictionary.

        Returns:
            Dict[str, Any]: Dictionary matching catalog schema.
        """
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "tags": list(self.tags),
            "sha256": self.sha256,
            "filename": self.filename,
            "file_size_bytes": self.file_size_bytes,
            "uploaded_by": self.uploaded_by,
            "created_at": self.created_at,
            "description": self.description,
            "mime_type": self.mime_type,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> DocumentRecord:
        """
        Deserialize dictionary into a typed DocumentRecord.

        Args:
            data (Dict[str, Any]): Dictionary containing document fields.

        Returns:
            DocumentRecord: Reconstituted document entity.
        """
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            category=str(data.get("category", "Protocol")),
            tags=list(data.get("tags", [])),
            sha256=str(data["sha256"]),
            filename=str(data.get("filename", "")),
            file_size_bytes=int(data.get("file_size_bytes", 0)),
            uploaded_by=str(data.get("uploaded_by", "unknown")),
            created_at=str(data.get("created_at", datetime.now(timezone.utc).isoformat())),
            description=str(data.get("description", "")),
            mime_type=str(data.get("mime_type", "application/octet-stream")),
            metadata=dict(data.get("metadata", {})),
        )

    def __getitem__(self, item: str) -> Any:
        """Allow subscript access like a dictionary."""
        return getattr(self, item)

    def __setitem__(self, key: str, value: Any) -> None:
        """Allow subscript mutation like a dictionary."""
        setattr(self, key, value)

    def get(self, key: str, default: Any = None) -> Any:
        """Dictionary-like get method."""
        return getattr(self, key, default)


class DocumentVaultService:
    """
    Laboratory Document Vault & Content-Addressable Knowledge Base Service.

    Features:
        - Cryptographic Content-Addressable Storage (CAS) with SHA-256 deduplication.
        - Structured cataloging for SOPs, Instrument Manuals, Safety Sheets (MSDS),
          Papers, and Experimental Protocols.
        - Multi-field faceted filtering and full-text keyword search across document
          metadata, tags, and decoded textual contents.
        - Manifest export/import for cross-laboratory protocol synchronization
          and disaster-recovery backups.
        - 21 CFR Part 11 compliant audit logging for all document lifecycle actions.
    """

    def __init__(
        self,
        blob_store: Optional[BlobStore] = None,
        base_dir: Optional[Union[str, Path]] = None,
        store: Optional[SQLiteStore] = None,
    ) -> None:
        """
        Initialize the Document Vault Service.

        Args:
            blob_store (Optional[BlobStore]): Custom or injected CAS BlobStore instance.
            base_dir (Optional[Union[str, Path]]): Base filesystem directory for local CAS storage
                when default BlobStore is instantiated.
            store (Optional[SQLiteStore]): SQLite persistence store.
        """
        self._lock = threading.RLock()
        self._catalog: Dict[str, DocumentRecord] = {}

        if blob_store is not None:
            self._blob_store = blob_store
        else:
            if base_dir is not None:
                self._blob_store = BlobStore(base_dir=base_dir)
            else:
                self._blob_store = BlobStore()

        self._audit_service = get_audit_service()
        if store is not None:
            self._explicit_store = True
            self._owns_store = False
            self._store = store
        elif base_dir is not None:
            self._explicit_store = True
            self._owns_store = True
            self._store = SQLiteStore(Path(base_dir) / "eln_lims.db")
        elif blob_store is not None:
            self._explicit_store = True
            self._owns_store = False
            self._store = SQLiteStore(":memory:")
        else:
            self._explicit_store = False
            self._owns_store = False
            self._store = get_sqlite_store()
        self._reload_from_store()

    def close(self) -> None:
        if getattr(self, "_owns_store", False) and self._store is not None:
            self._store.close()

    def _sync_store(self) -> SQLiteStore:
        if self._explicit_store:
            return self._store
        current = get_sqlite_store()
        if current is not self._store:
            self._store = current
            self._reload_from_store()
        return self._store

    def _reload_from_store(self) -> None:
        self._catalog.clear()
        try:
            for item in self._store.list_entities("document_vault_record"):
                rec = DocumentRecord.from_dict(item)
                self._catalog[rec.id] = rec
        except Exception:
            pass
        finally:
            if getattr(self, "_owns_store", False) and self._store is not None:
                self._store.close()

    def export_state_dict(self) -> Dict[str, Any]:
        with self._lock:
            self._sync_store()
            return {"documents": [doc.to_dict() for doc in self._catalog.values()]}

    def import_state_dict(self, state: Dict[str, Any]) -> None:
        with self._lock:
            store = self._sync_store()
            try:
                for item in state.get("documents", []):
                    rec = DocumentRecord.from_dict(item)
                    self._catalog[rec.id] = rec
                    store.put_entity("document_vault_record", rec.id, rec.to_dict())
            finally:
                if getattr(self, "_owns_store", False):
                    store.close()

    @property
    def blob_store(self) -> BlobStore:
        """Access the underlying Content-Addressable Storage engine."""
        return self._blob_store

    def ingest_document(
        self,
        data: Union[bytes, str, Path],
        title: str,
        category: str = "Protocol",
        tags: Optional[Sequence[str]] = None,
        filename: str = "",
        uploaded_by: str = "unknown",
        doc_id: Optional[str] = None,
        description: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> DocumentRecord:
        """
        Ingest a laboratory document into Content-Addressable Storage and index in catalog.

        Deduplication Guarantee:
            If an identical file has previously been ingested, CAS stores only a single
            physical copy on disk. Both catalog entries safely point to the identical
            SHA-256 content address.

        Args:
            data (Union[bytes, str, Path]): Raw bytes, text string, or path to file on disk.
            title (str): Descriptive document title.
            category (str): Document category ('SOP', 'Instrument Manual', 'Safety Sheet', 'Paper', 'Protocol').
            tags (Optional[Sequence[str]]): Tag keywords for search and filtering.
            filename (str): Original or intended filename (e.g. 'SOP_Ni_NTA_Purification.pdf').
            uploaded_by (str): Username or ID of the uploader.
            doc_id (Optional[str]): Explicit document ID. Generated automatically if omitted.
            description (str): Summary or contextual notes.
            metadata (Optional[Dict[str, Any]]): Arbitrary supplementary attributes.

        Returns:
            DocumentRecord: Registered catalog document record.
        """
        with self._lock:
            store = self._sync_store()
            # Resolve binary payload and filename
            data_bytes: bytes
            resolved_filename = filename

            is_file_target = False
            if isinstance(data, Path):
                try:
                    is_file_target = data.is_file()
                except OSError:
                    is_file_target = False
            elif isinstance(data, str) and "\n" not in data and "\r" not in data and len(data) < 260:
                try:
                    is_file_target = os.path.isfile(data)
                except OSError:
                    is_file_target = False

            if is_file_target:
                p = Path(data)
                if not resolved_filename:
                    resolved_filename = p.name
                with open(p, "rb") as f:
                    data_bytes = f.read()
            elif isinstance(data, str):
                data_bytes = data.encode("utf-8")
                if not resolved_filename:
                    resolved_filename = f"{title.lower().replace(' ', '_')[:32]}.txt"
            elif isinstance(data, bytes):
                data_bytes = data
                if not resolved_filename:
                    resolved_filename = f"doc_{uuid.uuid4().hex[:8]}.bin"
            elif hasattr(data, "read"):
                raw = data.read()
                data_bytes = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
                if not resolved_filename:
                    resolved_filename = f"doc_{uuid.uuid4().hex[:8]}.bin"
            else:
                raise TypeError(f"Unsupported document data type: {type(data).__name__}")

            # Store into CAS blob store (computes SHA-256 and deduplicates)
            blob_meta: BlobMetadata = self._blob_store.store_bytes(
                data=data_bytes,
                filename=resolved_filename,
                custom_attributes=metadata or {},
            )

            # Generate canonical Document ID if not specified
            if not doc_id:
                clean_cat = "".join(c for c in category.upper() if c.isalnum())[:6] or "DOC"
                doc_id = f"DOC-{clean_cat}-{uuid.uuid4().hex[:8].upper()}"

            now_iso = datetime.now(timezone.utc).isoformat()
            tags_list = list(tags) if tags else []

            record = DocumentRecord(
                id=doc_id,
                title=title,
                category=category,
                tags=tags_list,
                sha256=blob_meta.sha256,
                filename=resolved_filename,
                file_size_bytes=blob_meta.size_bytes,
                uploaded_by=uploaded_by,
                created_at=now_iso,
                description=description,
                mime_type=blob_meta.mime_type,
                metadata=metadata or {},
            )

            self._catalog[doc_id] = record
            try:
                store.put_entity("document_vault_record", doc_id, record.to_dict())
            finally:
                if getattr(self, "_owns_store", False):
                    store.close()

            # Record tamper-evident audit event
            self._audit_service.record_event(
                entity_type="document",
                entity_id=doc_id,
                action="INGEST",
                performed_by=uploaded_by,
                previous_state=None,
                new_state=record.to_dict(),
                metadata={
                    "sha256": blob_meta.sha256,
                    "category": category,
                    "file_size_bytes": blob_meta.size_bytes,
                },
            )

            return record

    # Ergonomic aliases
    add_document = ingest_document
    store_document = ingest_document
    upload_document = ingest_document
    register_document = ingest_document

    def get_document(self, doc_id: str) -> Optional[DocumentRecord]:
        """
        Retrieve document catalog record by ID.

        Args:
            doc_id (str): Document ID.

        Returns:
            Optional[DocumentRecord]: Document record or None if absent.
        """
        with self._lock:
            self._sync_store()
            return self._catalog.get(doc_id)

    def get_document_bytes(self, doc_id: str) -> bytes:
        """
        Retrieve raw binary payload of document from CAS blob storage.

        Args:
            doc_id (str): Document ID.

        Returns:
            bytes: Binary content.

        Raises:
            KeyError: If document ID is not in catalog.
            FileNotFoundError: If underlying blob is missing.
        """
        with self._lock:
            self._sync_store()
            doc = self._catalog.get(doc_id)
            if not doc:
                raise KeyError(f"Document with ID '{doc_id}' not found in vault catalog.")
            return self._blob_store.get_bytes(doc.sha256)

    get_document_payload = get_document_bytes

    def get_document_path(self, doc_id: str) -> str:
        """
        Resolve filesystem path or URI for a stored document's CAS blob.

        Args:
            doc_id (str): Document ID.

        Returns:
            str: Path or URI of the blob.
        """
        with self._lock:
            self._sync_store()
            doc = self._catalog.get(doc_id)
            if not doc:
                raise KeyError(f"Document with ID '{doc_id}' not found in vault catalog.")
            return self._blob_store.get_file_path(doc.sha256)

    def delete_document(self, doc_id: str, delete_blob_if_orphan: bool = False) -> bool:
        """
        Remove document from catalog, with optional orphan CAS blob deletion.

        Args:
            doc_id (str): Document ID.
            delete_blob_if_orphan (bool): When True, deletes physical CAS blob if no other
                catalog entry references its SHA-256 hash.

        Returns:
            bool: True if document existed and was deleted; False otherwise.
        """
        with self._lock:
            store = self._sync_store()
            doc = self._catalog.pop(doc_id, None)
            if not doc:
                return False
            try:
                store.delete_entity("document_vault_record", doc_id)
            finally:
                if getattr(self, "_owns_store", False):
                    store.close()

            prev_state = doc.to_dict()

            if delete_blob_if_orphan:
                other_refs = any(d.sha256 == doc.sha256 for d in self._catalog.values())
                if not other_refs:
                    self._blob_store.delete(doc.sha256)

            self._audit_service.record_event(
                entity_type="document",
                entity_id=doc_id,
                action="DELETE",
                performed_by="vault_admin",
                previous_state=prev_state,
                new_state=None,
                metadata={"sha256": doc.sha256, "orphan_deleted": delete_blob_if_orphan},
            )
            return True

    def list_documents(
        self,
        category: Optional[str] = None,
        tags: Optional[Union[Sequence[str], str]] = None,
    ) -> List[DocumentRecord]:
        """
        List cataloged documents, optionally filtered by category and tags.

        Args:
            category (Optional[str]): Category filter.
            tags (Optional[Union[Sequence[str], str]]): Required tags.

        Returns:
            List[DocumentRecord]: Matching document records.
        """
        with self._lock:
            self._sync_store()
            docs = list(self._catalog.values())

            if category:
                cat_clean = category.strip().lower()
                docs = [d for d in docs if d.category.strip().lower() == cat_clean]

            if tags:
                tag_list = [tags] if isinstance(tags, str) else list(tags)
                req_tags = {t.strip().lower() for t in tag_list if t.strip()}
                docs = [
                    d for d in docs
                    if req_tags.issubset({t.strip().lower() for t in d.tags})
                ]

            return sorted(docs, key=lambda d: d.created_at, reverse=True)

    def search_documents(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        tags: Optional[Union[Sequence[str], str]] = None,
    ) -> List[DocumentRecord]:
        """
        Full-text search and keyword tagging filter across document catalog and contents.

        Search Evaluation:
            1. Category filter: exact case-insensitive match on `category`.
            2. Tag filter: document must possess all specified `tags` (case-insensitive subset).
            3. Query string filter: matches against title, filename, description, tags,
               and full-text content of the stored CAS blob (decoded UTF-8 text).

        Args:
            query (Optional[str]): Text search term or phrase.
            category (Optional[str]): Filter by document category (e.g. 'SOP', 'Safety Sheet').
            tags (Optional[Union[Sequence[str], str]]): Filter by keyword tags.

        Returns:
            List[DocumentRecord]: Matching document records sorted by creation timestamp descending.
        """
        with self._lock:
            self._sync_store()
            candidates = list(self._catalog.values())

            # 1. Filter by category
            if category:
                cat_lower = category.strip().lower()
                candidates = [c for c in candidates if c.category.strip().lower() == cat_lower]

            # 2. Filter by keyword tags
            if tags:
                tag_list = [tags] if isinstance(tags, str) else list(tags)
                required_tags = {t.strip().lower() for t in tag_list if t.strip()}
                candidates = [
                    c for c in candidates
                    if required_tags.issubset({t.strip().lower() for t in c.tags})
                ]

            # 3. Filter by text query across metadata and blob contents
            if query and query.strip():
                q = query.strip().lower()
                matched: List[DocumentRecord] = []

                for doc in candidates:
                    # Check metadata fields
                    if (
                        q in doc.title.lower()
                        or q in doc.filename.lower()
                        or q in doc.description.lower()
                        or any(q in t.lower() for t in doc.tags)
                    ):
                        matched.append(doc)
                        continue

                    # Check full-text content inside the CAS blob
                    try:
                        content_bytes = self._blob_store.get_bytes(doc.sha256)
                        # Decode up to first 2 MB of textual content
                        sample_bytes = content_bytes[:2 * 1024 * 1024]
                        text_content = sample_bytes.decode("utf-8", errors="ignore").lower()
                        if q in text_content:
                            matched.append(doc)
                    except Exception:
                        pass

                candidates = matched

            return sorted(candidates, key=lambda d: d.created_at, reverse=True)

    def export_manifest(self, filepath: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
        """
        Export all document catalog metadata as a standardized JSON manifest.

        Args:
            filepath (Optional[Union[str, Path]]): Destination file path. If provided, writes
                manifest to disk.

        Returns:
            Dict[str, Any]: Manifest dictionary containing metadata list.
        """
        with self._lock:
            now_iso = datetime.now(timezone.utc).isoformat()
            manifest = {
                "manifest_version": "1.0",
                "exported_at": now_iso,
                "total_documents": len(self._catalog),
                "documents": [doc.to_dict() for doc in self._catalog.values()],
            }

            if filepath:
                p = Path(filepath)
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(manifest, f, indent=2)

            return manifest

    def export_manifest_json(self) -> str:
        """
        Export manifest serialized as formatted JSON string.

        Returns:
            str: JSON representation of vault manifest.
        """
        return json.dumps(self.export_manifest(), indent=2)

    def import_manifest(
        self,
        manifest_data: Union[Dict[str, Any], List[Dict[str, Any]], str, Path],
        merge: bool = True,
    ) -> int:
        """
        Import catalog metadata from an exported manifest.

        Args:
            manifest_data: Manifest dictionary, document list, JSON string, or path to JSON file.
            merge (bool): If True (default), updates existing records and inserts new ones.
                If False, wipes current catalog before importing.

        Returns:
            int: Total number of documents successfully imported.
        """
        with self._lock:
            # Normalize manifest input
            parsed_data: Any = manifest_data
            if isinstance(manifest_data, str) and manifest_data.strip().startswith(("{", "[")):
                try:
                    parsed_data = json.loads(manifest_data)
                except Exception:
                    parsed_data = {}
            elif isinstance(manifest_data, Path):
                try:
                    if manifest_data.is_file():
                        with open(manifest_data, "r", encoding="utf-8") as f:
                            parsed_data = json.load(f)
                except OSError:
                    pass
            elif isinstance(manifest_data, str) and "\n" not in manifest_data and "\r" not in manifest_data and len(manifest_data) < 260:
                try:
                    if os.path.isfile(manifest_data):
                        with open(manifest_data, "r", encoding="utf-8") as f:
                            parsed_data = json.load(f)
                except OSError:
                    pass

            doc_items: List[Dict[str, Any]] = []
            if isinstance(parsed_data, dict):
                doc_items = parsed_data.get("documents", [])
            elif isinstance(parsed_data, list):
                doc_items = parsed_data

            store = self._sync_store()
            try:
                if not merge:
                    for did in list(self._catalog.keys()):
                        store.delete_entity("document_vault_record", did)
                    self._catalog.clear()

                imported_count = 0
                for item in doc_items:
                    try:
                        record = DocumentRecord.from_dict(item)
                        self._catalog[record.id] = record
                        store.put_entity("document_vault_record", record.id, record.to_dict())
                        imported_count += 1
                    except Exception:
                        continue
            finally:
                if getattr(self, "_owns_store", False):
                    store.close()

            self._audit_service.record_event(
                entity_type="document_manifest",
                entity_id=f"MANIFEST-IMPORT-{uuid.uuid4().hex[:6].upper()}",
                action="IMPORT_MANIFEST",
                performed_by="vault_admin",
                previous_state=None,
                new_state={"imported_count": imported_count, "merge": merge},
                metadata={"imported_documents": imported_count},
            )

            return imported_count

    def get_storage_stats(self) -> Dict[str, Any]:
        """
        Compute CAS storage efficiency and deduplication metrics.

        Returns:
            Dict[str, Any]: Metrics on total documents, unique blobs, logical vs. disk bytes,
                and storage deduplication savings.
        """
        with self._lock:
            total_docs = len(self._catalog)
            unique_shas: Set[str] = {doc.sha256 for doc in self._catalog.values()}
            total_logical_bytes = sum(doc.file_size_bytes for doc in self._catalog.values())

            # Disk bytes for unique blobs
            disk_bytes = 0
            for sha in unique_shas:
                meta = self._blob_store.get_metadata(sha)
                if meta:
                    disk_bytes += meta.size_bytes

            savings = total_logical_bytes - disk_bytes
            ratio = (total_logical_bytes / disk_bytes) if disk_bytes > 0 else 1.0

            return {
                "total_documents": total_docs,
                "unique_blobs": len(unique_shas),
                "total_logical_bytes": total_logical_bytes,
                "deduplicated_disk_bytes": disk_bytes,
                "space_saved_bytes": max(0, savings),
                "deduplication_ratio": round(ratio, 2),
            }

    def clear_for_testing(self) -> None:
        """
        Reset internal catalog state. For unit testing harness use only.
        """
        with self._lock:
            store = self._sync_store()
            try:
                for did in list(self._catalog.keys()):
                    try:
                        store.delete_entity("document_vault_record", did)
                    except Exception:
                        pass
                self._catalog.clear()
            finally:
                if getattr(self, "_owns_store", False):
                    store.close()


_global_document_vault_service = DocumentVaultService()


def get_document_vault_service() -> DocumentVaultService:
    """
    Get the process-level singleton instance of DocumentVaultService.

    Returns:
        DocumentVaultService: Global singleton instance.
    """
    return _global_document_vault_service


# ============================================================================
# ELN Consortium RO-Crate Archive Export & Import
# ============================================================================

def export_eln_rocrate(campaign_id: str, output_zip_path: str) -> str:
    """
    Export an ELN campaign and associated vault files as a standards-compliant
    RO-Crate 1.1 ZIP archive compatible with eLabFTW and The ELN Consortium.
    
    Generates 'ro-crate-metadata.json' conforming to:
    @context: "https://w3id.org/ro/crate/1.1/context"
    """
    import zipfile

    vault = get_document_vault_service()
    docs = vault.list_documents()

    now_iso = datetime.now(timezone.utc).isoformat()
    out_p = Path(output_zip_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    zip_entries: List[Tuple[str, bytes]] = []

    # Manifest metadata graph
    graph: List[Dict[str, Any]] = [
        {
            "@type": "CreativeWork",
            "@id": "ro-crate-metadata.json",
            "conformsTo": {
                "@id": "https://w3id.org/ro/crate/1.1"
            },
            "about": {
                "@id": "./"
            }
        },
        {
            "@id": "./",
            "@type": "Dataset",
            "name": f"BioLabCalc Campaign Archive: {campaign_id}",
            "description": "Standards-compliant RO-Crate export conforming to The ELN Consortium specification",
            "datePublished": now_iso,
            "hasPart": []
        }
    ]

    # Add campaign.json metadata
    campaign_info = {
        "campaign_id": campaign_id,
        "exported_at": now_iso,
        "generator": "BioLabCalc v0.6.0",
        "conformance": "The ELN Consortium / eLabFTW RO-Crate Interoperability Specification",
    }
    camp_bytes = json.dumps(campaign_info, indent=2).encode("utf-8")
    zip_entries.append(("campaign.json", camp_bytes))
    graph[1]["hasPart"].append({"@id": "campaign.json"})
    graph.append({
        "@id": "campaign.json",
        "@type": "File",
        "name": "Campaign Metadata Record",
        "encodingFormat": "application/json"
    })

    # Include registered document vault records
    for doc in docs:
        file_entry_name = f"files/{doc.filename}"
        payload = vault.get_document_payload(doc.id) or b""
        zip_entries.append((file_entry_name, payload))
        graph[1]["hasPart"].append({"@id": file_entry_name})
        graph.append({
            "@id": file_entry_name,
            "@type": "File",
            "name": doc.title,
            "contentSize": doc.file_size_bytes,
            "sha256": doc.sha256,
            "encodingFormat": doc.mime_type,
            "dateCreated": doc.created_at,
        })

    ro_crate_metadata = {
        "@context": "https://w3id.org/ro/crate/1.1/context",
        "@graph": graph
    }
    zip_entries.append(("ro-crate-metadata.json", json.dumps(ro_crate_metadata, indent=2).encode("utf-8")))

    with zipfile.ZipFile(str(out_p), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, b_data in zip_entries:
            zf.writestr(fname, b_data)

    return str(out_p)


def import_eln_rocrate(zip_path: str) -> Dict[str, Any]:
    """
    Import and validate an RO-Crate (.eln or .zip) archive conforming to
    The ELN Consortium / eLabFTW specification.
    
    Validates 'ro-crate-metadata.json', ingests contained files into the
    document vault CAS, and returns campaign and extraction metrics.
    """
    import zipfile

    p = Path(zip_path)
    if not p.is_file():
        raise FileNotFoundError(f"RO-Crate archive not found: {zip_path}")

    vault = get_document_vault_service()
    imported_files: List[str] = []
    campaign_id = "UNKNOWN"

    with zipfile.ZipFile(str(p), "r") as zf:
        # Validate against Zip Slip path traversal
        for zinfo in zf.infolist():
            member = zinfo.filename
            if ".." in Path(member).parts or os.path.isabs(member):
                raise ValueError(f"Malicious path traversal detected in RO-Crate member: {member}")

        names = zf.namelist()
        if "ro-crate-metadata.json" not in names:
            raise ValueError("Invalid RO-Crate archive: 'ro-crate-metadata.json' is missing from root.")

        meta_bytes = zf.read("ro-crate-metadata.json")
        meta_json = json.loads(meta_bytes.decode("utf-8"))

        if "@context" not in meta_json or "ro/crate" not in meta_json["@context"]:
            raise ValueError("Invalid RO-Crate metadata: missing valid ro/crate @context.")

        # Ingest files into vault
        for name in names:
            if name in ("ro-crate-metadata.json", "campaign.json") or name.endswith("/"):
                continue
            f_bytes = zf.read(name)
            doc_name = Path(name).name
            doc_rec = vault.ingest_document(
                data=f_bytes,
                title=doc_name,
                category="Protocol",
                filename=doc_name,
                tags=["ro-crate", "import"],
                uploaded_by="rocrate_importer",
            )
            imported_files.append(doc_rec.id)

        if "campaign.json" in names:
            camp_data = json.loads(zf.read("campaign.json").decode("utf-8"))
            campaign_id = camp_data.get("campaign_id", campaign_id)

    return {
        "status": "imported",
        "campaign_id": campaign_id,
        "files_imported_count": len(imported_files),
        "imported_document_ids": imported_files,
        "archive_path": str(p),
    }
