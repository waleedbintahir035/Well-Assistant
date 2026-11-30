"""Hard-rule data checks on extracted table rows.

Only values that cannot be legitimate are flagged. Softer signals (empty
cells, repeated rows) are deliberately NOT checked: in real reports they are
usually normal (a tieback with no hole size, 21 identical PBR rows), and
alerting on them would bury the genuine problems.

A flagged row may be wrong in the source report or misread by the table
extractor, so messages always point back to the source page.
"""

import hashlib
import json

# (top field, base field, label): the base of an interval can't be shallower
# than its top. A "-" or empty cell is not a number, so it is never flagged.
_DEPTH_PAIRS = (
    ("md_top_ft", "md_base_ft", "MD"),
    ("tvd_top_ft", "tvd_base_ft", "TVD"),
)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _fmt(value):
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,}"


def _check_data(data):
    """[(rule, message)] for one row's parsed values."""
    found = []
    for top_key, base_key, label in _DEPTH_PAIRS:
        top, base = _number(data.get(top_key)), _number(data.get(base_key))
        if top is not None and base is not None and base < top:
            found.append((
                "depth_order",
                f"{label} base ({_fmt(base)}) is shallower than {label} top ({_fmt(top)})",
            ))
    for key, value in data.items():
        number = _number(value)
        if number is not None and number < 0 and str(key).endswith("_ft"):
            found.append(("negative_depth", f"{str(key).replace('_', ' ')} is negative ({_fmt(number)})"))
    return found


def _fingerprint(source, section, page, name, data, rule):
    identity = "|".join([
        source or "", section or "", str(page or ""), name or "",
        json.dumps(data, sort_keys=True, default=str), rule,
    ])
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def check_records(records, source_name=None):
    """Findings for every row that breaks a hard rule.

    Each finding is a dict with rule, message, section, page_number,
    record_name, source_document and a stable fingerprint (used so one bad row
    is only ever alerted once).
    """
    findings = []
    seen = set()
    for record in records:
        data = record.get("data") or {}
        source = source_name or record.get("source_document")
        for rule, message in _check_data(data):
            fingerprint = _fingerprint(
                source, record.get("section"), record.get("page_number"),
                record.get("record_name"), data, rule,
            )
            if fingerprint in seen:
                continue  # an identical row repeated in the report: one finding
            seen.add(fingerprint)
            findings.append({
                "rule": rule,
                "message": message,
                "section": record.get("section"),
                "page_number": record.get("page_number"),
                "record_name": (record.get("record_name") or "")[:80],
                "source_document": source,
                "fingerprint": fingerprint,
            })
    return findings


def scan_document(source_name):
    """Check every stored table row of one indexed report."""
    from rag.structured_store import connect

    with connect() as connection:
        rows = connection.execute(
            "SELECT record_json FROM well_records WHERE source_name = ?", (source_name,)
        ).fetchall()
    records = []
    for row in rows:
        try:
            records.append(json.loads(row["record_json"]))
        except ValueError:
            continue
    return check_records(records, source_name)
