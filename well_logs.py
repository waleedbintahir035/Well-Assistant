"""Well logs in LAS format: read them, keep them, and answer depth/curve questions in code.

A LAS file is a depth table (one row per depth, one column per measurement such as gamma ray or
resistivity). Nothing here calls a model: values, extremes and averages are computed from the file so
the numbers are exact. Files are kept as-is in the logs folder and parsed on demand.
"""

import hashlib
import os
import re
import time
from pathlib import Path

from rag.settings import DATA_HOME

LOGS_DIR = Path(os.getenv("WELL_LOGS_DIR", DATA_HOME / "well_logs"))
MAX_LAS_BYTES = 50 * 1024 * 1024
_HEADER_LINE = re.compile(r"^\s*([^\s.:]+)\s*\.([^\s:]*)\s*(.*?)\s*:\s*(.*)$")
_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_cache = {}


class LasError(ValueError):
    """The file is not a readable LAS log."""


def _text(content):
    if isinstance(content, str):
        return content
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise LasError("Could not read the file as text.")


def parse_las(content):
    """Parse LAS 1.2/2.0 text into {well, curves, parameters, depth_unit, rows}. Raises LasError."""
    text = _text(content)
    section = None
    well, parameters, curves, tokens = {}, {}, [], []
    version = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("~"):
            section = line[1:2].upper()
            continue
        if section == "A":
            tokens.extend(line.replace(",", " ").split())
            continue
        match = _HEADER_LINE.match(raw)
        if not match:
            continue
        mnemonic, unit, value, description = (part.strip() for part in match.groups())
        if section == "V":
            version[mnemonic.upper()] = value
        elif section == "W":
            well[mnemonic.upper()] = {"value": value, "unit": unit, "description": description}
        elif section == "C":
            # In the curve block the text after the unit is the API code, the description follows the colon.
            label = re.sub(r"^\d+\s+", "", description or value)   # LAS often numbers the curves: "2 SONIC DELTA-T"
            curves.append({"mnemonic": mnemonic, "unit": unit, "description": label})
        elif section == "P":
            parameters[mnemonic.upper()] = {"value": value, "unit": unit, "description": description}
    if not curves:
        raise LasError("No curve information (~C) section found; this does not look like a LAS file.")
    if not tokens:
        raise LasError("No data (~A) section found in this LAS file.")
    null_text = (well.get("NULL") or {}).get("value", "-999.25")
    try:
        null = float(null_text)
    except ValueError:
        null = -999.25
    count = len(curves)
    usable = len(tokens) - len(tokens) % count
    if usable < count:
        raise LasError("The data section has fewer values than one row of curves.")
    rows = []
    for start in range(0, usable, count):
        row = []
        for token in tokens[start:start + count]:
            if not _NUMBER.match(token):
                raise LasError(f"Unreadable value {token!r} in the data section.")
            number = float(token)
            row.append(None if number == null else number)
        rows.append(row)
    if rows[0][0] is None:
        raise LasError("The depth column starts with a null value.")
    raw_unit = curves[0]["unit"] or (well.get("STRT") or {}).get("unit") or "F"
    depth_unit = {"F": "ft", "FT": "ft", "FEET": "ft", "M": "m", "METRES": "m", "METERS": "m"}.get(raw_unit.upper(), raw_unit)
    return {
        "version": version.get("VERS", ""),
        "well": {key: value["value"] for key, value in well.items()},
        "well_units": {key: value["unit"] for key, value in well.items()},
        "parameters": parameters,
        "curves": curves,
        "depth_unit": depth_unit,
        "rows": rows,
    }


def _safe_name(filename):
    name = Path(filename or "").name
    if not name.lower().endswith(".las") or len(name) > 200 or any(c in name for c in '<>:"/\\|?*'):
        raise LasError("Choose a file ending in .las.")
    return name


def save_las(filename, content):
    """Validate and store one LAS file. Returns its summary. Different content under a used name is refused."""
    name = _safe_name(filename)
    if len(content) > MAX_LAS_BYTES:
        raise LasError("LAS files must be 50 MB or smaller.")
    parse_las(content)   # refuse files that cannot be read before saving anything
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGS_DIR / name
    if path.exists() and hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(content).digest():
        raise FileExistsError(f"A different log named {name} already exists. Rename the file to upload it.")
    path.write_bytes(content)
    _cache.pop(name, None)
    return summary(name)


def delete_las(name):
    path = LOGS_DIR / _safe_name(name)
    if not path.is_file():
        raise FileNotFoundError(name)
    path.unlink()
    _cache.pop(path.name, None)


def load(name):
    path = LOGS_DIR / _safe_name(name)
    if not path.is_file():
        raise FileNotFoundError(name)
    stamp = path.stat().st_mtime_ns
    cached = _cache.get(path.name)
    if cached and cached[0] == stamp:
        return cached[1]
    data = parse_las(path.read_bytes())
    _cache[path.name] = (stamp, data)
    return data


def list_logs():
    if not LOGS_DIR.is_dir():
        return []
    items = []
    for path in sorted(LOGS_DIR.glob("*.las"), key=lambda p: p.name.lower()):
        try:
            items.append(summary(path.name))
        except (LasError, OSError):
            continue
    return items


def _depths(data):
    return [row[0] for row in data["rows"]]


def summary(name):
    data = load(name)
    depths = _depths(data)
    well = data["well"]
    return {
        "name": name,
        "well": well.get("WELL", ""),
        "company": well.get("COMP", ""),
        "api": well.get("API", ""),
        "county": well.get("CNTY", ""),
        "state": well.get("STAT", ""),
        "start": min(depths),
        "stop": max(depths),
        "depth_unit": data["depth_unit"],
        "samples": len(depths),
        "curves": [c["mnemonic"] for c in data["curves"][1:]],
    }


def chart_data(name, max_points=1200):
    """Everything the chart needs: depth plus one value list per curve (None where missing)."""
    data = load(name)
    rows = data["rows"]
    step = max(1, len(rows) // max_points)
    if step > 1:
        rows = rows[::step]
    curves = []
    for index, curve in enumerate(data["curves"][1:], start=1):
        values = [row[index] for row in rows]
        present = [v for v in values if v is not None]
        curves.append({
            **curve,
            "values": values,
            "min": min(present) if present else None,
            "max": max(present) if present else None,
        })
    return {
        "summary": summary(name),
        "depth": [row[0] for row in rows],
        "curves": curves,
        "downsampled": step > 1,
        "parameters": {key: f"{item['value']} {item['unit']}".strip() for key, item in data["parameters"].items()},
    }


def csv_text(name, top=None, base=None):
    """Every sample of the log as CSV (not the thinned chart data), optionally only between two depths."""
    import csv
    import io
    data = load(name)
    low, high = (None, None) if top is None or base is None else (min(top, base), max(top, base))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([f"{c['mnemonic']} ({c['unit']})" if c.get("unit") else c["mnemonic"] for c in data["curves"]])
    for row in data["rows"]:
        if low is not None and not (low <= row[0] <= high):
            continue
        writer.writerow(["" if value is None else value for value in row])
    return out.getvalue()


# ---------- questions answered in code ----------

_FAMILIES = {
    "gamma": ("gr", "gamma"), "gamma ray": ("gr", "gamma"),
    "resistivity": ("res", "resistiv", "ild", "lld", "rt"),
    "sonic": ("dt", "sonic", "delta"), "density": ("rhob", "density"),
    "neutron": ("nphi", "neutron"), "caliper": ("cali", "caliper"),
    "spontaneous": ("sp", "spontaneous"),
}
_GENERIC_WORDS = {"curve", "curves", "depth", "data", "value", "values", "log", "logs", "deep", "shallow"}
_WORD = re.compile(r"[a-z0-9]+")
_DEPTH_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d{3,6})(?:\.\d+)?(?![\w])")


def _curve_matches(question, data):
    """Curves the question names, by mnemonic, description word or common family name."""
    words = set(_WORD.findall(question.lower()))
    found = []
    for index, curve in enumerate(data["curves"][1:], start=1):
        mnemonic = curve["mnemonic"].lower()
        description = set(w for w in _WORD.findall(curve["description"].lower())
                          if len(w) >= 4 and w not in _GENERIC_WORDS)
        hit = mnemonic in words or bool(description & words)
        if not hit:
            for family, keys in _FAMILIES.items():
                if (family in question.lower() or family in words) and any(
                        mnemonic.startswith(k) or k in curve["description"].lower() for k in keys):
                    hit = True
        if hit:
            found.append(index)
    return found


def _depth_numbers(question):
    return [float(m.group(1).replace(",", "")) for m in _DEPTH_NUMBER.finditer(question)]


def looks_like_log_question(question, logs=None):
    """True only when the question is clearly about a loaded log, so report questions are never hijacked."""
    q = question.lower()
    logs = list_logs() if logs is None else logs
    if not logs:
        return False
    if re.search(r"\b(pages?|reports?|section|appendix|talisman|onshore)\b", q) and not re.search(r"\b(las|well logs?)\b", q):
        return False
    if re.search(r"\b(las|logs?|curves?|logging)\b", q):
        return True
    for item in logs:
        for key in (item["name"], item["api"], item["well"]):
            if key and key.lower() in q:
                return True
    try:
        data = load(logs[0]["name"])
    except (LasError, OSError):
        return False
    return bool(_curve_matches(question, data)) and bool(
        _depth_numbers(question) or re.search(r"\b(depth|feet|ft|highest|lowest|maximum|minimum|peak)\b", q))


def _pick_log(question, logs):
    q = question.lower()
    for item in logs:
        for key in (item["name"], item["api"], item["well"]):
            if key and key.lower() in q:
                return item
    return max(logs, key=lambda item: (LOGS_DIR / item["name"]).stat().st_mtime)


def _fmt(value):
    if value is None:
        return "no value"
    return f"{value:,.2f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:,.0f}"


def _row_at(data, depth):
    rows = data["rows"]
    return min(rows, key=lambda row: abs(row[0] - depth))


def _slice(data, top, base):
    lo, hi = min(top, base), max(top, base)
    return [row for row in data["rows"] if lo <= row[0] <= hi]


def quality_notes(data):
    """Plain-language data problems: missing values and long stretches of exactly zero."""
    notes = []
    unit = data["depth_unit"]
    for index, curve in enumerate(data["curves"][1:], start=1):
        values = [(row[0], row[index]) for row in data["rows"]]
        missing = sum(1 for _, v in values if v is None)
        if missing:
            notes.append(f"{curve['mnemonic']} has {missing} missing value(s).")
        run_start = run_end = None
        runs = []
        for depth, value in values:
            if value == 0:
                run_start = depth if run_start is None else run_start
                run_end = depth
            elif run_start is not None:
                runs.append((run_start, run_end))
                run_start = None
        if run_start is not None:
            runs.append((run_start, run_end))
        for start, end in runs:
            if len([1 for d, v in values if start <= d <= end]) >= 10:
                notes.append(f"{curve['mnemonic']} reads exactly 0 from {_fmt(start)} to {_fmt(end)} {unit}, "
                             "which may be a gap in the log rather than a real measurement.")
    return notes


def _describe(item, data):
    unit = data["depth_unit"]
    curves = ", ".join(
        f"{c['mnemonic']} ({c['description'].strip() or 'no description'}, {c['unit'] or 'no unit'})"
        for c in data["curves"][1:])
    place = ", ".join(part for part in (item["county"], item["state"]) if part)
    return (f"{item['name']} is the log of well {item['well'] or 'unnamed'}"
            + (f" ({item['company']})" if item["company"] else "")
            + (f", {place}" if place else "")
            + f". It covers {_fmt(item['start'])} to {_fmt(item['stop'])} {unit} with {item['samples']} samples. "
            f"Curves: {curves}.")


def _stat_line(data, index, rows):
    curve = data["curves"][index]
    present = [(row[0], row[index]) for row in rows if row[index] is not None]
    if not present:
        return f"{curve['mnemonic']}: no values in that interval."
    low = min(present, key=lambda p: p[1])
    high = max(present, key=lambda p: p[1])
    mean = sum(v for _, v in present) / len(present)
    unit = data["depth_unit"]
    return (f"{curve['mnemonic']} ({curve['unit'] or 'no unit'}): highest {_fmt(high[1])} at {_fmt(high[0])} {unit}, "
            f"lowest {_fmt(low[1])} at {_fmt(low[0])} {unit}, average {_fmt(mean)} over {len(present)} samples.")


def answer_question(question, logs=None, force=False):
    """Return (message, log_name) for a log question, or None when it is not one.

    force=True is for a chat opened on one specific log: every question there is about that log.
    """
    logs = list_logs() if logs is None else logs
    if not logs or not (force or looks_like_log_question(question, logs)):
        return None
    item = _pick_log(question, logs)
    data = load(item["name"])
    q = question.lower()
    unit = data["depth_unit"]
    cite = f"({item['name']})"
    curves = _curve_matches(question, data)
    depths = _depth_numbers(question)
    parts = []

    if re.search(r"\b(quality|missing|null|gaps?|problems?|issues?|anomal\w*|suspicious|zeros?)\b", q):
        notes = quality_notes(data)
        parts.append(" ".join(notes) if notes else "No missing values or long stretches of exactly zero were found.")
    elif re.search(r"\b(operator|company|county|state|api|well name|location|elevation|kelly|bottom hole|bht|which well|temperature)\b", q) and not curves:
        well, params = data["well"], data["parameters"]
        facts = [f"{label}: {well[key]}" for key, label in (
            ("WELL", "well"), ("COMP", "company"), ("CNTY", "county"), ("STAT", "state"), ("API", "API"),
            ("LOC", "location"), ("DATE", "completion date")) if well.get(key)]
        for key, label in (("BHT", "bottom-hole temperature"), ("EKB", "Kelly bushing elevation")):
            if params.get(key):
                facts.append(f"{label}: {params[key]['value']} {params[key]['unit']}".strip())
        parts.append("; ".join(facts) + ".")
    elif re.search(r"\b(which|what|list|available|how many)\b.*\b(curves?|logs?|measurements?)\b|\bdepth range\b|\bhow deep\b|\blogged (from|interval)\b|\bsamples\b", q) and not curves:
        parts.append(_describe(item, data))
    elif curves and len(depths) == 1 and not re.search(r"\b(highest|lowest|maximum|minimum|peak|average|mean|max|min)\b", q):
        row = _row_at(data, depths[0])
        parts.append(f"At {_fmt(row[0])} {unit}: " + "; ".join(
            f"{data['curves'][i]['mnemonic']} = {_fmt(row[i])} {data['curves'][i]['unit']}".strip() for i in curves) + ".")
    elif curves:
        rows = _slice(data, depths[0], depths[1]) if len(depths) >= 2 else data["rows"]
        if not rows:
            return (f"The log has no samples between {_fmt(depths[0])} and {_fmt(depths[1])} {unit}. "
                    f"It covers {_fmt(item['start'])} to {_fmt(item['stop'])} {unit}. {cite}", item["name"])
        scope = f" between {_fmt(rows[0][0])} and {_fmt(rows[-1][0])} {unit}" if len(depths) >= 2 else ""
        parts.append("\n".join(_stat_line(data, i, rows) for i in curves) + (f"\n(Interval{scope}.)" if scope else ""))
    elif len(depths) == 1:
        row = _row_at(data, depths[0])
        parts.append(f"At {_fmt(row[0])} {unit}: " + "; ".join(
            f"{c['mnemonic']} = {_fmt(row[i])} {c['unit']}".strip() for i, c in enumerate(data["curves"][1:], start=1)) + ".")
    else:
        parts.append(_describe(item, data))
        notes = quality_notes(data)
        if notes:
            parts.append("Check: " + " ".join(notes))
    return (" ".join(parts) + f" {cite}", item["name"])


def reply_payload(question, source_document=None):
    """A chat-shaped answer for a log question, or None so the normal agent handles it.

    A chat opened on a .las log answers everything from that log. A chat opened on a report (PDF/DOCX)
    never uses logs, so a report's questions can never be answered from another well's data.
    """
    started = time.monotonic()
    if source_document and source_document.lower().endswith(".las"):
        try:
            logs = [summary(source_document)]
        except (OSError, LasError):
            return None
        result = answer_question(question, logs, force=True)
    elif source_document:
        return None
    else:
        result = answer_question(question)
    if result is None:
        return None
    message, name = result
    return {
        "message": message,
        "plan": [{"task": "Read the well log file", "tool": "well_log_lookup", "arguments": {"log": name}}],
        "confidence": {"level": "high", "reason": "Computed directly from the LAS file; no model was used."},
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "followups": [],
        "provider_used": "code",
    }
