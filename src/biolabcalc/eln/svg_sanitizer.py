"""Strict XML allowlist SVG sanitizer, path-traversal guard, and CSV formula escaper."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, FrozenSet, Tuple

SLUG_RE = re.compile(r"^[a-z0-9_-]{1,64}$")

ALLOWED_SVG_TAGS: FrozenSet[str] = frozenset({
    "svg",
    "g",
    "defs",
    "title",
    "desc",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "text",
    "tspan",
    "lineargradient",
    "radialgradient",
    "stop",
    "clippath",
    "mask",
    "pattern",
    "use",
    "symbol",
})

FORBIDDEN_SVG_TAGS: FrozenSet[str] = frozenset({
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "audio",
    "video",
    "meta",
    "link",
    "base",
})

_SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", _SVG_NS)


def validate_custom_slug(slug: str) -> str:
    """Validate custom SVG asset slug strictly against ^[a-z0-9_-]{1,64}$."""
    cleaned = (slug or "").strip()
    if not SLUG_RE.match(cleaned):
        raise ValueError(
            f"Invalid custom asset slug {slug!r}: must match ^[a-z0-9_-]{{1,64}}$"
        )
    return cleaned


def resolve_custom_svg_path(allowed_dir: str, slug: str) -> Path:
    """Resolve a custom SVG file path safely inside allowed_dir (zero traversal)."""
    safe_slug = validate_custom_slug(slug)
    if "\n" in allowed_dir or len(allowed_dir) > 255:
        raise ValueError("Invalid allowed_dir path")
    base = Path(allowed_dir).resolve()
    candidate = (base / f"{safe_slug}.svg").resolve()
    try:
        common = os.path.commonpath([str(base), str(candidate)])
    except ValueError as exc:
        raise ValueError(f"Path traversal blocked for slug {slug!r}") from exc
    if common != str(base) or candidate == base:
        raise ValueError(f"Path traversal blocked for slug {slug!r}")
    return candidate


def _local_name(tag: str) -> str:
    return (tag.split("}", 1)[1] if "}" in tag else tag).lower()


def _is_safe_href(value: str) -> bool:
    v = (value or "").strip()
    if not v:
        return True
    # Allow only internal fragment references (#id)
    return v.startswith("#") and len(v) > 1


def _strip_disallowed_children(parent: ET.Element) -> None:
    for child in list(parent):
        lname = _local_name(child.tag)
        if lname in FORBIDDEN_SVG_TAGS or lname not in ALLOWED_SVG_TAGS:
            parent.remove(child)
            continue

        # Scrub unsafe attributes on surviving nodes
        for attr_key in list(child.attrib.keys()):
            attr_local = _local_name(attr_key)
            attr_val = child.attrib[attr_key]
            if attr_local.startswith("on"):
                del child.attrib[attr_key]
            elif attr_local in ("href",):
                if not _is_safe_href(attr_val):
                    del child.attrib[attr_key]
            elif attr_local == "style" and re.search(r"(?:url\s*\(\s*['\"]?\s*https?:|expression\s*\(|javascript:)", attr_val, re.I):
                del child.attrib[attr_key]

        _strip_disallowed_children(child)


def sanitize_svg(raw_svg: str, max_bytes: int = 512_000) -> str:
    """Strip scripts, foreignObject, event handlers, and external URLs from custom SVGs."""
    if not isinstance(raw_svg, str) or not raw_svg.strip():
        raise ValueError("SVG payload must be a non-empty string")
    if len(raw_svg.encode("utf-8")) > max_bytes:
        raise ValueError(f"SVG payload exceeds maximum size ({max_bytes} bytes)")
    if re.search(r"<!(?:DOCTYPE|ENTITY)", raw_svg, re.IGNORECASE):
        raise ValueError("DOCTYPE and ENTITY declarations are forbidden in SVG uploads")

    try:
        root = ET.fromstring(raw_svg)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed SVG XML: {exc}") from exc

    if _local_name(root.tag) != "svg":
        raise ValueError("Root XML element must be <svg>")

    for attr_key in list(root.attrib.keys()):
        attr_local = _local_name(attr_key)
        if attr_local.startswith("on") or (attr_local == "href" and not _is_safe_href(root.attrib[attr_key])):
            del root.attrib[attr_key]

    _strip_disallowed_children(root)
    return ET.tostring(root, encoding="unicode")


def escape_formula_cell(val: Any) -> str:
    """Neutralize spreadsheet formula-injection prefixes (=, +, -, @, tab, CR) on CSV/XLSX export."""
    if val is None:
        return ""
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s
