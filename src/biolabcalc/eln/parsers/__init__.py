"""
Module: biolabcalc.eln.parsers
Component: Scientific Parsers and Multi-Modal Ingestion Package
Architectural Role: Core package exports for all laboratory instrument parsers
(Axon ABF/ATF, Cytiva ÄKTA UNICORN, Thermo NanoDrop, Bio-Rad Image Lab/TIFF,
Word/PDF document extractors) and Human-in-the-Loop (HITL) Vision-OCR engine.
"""

from __future__ import annotations

import re
import zipfile
from typing import List, Optional, Union

MAX_ZIP_UNCOMPRESSED_BYTES: int = 50 * 1024 * 1024  # 50 MB uncompressed cap


def _validate_zip_member_name(name: str) -> str:
    """
    Normalize a ZIP member name ('\\' -> '/') and reject traversal ('..') or absolute paths.
    """
    if "\x00" in name:
        raise ValueError(f"Unsafe ZIP member path (null byte): {name!r}")
    norm = name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        raise ValueError(f"Unsafe ZIP member path (absolute path): {name!r}")
    for part in norm.split("/"):
        if part == "..":
            raise ValueError(f"Unsafe ZIP member path (path traversal): {name!r}")
    return norm


def _safe_zip_read(
    zf: zipfile.ZipFile,
    member: Union[str, zipfile.ZipInfo],
    max_bytes: int = MAX_ZIP_UNCOMPRESSED_BYTES,
    running_total: Optional[List[int]] = None,
) -> bytes:
    """
    Safely read a ZIP member after normalizing separators, blocking traversal/absolute paths,
    and enforcing an uncompressed byte cap (default: 50 MB).
    """
    info = zf.getinfo(member) if isinstance(member, str) else member
    _validate_zip_member_name(info.filename)
    if info.file_size > max_bytes:
        raise ValueError(
            f"ZIP member '{info.filename}' uncompressed size ({info.file_size} bytes) exceeds cap ({max_bytes} bytes)."
        )
    if running_total is not None and (running_total[0] + info.file_size) > max_bytes:
        raise ValueError(
            f"ZIP archive total uncompressed size exceeds cap ({max_bytes} bytes)."
        )
    with zf.open(info, "r") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(
            f"ZIP member '{info.filename}' decompressed payload exceeds cap ({max_bytes} bytes)."
        )
    if running_total is not None:
        if (running_total[0] + len(data)) > max_bytes:
            raise ValueError(
                f"ZIP archive total uncompressed size exceeds cap ({max_bytes} bytes)."
            )
        running_total[0] += len(data)
    return data


from biolabcalc.eln.parsers.abf_parser import (
    ABFData,
    ABFParser,
    ABFTag,
)
from biolabcalc.eln.parsers.biorad_parser import (
    BioRadImage,
    BioRadParser,
    ExposureMetadata,
)
from biolabcalc.eln.parsers.doc_parser import (
    DocParser,
    DocumentImage,
    DocumentParagraph,
    DocumentResult,
)
from biolabcalc.eln.parsers.fplc_parser import (
    BufferRecipe,
    ColumnMetadata,
    FPLCParser,
    FPLCResult,
    FractionEvent,
)
from biolabcalc.eln.parsers.nanodrop_parser import (
    NanoDropExperiment,
    NanoDropParser,
    NanoDropSample,
)
from biolabcalc.eln.parsers.ocr_engine import (
    OCREngine,
    OCRResult,
    OCRToken,
)

__all__ = [
    "ABFParser",
    "ABFData",
    "ABFTag",
    "FPLCParser",
    "FPLCResult",
    "FractionEvent",
    "ColumnMetadata",
    "BufferRecipe",
    "NanoDropParser",
    "NanoDropSample",
    "NanoDropExperiment",
    "BioRadParser",
    "BioRadImage",
    "ExposureMetadata",
    "DocParser",
    "DocumentResult",
    "DocumentParagraph",
    "DocumentImage",
    "OCREngine",
    "OCRToken",
    "OCRResult",
    "_safe_zip_read",
    "_validate_zip_member_name",
    "MAX_ZIP_UNCOMPRESSED_BYTES",
]
