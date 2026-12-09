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


def _check_pairs(data):
    """Rules that compare two numbers inside one row."""
    found = []
    string_size, hole_size = _number(data.get("string_size_in")), _number(data.get("hole_size_in"))
    if string_size is not None and hole_size is not None and string_size > hole_size:
        found.append(("string_larger_than_hole",
                      f"pipe size ({_fmt(string_size)} in) is larger than the hole it is run in ({_fmt(hole_size)} in)"))
    toc, base = _number(data.get("toc_ft")), _number(data.get("md_base_ft"))
    if toc is not None and base is not None and toc > base:
        found.append(("cement_top_below_shoe",
                      f"top of cement ({_fmt(toc)}) is deeper than the casing shoe ({_fmt(base)})"))
    for label in ("top", "base"):
        md, tvd = _number(data.get(f"md_{label}_ft")), _number(data.get(f"tvd_{label}_ft"))
        if md is not None and tvd is not None and tvd > md:
            found.append(("tvd_exceeds_md", f"TVD {label} ({_fmt(tvd)}) is deeper than MD {label} ({_fmt(md)})"))
    return found


def _check_wellbore(records):
    """Rules that compare rows with each other: [(record, rule, message)].

    A perforation or plug deeper than every casing shoe can be real in an open-hole completion, so the
    message says to check the page rather than calling it an error. Overlapping perforation intervals
    can be a deliberate re-perforation, so they are reported once per overlap for the same reason.
    """
    found = []
    shoes = [_number((r.get("data") or {}).get("md_base_ft")) for r in records if r.get("section") == "Hole Casing Data"]
    shoes = [value for value in shoes if value is not None]
    if shoes:
        deepest = max(shoes)
        for record in records:
            data = record.get("data") or {}
            base = _number(data.get("md_base_ft"))
            if record.get("section") in ("Perforation", "Solid Plug", "Cement Plug") and base is not None and base > deepest:
                found.append((record, "below_deepest_casing",
                              f"{record['section'].lower()} base ({_fmt(base)}) is deeper than the deepest casing shoe ({_fmt(deepest)}); check it is open hole"))
    perforations = []
    for record in records:
        data = record.get("data") or {}
        top, base = _number(data.get("md_top_ft")), _number(data.get("md_base_ft"))
        if record.get("section") == "Perforation" and top is not None and base is not None and base >= top:
            perforations.append((top, base, record))
    perforations.sort(key=lambda item: (item[0], item[1]))
    for (top_a, base_a, _), (top_b, base_b, record_b) in zip(perforations, perforations[1:]):
        if top_b < base_a:
            found.append((record_b, "overlapping_perforations",
                          f"perforation {_fmt(top_b)}-{_fmt(base_b)} overlaps {_fmt(top_a)}-{_fmt(base_a)}"))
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
    records = list(records)
    flagged = []
    for record in records:
        data = record.get("data") or {}
        flagged.extend((record, rule, message) for rule, message in _check_data(data) + _check_pairs(data))
    flagged.extend(_check_wellbore(records))
    severity = {}
    try:  # rules people added in Settings; a broken rules file must never stop the built-in checks
        from . import custom_rules
        for record, rule, message, level in custom_rules.check(records):
            flagged.append((record, rule, message))
            severity[rule] = level
    except Exception:
        pass
    for record, rule, message in flagged:
        data = record.get("data") or {}
        source = source_name or record.get("source_document")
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
            "severity": severity.get(rule, "error"),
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
