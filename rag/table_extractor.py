"""Normalize extracted tables while keeping their original cell values."""

import re

MAX_HEADER_CELL_LENGTH = 100
MAX_HEADER_CELL_WORDS = 10


def clean_cell(value):
    """Normalize whitespace in a cell without changing its reported value."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def extract_table(rows, table_index):
    """Choose a likely header row and retain all remaining cells as row data."""
    cleaned = [[clean_cell(cell) for cell in row] for row in (rows or [])]
    cleaned = [row for row in cleaned if any(row)]
    if not cleaned:
        return {"table_index": table_index, "headers": [], "rows": [], "needs_review": True}

    header_index = _find_header_row(cleaned)
    if header_index is None:
        width = max(len(row) for row in cleaned)
        headers = [f"column_{index + 1}" for index in range(width)]
        data_rows = cleaned
        needs_review = True
    else:
        headers = _unique_headers(cleaned[header_index])
        data_rows = cleaned[header_index + 1 :]
        needs_review = not _looks_like_header(headers)

    width = max([len(headers), *(len(row) for row in data_rows)], default=len(headers))
    headers.extend(f"column_{index + 1}" for index in range(len(headers), width))
    normalized_rows = [row + [""] * (width - len(row)) for row in data_rows]
    return {
        "table_index": table_index,
        "headers": headers,
        "rows": normalized_rows,
        "needs_review": needs_review,
    }


def table_to_text(headers, rows):
    """Render a table as labeled rows for search while preserving cell values."""
    lines = [" | ".join(headers)]
    for row in rows:
        lines.append(" | ".join(f"{header}: {value}" for header, value in zip(headers, row)))
    return "\n".join(lines).strip()


def _find_header_row(rows):
    """Choose a likely header row from generic text/type patterns, not well terms."""
    candidates = []
    # A candidate header must have at least one following row to compare against;
    # otherwise a final narrative row can be mislabeled as the table's header.
    for index, row in enumerate(rows[: min(3, max(0, len(rows) - 1))]):
        if not _looks_like_header(row):
            continue
        nonempty = [cell for cell in row if cell]
        unique_ratio = len(set(cell.casefold() for cell in nonempty)) / max(1, len(nonempty))
        text_ratio = sum(bool(re.search(r"[A-Za-z]", cell)) for cell in nonempty) / max(1, len(nonempty))
        next_row = rows[index + 1] if index + 1 < len(rows) else []
        transitions = sum(
            _cell_kind(header) != _cell_kind(value)
            for header, value in zip(row, next_row) if header and value
        ) / max(1, min(len(row), len(next_row)))
        score = unique_ratio + text_ratio + transitions
        candidates.append((score, -index, index))
    return max(candidates)[2] if candidates else None


def _looks_like_header(row):
    """Check whether a row is mostly distinct, non-empty descriptive labels."""
    values = [value for value in row if value]
    return (
        bool(values)
        # pdfplumber can merge a multi-line narrative/table fragment into one
        # cell. Such text is not a trustworthy column label; keep it as data.
        and all(
            len(value) <= MAX_HEADER_CELL_LENGTH
            and len(value.split()) <= MAX_HEADER_CELL_WORDS
            and not re.search(r"[.!?]\s+[A-Z]", value)
            for value in values
        )
        and len({value.casefold() for value in values}) / len(values) >= 0.6
        and sum(bool(re.search(r"[A-Za-z]", value)) for value in values) >= max(1, len(values) // 2)
    )


def _cell_kind(value):
    """Classify a cell by basic shape so header/data transitions are format-neutral."""
    value = value.strip()
    if not value:
        return "empty"
    if re.fullmatch(r"[+-]?[\d,]+(?:\.\d+)?(?:\s*[A-Za-z/]+)?", value):
        return "numeric"
    if re.fullmatch(r"\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,4})?", value):
        return "date"
    return "text"


def _unique_headers(headers):
    """Make repeated or blank header labels unique without losing their text."""
    seen = {}
    unique = []
    for index, header in enumerate(headers):
        name = header or f"column_{index + 1}"
        seen[name] = seen.get(name, 0) + 1
        unique.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    return unique
