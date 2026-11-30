"""Convert extracted report tables into cautious, source-linked well records."""

import json
import re

from .pdf_processor import detect_section


NUMBER_PATTERN = re.compile(
    r"^[\s]*([+-]?(?:\d[\d,]*)(?:\.\d+)?)[\s]*([A-Za-z][A-Za-z0-9/^_-]*)?[\s]*$"
)


def parse_well_document(document):
    """Extract table rows into structured records without discarding raw values."""
    records = []
    review_items = []
    found_sections = []
    seen_sections = set()
    for block in document.blocks:
        if block.block_type == "heading":
            block.section = block.text.strip().rstrip(":") or block.section
        section = block.section or _infer_section(block.text, block.headers)
        if section and section not in seen_sections:
            found_sections.append(section)
            seen_sections.add(section)
        if block.block_type == "table" and block.rows:
            section = section or _infer_section(block.text, block.headers) or "Unclassified"
            for row_index, row in enumerate(block.rows, start=1):
                record = _parse_table_row(block, row, row_index, section)
                records.append(record)
                if record["needs_review"]:
                    review_items.append({
                        "source_document": document.source_name,
                        "page_number": block.page_number,
                        "section": section,
                        "record_number": row_index,
                        "reason": record["review_reason"],
                    })

    return {
        "source_document": document.source_name,
        "source_path": document.source_path,
        "sha256": document.sha256,
        "records": records,
        "present_sections": found_sections,
        "missing_sections": [],
        "review_items": review_items,
    }


def _parse_table_row(block, row, row_index, section):
    """Map one table row to normalized data while retaining exact source cells."""
    headers = block.headers or [f"column_{index + 1}" for index in range(len(row))]
    headers = headers + [f"column_{index + 1}" for index in range(len(headers), len(row))]
    raw_values = {header: value for header, value in zip(headers, row)}
    data = {}
    review_reasons = []
    units = set()

    for header, raw_value in raw_values.items():
        key = normalize_field(header, section)
        if not key:
            continue
        value, unit, unclear = _convert_value(key, raw_value)
        data[key] = value
        if unit:
            units.add(unit)
        if unclear:
            review_reasons.append(f"Could not parse {header}: {raw_value}")

    if units:
        data["unit"] = sorted(units)[0] if len(units) == 1 else sorted(units)

    record_name = _record_name(data, row)
    if block.needs_review:
        review_reasons.append(block.review_reason or "Table header needs review")
    if not data:
        review_reasons.append("No table fields could be normalized")

    return {
        "source_document": block.source_name,
        "source_path": block.source_path,
        "page_number": block.page_number,
        "section": section,
        "record_type": "table_row",
        "record_number": row_index,
        "table_index": block.table_index,
        "record_name": record_name,
        "data": data,
        "raw_values": raw_values,
        "source_text": block.text,
        "needs_review": bool(review_reasons),
        "review_reason": "; ".join(dict.fromkeys(review_reasons)) or None,
    }


def normalize_field(header, section=None):
    """Map common well-report header variants to stable field names."""
    normalized = re.sub(r"[^a-z0-9]+", " ", header.casefold()).strip()
    aliases = {
        "remove cement": "remove_cement", "string type": "string_type",
        "hole size": "hole_size", "hole diameter": "hole_size",
        "casing size": "casing_size", "csg size": "casing_size",
        "md top": "md_top", "top md": "md_top", "top depth": "md_top",
        "md base": "md_base", "base md": "md_base", "bottom md": "md_base",
        "toc": "toc", "top of cement": "toc", "cement top": "toc",
        "formation": "formation_name", "formation name": "formation_name",
        "formation type": "type", "show": "show", "hydraulic casing punch depth": "depth",
        "punch depth": "depth", "setting depth": "setting_depth",
        "perforation top": "perforation_top", "perf top": "perforation_top",
        "perforation base": "perforation_base", "perf base": "perforation_base",
        "depth": "depth", "measured depth": "measured_depth", "md": "measured_depth",
        "casing": "casing", "casing string": "casing", "section": "section_name",
        "description": "description", "type": "type", "show status": "show",
        "fluid": "fluid", "fluid type": "fluid_type", "pill": "pill",
        "plug": "plug", "plug name": "plug", "tool": "tool",
        "name": "name", "size": "size", "diameter": "diameter",
        "length": "length", "weight": "weight", "from": "from_depth",
        "to": "to_depth", "top": "top_depth", "base": "base_depth",
    }
    field = aliases.get(normalized)
    if not field and "remove cement" in normalized:
        field = "remove_cement"
    if not field and normalized.endswith("string type"):
        field = "string_type"
    if field == "formation_name" and section and section.casefold() != "formation":
        return "name"
    if not field:
        field = re.sub(r"\s+", "_", normalized)
    return field or None


def _convert_value(key, raw_value):
    """Parse obvious scalar values without relying on a predefined field catalog."""
    value = raw_value.strip() if isinstance(raw_value, str) else ""
    if not value:
        return None, None, False
    if value.casefold() in {"true", "false"}:
        return value.casefold() == "true", None, False
    if value[:1] in {"[", "{"}:
        try:
            return json.loads(value), None, False
        except json.JSONDecodeError:
            pass
    match = NUMBER_PATTERN.match(value)
    if match:
        number_text, unit = match.groups()
        number = float(number_text.replace(",", ""))
        parsed = int(number) if number.is_integer() else number
        return parsed, unit.upper() if unit else None, False
    looks_numeric = bool(re.search(
        r"(?:^|_)(?:md|tvd|depth|size|pressure|weight|rate|volume|gradient|length|diameter)(?:_|$)",
        key,
    ))
    return value, None, looks_numeric


def _record_name(data, row):
    """Choose a clear label from extracted data, otherwise retain the first cell."""
    for key in ("casing", "formation_name", "plug", "name", "tool", "fluid", "description"):
        value = data.get(key)
        if value not in (None, ""):
            return str(value)
    return next((value for value in row if value), None)


def _infer_section(text, headers):
    """Infer a known section from visible heading or column labels only."""
    joined = " ".join([text or "", *(headers or [])])
    return detect_section(joined)


