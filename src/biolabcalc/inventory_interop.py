"""Zero-dependency interoperability adapters: FASTA, GenBank, Benchling/Quartzy CSV/TSV, and Bench Cards."""

from __future__ import annotations

import csv
import io
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .lab_users import get_user
from .resource_registry import SequenceEntry, clean_sequence, parse_aliases
from .tube_inventory import TubeRecord, _atomic_write_text, _csv_safe_cell

VALID_PROFILES = ("benchling", "quartzy", "generic_tsv")


def _load_text_or_path(path_or_text: str) -> str:
    """Safely read file content if `path_or_text` points to an existing file, else return raw text."""
    if (
        path_or_text
        and "\n" not in path_or_text
        and "\r" not in path_or_text
        and len(path_or_text) < 255
    ):
        try:
            p = Path(path_or_text)
            if p.is_file():
                return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    return path_or_text


def _wrap_fasta_sequence(seq: str, width: int = 80) -> List[str]:
    clean = clean_sequence(seq)
    return [clean[i : i + width] for i in range(0, len(clean), width)]


def export_to_fasta(
    tubes_or_sequences: Sequence[Union[TubeRecord, SequenceEntry, Dict[str, Any]]],
    output_path: Optional[str] = None,
) -> str:
    """Export sequenced tubes/entries to 80-char wrapped multi-FASTA format."""
    blocks: List[str] = []
    for item in tubes_or_sequences:
        if isinstance(item, TubeRecord):
            name = item.sample_name
            seq = item.sequence
            alts = item.alt_names
            stype = item.sample_type
            owner = item.owner_id or item.maker_id
            comm = item.is_communal
            box_loc = (
                f"{item.box_label}:{item.slot}"
                if (item.box_label and item.slot)
                else (item.box_label or item.slot)
            )
            conc_str = (
                f"{item.concentration_value:g}{item.concentration_unit or ''}"
                if item.concentration_value is not None
                else None
            )
            cyc = item.cycle_number
        elif isinstance(item, SequenceEntry):
            name = item.name
            seq = item.sequence
            alts = item.alt_names
            stype = item.biomolecule_type
            owner = item.author_name
            comm = None
            box_loc = None
            conc_str = None
            cyc = item.cycle_number
        elif isinstance(item, dict):
            name = str(item.get("sample_name") or item.get("name") or "Sequence")
            seq = item.get("sequence")
            alts = parse_aliases(item.get("alt_names") or ())
            stype = item.get("sample_type") or item.get("biomolecule_type") or item.get("category")
            owner = item.get("owner_id") or item.get("maker_id") or item.get("author_name")
            comm = item.get("is_communal")
            bl = item.get("box_label")
            sl = item.get("slot")
            box_loc = f"{bl}:{sl}" if (bl and sl) else (bl or sl)
            cv = item.get("concentration_value")
            cu = item.get("concentration_unit") or ""
            conc_str = f"{cv}{cu}" if cv is not None else None
            cyc = item.get("cycle_number")
        else:
            continue

        if not seq or not str(seq).strip():
            continue

        meta_parts: List[str] = [str(name)]
        if alts:
            meta_parts.append(f"alt={','.join(alts)}")
        if stype:
            meta_parts.append(f"type={stype}")
        if owner:
            meta_parts.append(f"owner={owner}")
        if comm is not None:
            meta_parts.append(f"communal={'true' if comm else 'false'}")
        if box_loc:
            meta_parts.append(f"box={box_loc}")
        if conc_str:
            meta_parts.append(f"conc={conc_str}")
        if cyc:
            meta_parts.append(f"cycle={cyc}")

        blocks.append(">" + " | ".join(meta_parts))
        blocks.extend(_wrap_fasta_sequence(str(seq)))

    fasta_text = "\n".join(blocks) + ("\n" if blocks else "")
    if output_path:
        _atomic_write_text(output_path, fasta_text)
    return fasta_text


def _parse_fasta_header(header_line: str) -> Tuple[str, Dict[str, str]]:
    """Parse FASTA header line (`>name | alt=a,b | cycle=R5 | type=RNA`) into name + tags."""
    raw = header_line.lstrip(">").strip()
    parts = [p.strip() for p in raw.split("|")]
    name = parts[0] or "Unnamed_Sequence"
    tags: Dict[str, str] = {}
    for seg in parts[1:]:
        if "=" in seg:
            k, v = seg.split("=", 1)
            tags[k.strip().lower()] = v.strip()
    return name, tags


def import_from_fasta(
    fasta_path_or_text: str,
    default_biomolecule_type: str = "DNA",
) -> List[SequenceEntry]:
    """Parse single or multi-FASTA file/string into immutable SequenceEntry records."""
    text = _load_text_or_path(fasta_path_or_text)
    entries: List[SequenceEntry] = []
    cur_header: Optional[str] = None
    seq_lines: List[str] = []

    def _flush() -> None:
        if cur_header is None:
            return
        joined = clean_sequence("".join(seq_lines))
        if not joined:
            return
        name, tags = _parse_fasta_header(cur_header)
        alts = parse_aliases(tags.get("alt") or tags.get("aliases") or ())
        btype = tags.get("type") or default_biomolecule_type
        cyc = tags.get("cycle")
        owner = tags.get("owner") or tags.get("author")
        entries.append(
            SequenceEntry(
                name=name,
                alt_names=alts,
                biomolecule_type=btype,
                cycle_number=cyc,
                sequence=joined,
                author_name=owner,
            )
        )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">"):
            _flush()
            cur_header = line
            seq_lines = []
        elif line.startswith(";"):
            continue
        else:
            seq_lines.append(line)
    _flush()
    return entries


def import_from_genbank(
    gb_path_or_text: str,
    default_biomolecule_type: str = "Plasmid",
) -> List[SequenceEntry]:
    """Zero-dependency GenBank (.gb/.gbk) parser supporting single and multi-locus files."""
    text = _load_text_or_path(gb_path_or_text)
    raw_records = [blk.strip() for blk in re.split(r"(?m)^//\s*$", text) if blk.strip()]
    entries: List[SequenceEntry] = []

    for rec_txt in raw_records:
        locus_name = ""
        topology = ""
        mol_type = ""
        definition = ""
        accession = ""
        organism = ""
        in_origin = False
        seq_chunks: List[str] = []

        lines = rec_txt.splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            if in_origin:
                letters = re.sub(r"[^A-Za-z]", "", line)
                if letters:
                    seq_chunks.append(letters.upper())
                i += 1
                continue

            if line.startswith("LOCUS"):
                tokens = line.split()
                if len(tokens) >= 2:
                    locus_name = tokens[1]
                for tok in tokens[2:]:
                    low = tok.lower()
                    if low in ("circular", "linear"):
                        topology = low
                    elif low in ("dna", "rna", "ss-rna", "ds-dna", "ss-dna", "mrna"):
                        mol_type = tok
            elif line.startswith("DEFINITION"):
                buf = [line[10:].strip()]
                while i + 1 < len(lines) and lines[i + 1].startswith("            "):
                    i += 1
                    buf.append(lines[i].strip())
                definition = " ".join(buf).rstrip(".")
            elif line.startswith("ACCESSION"):
                acc_tokens = line[9:].strip().split()
                if acc_tokens:
                    accession = acc_tokens[0]
            elif line.strip().startswith("ORGANISM"):
                organism = line.strip()[8:].strip()
            elif line.startswith("ORIGIN"):
                in_origin = True
            i += 1

        seq = clean_sequence("".join(seq_chunks))
        if not seq:
            continue

        entry_name = locus_name or accession or "GenBank_Construct"
        alts: Tuple[str, ...] = ()
        if accession and accession != entry_name:
            alts = (accession,)
        btype = default_biomolecule_type
        if mol_type and "rna" in mol_type.lower():
            btype = "RNA"
        custom_kv: List[Tuple[str, Any]] = []
        if accession:
            custom_kv.append(("accession", accession))
        if locus_name:
            custom_kv.append(("locus", locus_name))
        if topology:
            custom_kv.append(("topology", topology))
        if organism:
            custom_kv.append(("organism", organism))

        entries.append(
            SequenceEntry(
                name=entry_name,
                alt_names=alts,
                biomolecule_type=btype,
                sequence=seq,
                reference_number=accession or None,
                notes=definition or None,
                custom_fields=tuple(custom_kv),
            )
        )
    return entries


def export_inventory_profile(
    tubes: Sequence[TubeRecord],
    profile: str = "benchling",
    output_path: Optional[str] = None,
) -> str:
    """Export tubes in external CSV/TSV profile ('benchling', 'quartzy', or 'generic_tsv')."""
    prof = (profile or "benchling").strip().lower()
    if prof not in VALID_PROFILES:
        raise ValueError(f"Unsupported profile {profile!r}; expected {VALID_PROFILES}")

    custom_keys: List[str] = []
    for t in tubes:
        for k, _ in t.custom_fields:
            if k not in custom_keys:
                custom_keys.append(k)

    delimiter = "\t" if prof == "generic_tsv" else ","
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")

    if prof == "benchling":
        base_hdr = [
            "Name",
            "Aliases",
            "Entity Type",
            "Owner",
            "Maker",
            "Communal",
            "Concentration",
            "Concentration Units",
            "Volume (uL)",
            "Box",
            "Position",
            "Sequence",
            "Cycle #",
            "Notes",
        ]
        writer.writerow(base_hdr + custom_keys)
        for t in tubes:
            cf = t.custom_fields_dict()
            row = [
                _csv_safe_cell(t.sample_name),
                _csv_safe_cell(", ".join(t.alt_names)),
                _csv_safe_cell(t.sample_type or "General"),
                _csv_safe_cell(t.owner_id or ""),
                _csv_safe_cell(t.maker_id or ""),
                "Yes" if t.is_communal else "No",
                t.concentration_value if t.concentration_value is not None else "",
                _csv_safe_cell(t.concentration_unit or ""),
                t.volume_ul if t.volume_ul is not None else "",
                _csv_safe_cell(t.box_label or ""),
                _csv_safe_cell(t.slot or ""),
                _csv_safe_cell(t.sequence or ""),
                _csv_safe_cell(t.cycle_number or ""),
                _csv_safe_cell(t.notes or ""),
            ] + [_csv_safe_cell(cf.get(ck, "")) for ck in custom_keys]
            writer.writerow(row)

    elif prof == "quartzy":
        hdr = [
            "Item Name",
            "Owner",
            "Communal",
            "Vendor",
            "Catalog #",
            "Lot #",
            "Location",
            "Sub-Location",
            "Unit Size",
            "Amount in Stock",
            "Expiration Date",
            "Technical Details",
        ]
        writer.writerow(hdr)
        for t in tubes:
            vol_s = f"{t.volume_in_unit:g} {t.volume_unit}" if t.volume_in_unit is not None else ""
            sub_loc = " / ".join(p for p in (t.box_label, t.slot) if p)
            details_parts = []
            if t.concentration_value is not None:
                details_parts.append(f"{t.concentration_value:g} {t.concentration_unit or ''}".strip())
            if t.composition_summary:
                details_parts.append(t.composition_summary)
            if t.cycle_number:
                details_parts.append(f"Cycle={t.cycle_number}")
            writer.writerow(
                [
                    _csv_safe_cell(t.sample_name),
                    _csv_safe_cell(t.owner_id or t.maker_id or ""),
                    "Yes" if t.is_communal else "No",
                    _csv_safe_cell(t.vendor or ""),
                    _csv_safe_cell(t.reference_number or ""),
                    _csv_safe_cell(t.lot_number or ""),
                    _csv_safe_cell(t.freezer_location or ""),
                    _csv_safe_cell(sub_loc),
                    _csv_safe_cell(t.tube_type or t.prep_scale or ""),
                    _csv_safe_cell(vol_s),
                    _csv_safe_cell(t.expiration_date or ""),
                    _csv_safe_cell(" | ".join(details_parts)),
                ]
            )

    else:  # generic_tsv
        base_hdr = [
            "tube_id",
            "sample_name",
            "alt_names",
            "sample_type",
            "cycle_number",
            "owner_id",
            "maker_id",
            "is_communal",
            "freezer_location",
            "box_label",
            "slot",
            "volume_ul",
            "concentration_value",
            "concentration_unit",
            "composition_summary",
            "sequence",
            "notes",
        ]
        writer.writerow(base_hdr + custom_keys)
        for t in tubes:
            cf = t.custom_fields_dict()
            writer.writerow(
                [
                    _csv_safe_cell(t.tube_id),
                    _csv_safe_cell(t.sample_name),
                    _csv_safe_cell(" | ".join(t.alt_names)),
                    _csv_safe_cell(t.sample_type or ""),
                    _csv_safe_cell(t.cycle_number or ""),
                    _csv_safe_cell(t.owner_id or ""),
                    _csv_safe_cell(t.maker_id or ""),
                    "Yes" if t.is_communal else "No",
                    _csv_safe_cell(t.freezer_location or ""),
                    _csv_safe_cell(t.box_label or ""),
                    _csv_safe_cell(t.slot or ""),
                    t.volume_ul if t.volume_ul is not None else "",
                    t.concentration_value if t.concentration_value is not None else "",
                    _csv_safe_cell(t.concentration_unit or ""),
                    _csv_safe_cell(t.composition_summary or ""),
                    _csv_safe_cell(t.sequence or ""),
                    _csv_safe_cell(t.notes or ""),
                ]
                + [_csv_safe_cell(cf.get(ck, "")) for ck in custom_keys]
            )

    serialized = buf.getvalue()
    if output_path:
        _atomic_write_text(output_path, serialized)
    return serialized


def _parse_amount_stock_text(raw: str) -> Tuple[Optional[float], str]:
    """Parse e.g. '500 uL' or '10 mL' into numeric (volume, unit)."""
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(uL|µL|mL|ml|L|l)?", raw or "", re.IGNORECASE)
    if not m:
        return None, "uL"
    val = float(m.group(1))
    u = (m.group(2) or "uL").strip()
    if u.lower() in ("ul", "µl"):
        return val, "uL"
    if u.lower() == "ml":
        return val, "mL"
    if u.lower() == "l":
        return val, "L"
    return val, "uL"


def import_inventory_profile(
    csv_or_tsv_path_or_text: str,
    profile: str = "benchling",
) -> List[TubeRecord]:
    """Import tubes from Benchling CSV, Quartzy CSV, or generic_tsv file/string."""
    prof = (profile or "benchling").strip().lower()
    if prof not in VALID_PROFILES:
        raise ValueError(f"Unsupported profile {profile!r}; expected {VALID_PROFILES}")

    raw_text = _load_text_or_path(csv_or_tsv_path_or_text)
    delimiter = "\t" if prof == "generic_tsv" else ","
    reader = csv.DictReader(io.StringIO(raw_text), delimiter=delimiter)

    known_benchling = {
        "name",
        "aliases",
        "entity type",
        "owner",
        "maker",
        "communal",
        "concentration",
        "concentration units",
        "volume (ul)",
        "box",
        "position",
        "sequence",
        "cycle #",
        "notes",
    }
    known_generic = {
        "tube_id",
        "sample_name",
        "alt_names",
        "sample_type",
        "cycle_number",
        "owner_id",
        "maker_id",
        "is_communal",
        "freezer_location",
        "box_label",
        "slot",
        "volume_ul",
        "concentration_value",
        "concentration_unit",
        "buffer_or_solvent",
        "composition_summary",
        "sequence",
        "notes",
    }

    imported: List[TubeRecord] = []
    for row in reader:
        lower_row = {str(k or "").strip().lower(): v for k, v in row.items() if k}
        if prof == "benchling":
            name = (lower_row.get("name") or "").strip()
            if not name:
                continue
            cf = {
                str(k).strip(): v
                for k, v in row.items()
                if k and k.strip().lower() not in known_benchling and str(v or "").strip() != ""
            }
            payload = {
                "sample_name": name,
                "alt_names": lower_row.get("aliases"),
                "sample_type": lower_row.get("entity type"),
                "owner_id": lower_row.get("owner") or None,
                "maker_id": lower_row.get("maker") or lower_row.get("owner") or None,
                "is_communal": lower_row.get("communal"),
                "concentration_value": lower_row.get("concentration"),
                "concentration_unit": lower_row.get("concentration units"),
                "volume_ul": lower_row.get("volume (ul)"),
                "box_label": lower_row.get("box"),
                "slot": lower_row.get("position"),
                "sequence": lower_row.get("sequence"),
                "cycle_number": lower_row.get("cycle #"),
                "notes": lower_row.get("notes"),
                "custom_fields": cf,
            }
        elif prof == "quartzy":
            name = (lower_row.get("item name") or "").strip()
            if not name:
                continue
            sub_loc = (lower_row.get("sub-location") or "").strip()
            box_lbl, slot_val = None, None
            if "/" in sub_loc:
                parts = [p.strip() for p in sub_loc.split("/", 1)]
                box_lbl, slot_val = parts[0] or None, parts[1] or None
            elif sub_loc:
                box_lbl = sub_loc
            amt_val, amt_unit = _parse_amount_stock_text(lower_row.get("amount in stock") or "")
            payload = {
                "sample_name": name,
                "owner_id": lower_row.get("owner") or None,
                "maker_id": lower_row.get("owner") or None,
                "is_communal": lower_row.get("communal"),
                "vendor": lower_row.get("vendor"),
                "reference_number": lower_row.get("catalog #"),
                "lot_number": lower_row.get("lot #"),
                "freezer_location": lower_row.get("location"),
                "box_label": box_lbl,
                "slot": slot_val,
                "tube_type": lower_row.get("unit size"),
                "volume": amt_val,
                "volume_unit": amt_unit,
                "expiration_date": lower_row.get("expiration date"),
                "notes": lower_row.get("technical details"),
            }
        else:
            name = (lower_row.get("sample_name") or "").strip()
            if not name:
                continue
            cf = {
                str(k).strip(): v
                for k, v in row.items()
                if k and k.strip().lower() not in known_generic and str(v or "").strip() != ""
            }
            payload = {
                "tube_id": lower_row.get("tube_id") or "",
                "sample_name": name,
                "alt_names": lower_row.get("alt_names"),
                "sample_type": lower_row.get("sample_type"),
                "cycle_number": lower_row.get("cycle_number"),
                "owner_id": lower_row.get("owner_id") or None,
                "maker_id": lower_row.get("maker_id") or None,
                "is_communal": lower_row.get("is_communal"),
                "freezer_location": lower_row.get("freezer_location"),
                "box_label": lower_row.get("box_label"),
                "slot": lower_row.get("slot"),
                "volume_ul": lower_row.get("volume_ul"),
                "concentration_value": lower_row.get("concentration_value"),
                "concentration_unit": lower_row.get("concentration_unit"),
                "buffer_or_solvent": lower_row.get("buffer_or_solvent"),
                "composition_summary": lower_row.get("composition_summary"),
                "sequence": lower_row.get("sequence"),
                "notes": lower_row.get("notes"),
                "custom_fields": cf,
            }
        imported.append(TubeRecord.from_dict(payload))
    return imported


def format_bench_card(
    tube: TubeRecord,
    fmt: str = "markdown",
    user_db_path: Optional[str] = None,
) -> str:
    """Format a copy-ready Markdown or plain-text Bench Card with live owner/communal status."""
    mode = (fmt or "markdown").strip().lower()
    owner_key = tube.owner_id or tube.owner or tube.maker_id
    owner_line = owner_key or "Unassigned"
    if owner_key and user_db_path is not None:
        u_rec = get_user(owner_key, db_path=user_db_path)
        if u_rec is not None:
            owner_line = f"{u_rec.full_name} ({u_rec.initials}) [{u_rec.status_label}]"
    access_label = "Communal (Shared Lab Stock)" if tube.is_communal else "Personal Stock"

    loc = " > ".join(p for p in (tube.freezer_location, tube.box_label, tube.slot) if p) or "-"
    vol_s = (
        f"{tube.volume_in_unit:g} {tube.volume_unit} ({tube.volume_ul:g} uL)"
        if tube.volume_ul is not None
        else "-"
    )
    conc_s = (
        f"{tube.concentration_value:g} {tube.concentration_unit or ''}".strip()
        if tube.concentration_value is not None
        else "-"
    )
    aliases_s = ", ".join(tube.alt_names) if tube.alt_names else "-"
    cf_items = [f"{k}={v}" for k, v in tube.custom_fields]

    if mode == "text":
        lines = [
            f"=== BENCH CARD: {tube.sample_name} ({tube.tube_id}) ===",
            f"Aliases      : {aliases_s}",
            f"Category     : {tube.sample_type or '-'} | Cycle: {tube.cycle_number or '-'} | Status: {tube.effective_status}",
            f"Owner/Steward: {owner_line}",
            f"Access       : {access_label} (Original Maker: {tube.maker_id or owner_key or '-'})",
            f"Location     : {loc}",
            f"Volume / Conc: {vol_s} | {conc_s}",
        ]
        if tube.working_volume_1x_ml is not None:
            lines.append(
                f"1X Buffer    : {tube.working_volume_1x_ml} mL working | "
                f"Add {tube.loading_buffer_add_per_10ul_sample_ul or '-'} uL per 10 uL sample"
            )
        if tube.composition_summary:
            lines.append(f"Composition  : {tube.composition_summary}")
        if tube.sequence:
            lines.append(f"Sequence     : {tube.sequence}")
        if cf_items:
            lines.append(f"Custom Fields: {', '.join(cf_items)}")
        if tube.notes:
            lines.append(f"Notes        : {tube.notes}")
        return "\n".join(lines)

    # Markdown card
    lines = [
        f"### {tube.sample_name} (`{tube.tube_id}`)",
        f"- **Owner / Steward:** {owner_line} | **Access:** {access_label}",
        f"- **Original Maker:** {tube.maker_id or owner_key or '-'} | **Location:** {loc}",
        f"- **Category:** {tube.sample_type or '-'} | **Cycle:** {tube.cycle_number or '-'} | **Aliases:** {aliases_s}",
        f"- **Volume:** {vol_s} | **Concentration:** {conc_s} | **Status:** {tube.effective_status}",
    ]
    if tube.working_volume_1x_ml is not None:
        lines.append(
            f"- **1X Working Volume:** {tube.working_volume_1x_ml} mL | "
            f"**Loading Dye Addition:** {tube.loading_buffer_add_per_10ul_sample_ul or '-'} uL per 10 uL sample"
        )
    if tube.composition_summary:
        lines.append(f"- **Composition:** {tube.composition_summary}")
    if tube.sequence:
        lines.append(f"- **Sequence:** `{tube.sequence}`")
    if cf_items:
        lines.append(f"- **Custom Fields:** {', '.join(cf_items)}")
    if tube.notes:
        lines.append(f"- **Notes:** {tube.notes}")
    return "\n".join(lines)
