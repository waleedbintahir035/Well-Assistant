"""A quick, model-free overview of an indexed report.

Feeds the upload summary card, the starter questions shown when a report is
opened, and the suggested follow-ups. Everything is derived from what was
already extracted (blocks, table records), so it costs no model calls and is
cached per file content.
"""

import json
import re
import statistics

from .document_cache import load_parsed_document
from .structured_store import connect, get_document_by_name

_CACHE = {}

# "Well Name: 30/17b-A30 (27)", "Water Depth: 265ft", "Spud A30 Sidetrack 26th May ..."
_FACT_PATTERN = re.compile(
    r"^(?P<label>Well Name|Well No\.?|Field|Operator|Rig|Water Depth|Spud[A-Za-z ]{0,25}?|"
    r"TD of Well|Total Depth|Location)\b\s*[:\-]?\s*(?P<value>\S.{2,70})$",
    re.IGNORECASE,
)
_CLEAN_HEADING = re.compile(r"^[A-Za-z][A-Za-z ,&/\-]{7,55}$")
_HEADING_SKIP = re.compile(
    r"contents|appendix|approval|reviewed|written by|page|figure|table of|end of well|energy|ltd|limited",
    re.IGNORECASE,
)


_LABEL_NAMES = {"td of well": "Total Depth reached", "spud": "Spud"}


def _clean_label(label):
    label = re.sub(r"\s+", " ", label).strip()
    return _LABEL_NAMES.get(label.lower(), label[:1].upper() + label[1:])


def _facts(blocks):
    facts, seen = [], set()
    for block in blocks:
        if (block.page_number or 0) > 40 or block.block_type == "table":
            continue
        match = _FACT_PATTERN.match(block.text.strip())
        if not match:
            continue
        label = _clean_label(match.group("label"))
        value = match.group("value").strip()
        # Skip OCR noise: a real value has at least a few letters or digits in a row.
        if label in seen or not re.search(r"[A-Za-z0-9]{3}", value):
            continue
        seen.add(label)
        facts.append({"label": label, "value": value})
        if len(facts) >= 6:
            break
    return facts


def _section_stats(source_name):
    """(section, record_count, median MD top or None) for each extracted table."""
    stats = []
    with connect() as connection:
        rows = connection.execute(
            "SELECT section, record_json FROM well_records WHERE source_name = ?", (source_name,)
        ).fetchall()
    by_section = {}
    for row in rows:
        by_section.setdefault(row["section"], []).append(row["record_json"])
    for section, payloads in by_section.items():
        tops = []
        for payload in payloads:
            try:
                value = (json.loads(payload).get("data") or {}).get("md_top_ft")
            except (ValueError, AttributeError):
                continue
            if isinstance(value, (int, float)):
                tops.append(value)
        median = round(statistics.median(tops), -2) if len(tops) >= 3 else None
        stats.append((section, len(payloads), median))
    return sorted(stats, key=lambda item: -item[1])


def _starter_questions(stats, facts, headings):
    questions = ["Summarize this report"]
    if any(fact["label"] == "Well Name" for fact in facts):
        questions.append("What is the well name?")
    if stats:
        section, count, _ = stats[0]
        questions.append(f"How many {section} entries are there?")
    if len(stats) > 1:
        questions.append(f"List all {stats[1][0]} entries")
    for section, _, median in stats:
        if median:
            questions.append(f"How many {section} entries have MD top greater than {int(median)}?")
            break
    for heading in headings[:2]:
        questions.append(f"What does the report say about {heading}?")
    if not stats:
        # A report with no extracted tables is prose: offer open-ended questions.
        questions.extend(["What problems or delays were reported?", "What are the key findings?"])
    elif len(questions) < 4:
        questions.append("What are the key findings?")
    return questions[:6]


def _headings(blocks):
    found = []
    for block in blocks:
        if block.block_type != "heading" or (block.page_number or 0) < 3:
            continue
        # Drop leading numbering like "2.2.4 " and require clean, real words
        # (OCR garbage such as "9°/,” Window Milling" is skipped).
        text = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", block.text.strip())
        if (
            _CLEAN_HEADING.match(text) and not _HEADING_SKIP.search(text) and text not in found
            and any(char.islower() for char in text)  # all-caps lines are usually OCR fragments
        ):
            found.append(text)
    return found


def build_overview(source_name):
    """Overview dict for a report, or None when it isn't indexed."""
    document = get_document_by_name(source_name)
    if not document:
        return None
    key = (source_name, document["sha256"])
    if key in _CACHE:
        return _CACHE[key]
    parsed = load_parsed_document(
        document["sha256"], source_name=source_name, source_path=document["source_path"]
    )
    if parsed is None:
        return None
    blocks = parsed.blocks
    pages = {block.page_number for block in blocks if block.page_number}
    # A page counts as scanned when OCR was needed and no real table was read
    # from it (a native-text page with an OCR'd logo still has its tables).
    table_pages = {block.page_number for block in blocks if block.block_type == "table"}
    scanned = {
        block.page_number for block in blocks
        if block.page_number and block.extraction_method in {"ocr", "image_ocr"}
        and block.text.strip() and block.page_number not in table_pages
    }
    facts = _facts(blocks)
    stats = _section_stats(source_name)
    all_headings = _headings(blocks)
    # Spread the starter-question picks across the report, not just its start.
    spread = all_headings[::max(1, len(all_headings) // 3)]
    from alerts.rules import scan_document
    try:
        issues = [
            {key: item.get(key) for key in ("message", "section", "page_number", "record_name")}
            for item in scan_document(source_name)
        ]
    except Exception:
        issues = []
    overview = {
        "source_name": source_name,
        "anomalies": issues,
        "pages": max(pages) if pages else 0,
        "tables": sum(1 for block in blocks if block.block_type == "table"),
        "scanned_pages": len(scanned),
        "sections": [{"section": s, "count": c} for s, c, _ in stats],
        "facts": facts,
        "starter_questions": _starter_questions(stats, facts, spread),
        "headings": all_headings,
        "section_stats": [{"section": s, "count": c, "median_md_top": m} for s, c, m in stats],
    }
    _CACHE[key] = overview
    return overview
