"""Alert rules that people add themselves (Settings > Alert rules), kept next to the built-in checks.

A rule is one comparison on one column of one section, for example
"Perforation / md_top_ft  >  15000  -> warning". Rules live in the data folder so the web app, the MCP
server and the CLI all see the same list. They are plain data, never code.
"""

import json
import os
import tempfile
import threading
import uuid
from pathlib import Path

from rag import settings

_lock = threading.Lock()
OPS = {">": "is greater than", "<": "is less than", ">=": "is at least", "<=": "is at most",
       "==": "equals", "!=": "does not equal", "contains": "contains"}
SEVERITIES = ("warning", "error")
MAX_RULES = 100


def _path():
    return Path(settings.EXTRACTED_DATA_DIR) / "custom_rules.json"


def _read():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _write(items):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(items, stream, indent=2)
    os.replace(temporary, path)


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


def _clean(section, field, op, value, severity, name=""):
    section, field, value = str(section or "").strip(), str(field or "").strip(), str(value if value is not None else "").strip()
    if not section or not field:
        raise ValueError("Choose a section and a column.")
    if op not in OPS:
        raise ValueError("Choose a comparison.")
    if severity not in SEVERITIES:
        raise ValueError("Severity must be warning or error.")
    if not value:
        raise ValueError("Enter a value to compare with.")
    if op not in ("contains", "==", "!=") and _number(value) is None:
        raise ValueError(f"'{OPS[op]}' needs a number.")
    if len(value) > 100 or len(str(name)) > 100:
        raise ValueError("That is too long.")
    label = str(name).strip() or f"{section}: {field} {OPS[op]} {value}"
    return {"section": section, "field": field, "op": op, "value": value, "severity": severity, "name": label}


def list_rules():
    return _read()


def add_rule(section, field, op, value, severity="warning", name=""):
    rule = _clean(section, field, op, value, severity, name)
    with _lock:
        items = _read()
        if len(items) >= MAX_RULES:
            raise ValueError(f"At most {MAX_RULES} rules.")
        rule.update(id=uuid.uuid4().hex[:10], enabled=True)
        _write(items + [rule])
    return rule


def set_enabled(rule_id, enabled):
    with _lock:
        items = _read()
        for item in items:
            if item.get("id") == rule_id:
                item["enabled"] = bool(enabled)
                _write(items)
                return True
    return False


def delete_rule(rule_id):
    with _lock:
        items = _read()
        kept = [item for item in items if item.get("id") != rule_id]
        if len(kept) == len(items):
            return False
        _write(kept)
    return True


def matches(rule, data):
    """Does this row's value break the rule? A missing or non-numeric cell never does."""
    if rule["field"] not in data:
        return False
    cell = data[rule["field"]]
    op, wanted = rule["op"], rule["value"]
    if op == "contains":
        return wanted.lower() in str(cell).lower()
    if op in ("==", "!="):
        a, b = _number(cell), _number(wanted)
        same = (a is not None and b is not None and a == b) or str(cell).strip().lower() == wanted.lower()
        return same if op == "==" else not same and cell not in (None, "", "-")
    a, b = _number(cell), _number(wanted)
    if a is None or b is None:
        return False
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]


def check(records, rules=None):
    """[(record, rule_key, message, severity)] for rows that break an enabled custom rule."""
    rules = [r for r in (_read() if rules is None else rules) if r.get("enabled", True)]
    found = []
    for record in records:
        data = record.get("data") or {}
        for rule in rules:
            if record.get("section") == rule["section"] and matches(rule, data):
                message = f"{rule['name']} (value {data[rule['field']]})"
                found.append((record, f"custom:{rule['id']}", message, rule["severity"]))
    return found


def fields():
    """{section: [column, ...]} that exist in the indexed reports, so the form only offers real choices."""
    from rag.structured_store import connect

    seen = {}
    with connect() as connection:
        rows = connection.execute("SELECT section, record_json FROM well_records").fetchall()
    for row in rows:
        try:
            data = (json.loads(row["record_json"]).get("data") or {})
        except ValueError:
            continue
        seen.setdefault(row["section"], set()).update(data.keys())
    return {section: sorted(columns) for section, columns in sorted(seen.items())}


def preview(rule_fields, limit=5):
    """How many rows a rule would flag across all indexed reports, plus a few examples. Sends nothing."""
    from rag.structured_store import connect

    rule = _clean(**rule_fields)
    rule["id"], rule["enabled"] = "preview", True
    hits, total = [], 0
    with connect() as connection:
        rows = connection.execute(
            "SELECT source_name, record_json FROM well_records WHERE section = ?", (rule["section"],)).fetchall()
    for row in rows:
        try:
            record = json.loads(row["record_json"])
        except ValueError:
            continue
        for _record, _key, message, _sev in check([record], [rule]):
            total += 1
            if len(hits) < limit:
                hits.append({"report": row["source_name"], "page": record.get("page_number"), "message": message})
    return {"count": total, "examples": hits}
