"""Search extracted well records for exact values, filters, and counts."""

import difflib
import json
import re

from . import progress
from .structured_store import connect, list_documents
from .well_parser import normalize_field

# A query word that survives every other filtering step in _entity_terms
# (field names, section-name words, digits) ends up required to literally
# appear in a record's text - so any ordinary English function word left
# out of this list silently fails every otherwise-correct match. "they" in
# "how many X are there, and what are they?" and "there" in "are there"
# both did exactly this (found via real failing queries), and both are
# generic English, not well-report jargon - a hand-picked list will keep
# missing more of these for arbitrary phrasing on arbitrary documents, so
# this is a full standard closed-class word list (pronouns, auxiliary/modal
# verbs, prepositions, conjunctions, determiners, question words) plus the
# report/query-specific filler this module already depended on.
STOP_WORDS = {
    # Pronouns
    "i", "me", "my", "mine", "we", "us", "our", "ours", "you", "your", "yours",
    "he", "him", "his", "she", "her", "hers", "it", "its", "they", "them",
    "their", "theirs", "this", "that", "these", "those", "who", "whom", "whose",
    "which", "what", "itself", "themselves",
    # Auxiliary/modal/be verbs
    "am", "is", "are", "was", "were", "be", "been", "being", "do", "does",
    "did", "doing", "have", "has", "had", "having", "will", "would", "shall",
    "should", "can", "could", "may", "might", "must",
    # Prepositions and conjunctions
    "and", "or", "but", "if", "because", "as", "until", "while", "of", "at",
    "by", "for", "with", "about", "against", "between", "into", "through",
    "during", "before", "after", "above", "below", "to", "from", "up", "down",
    "in", "out", "on", "off", "over", "under", "again", "further", "then",
    "once", "than", "so",
    # Determiners/quantifiers
    "a", "an", "the", "all", "any", "both", "each", "few", "more", "most",
    "other", "some", "such", "no", "nor", "not", "only", "own", "same", "too",
    "very", "every",
    # Question words
    "when", "where", "why", "how",
    # Report/query-specific filler this module already relied on
    "just", "list", "recorded", "well", "report", "give", "show", "those",
    "greater", "less", "higher", "lower", "least", "find", "count", "counts",
    "number", "entries", "entry", "marked", "applied", "performed", "removed",
    "remove", "cement", "many", "listed", "exist", "exists",
}


_NON_CASING_HARDWARE_TERMS = ("pup joint", "crossover", "cross-over", "x-o", "vetco")


def _mentions_non_casing_hardware(record):
    """Detect completion/tubing hardware rows mixed into a casing-labeled section.

    Scanned well reports can OCR a completion schematic's pup joints and
    crossover connectors into the same section label as the real drilling
    casing programme. Both end up as generic "casing"-tagged table rows, so a
    plain "casing size" query would otherwise return tubing hardware sizes
    alongside (or instead of) the actual casing string.
    """
    haystack = " ".join([
        str(record.get("record_name") or ""),
        json.dumps(record.get("raw_values", {}), ensure_ascii=False),
    ]).casefold()
    return any(term in haystack for term in _NON_CASING_HARDWARE_TERMS)


def _row_searchable(row, record=None):
    """All text belonging to one stored record, for term matching."""
    record = record if record is not None else json.loads(row["record_json"])
    return " ".join([
        row["section"], row["record_name"] or "", row["source_text"],
        json.dumps(record.get("data", {}), ensure_ascii=False),
        json.dumps(record.get("raw_values", {}), ensure_ascii=False),
    ])


def _row_terms(row, record=None):
    """Words in one record, plus their singular forms (so 'plugs' meets 'plug')."""
    words = set(re.findall(r"[a-z0-9]+", _row_searchable(row, record).casefold()))
    return words | {_singularize(word) for word in words}


def search_structured_data(query, source_document=None, section=None, limit=200, db_path=None):
    """Search SQLite records, perform counts in Python, and return source citations."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A non-empty well-data query is required.")
    documents = list_documents(db_path) if db_path else list_documents()
    with connect(db_path) if db_path else connect() as connection:
        rows = connection.execute(
            "SELECT * FROM well_records ORDER BY source_name COLLATE NOCASE, id"
        ).fetchall()

    requested_source = source_document.casefold() if source_document else None
    # Resolve sections and columns only against the report actually being
    # asked about - another report's section/column names must never win.
    source_rows = [
        row for row in rows
        if not requested_source or requested_source in row["source_name"].casefold()
    ] or rows
    requested_section = section or _section_for_query(query, source_rows)
    section_rows = [
        row for row in source_rows
        if not requested_section or row["section"].casefold() == requested_section.casefold()
    ] or source_rows
    numeric_filters, unresolved_comparison = _numeric_filters(query, section_rows)
    terms = _query_terms(query)
    entity_terms = _entity_terms(query, requested_section, source_rows)
    exact_numbers = set() if (numeric_filters or unresolved_comparison) else {
        term for term in terms if term.isdigit()
    }
    wants_casing = "casing" in terms
    wants_hardware_detail = bool(re.search(
        r"\b(pup joint|crossover|cross-over|x-o|vetco)\b", query, re.IGNORECASE
    ))
    if requested_section:
        # With the table already identified, a leftover query word only acts
        # as a filter if it occurs somewhere in that table ("gas" in "which
        # formations show gas"). Words that occur nowhere in it ("depths" in
        # "what are their depths", "tell") describe the request, not a value,
        # and must not exclude every row.
        section_vocabulary = set()
        for row in section_rows:
            if row["section"].casefold() == requested_section.casefold():
                section_vocabulary |= _row_terms(row)
        entity_terms = {term for term in entity_terms if term in section_vocabulary}
    matches = []
    for row in rows:
        if requested_source and requested_source not in row["source_name"].casefold():
            continue
        if requested_section and row["section"].casefold() != requested_section.casefold():
            continue
        record = json.loads(row["record_json"])
        # Exact counts use table records; paragraph text belongs to semantic RAG.
        if record.get("record_type") != "table_row":
            continue
        if wants_casing and not wants_hardware_detail and _mentions_non_casing_hardware(record):
            continue
        if any(
            not _matches_numeric_filter(_record_field_value(record, field), operator, threshold)
            for field, operator, threshold in numeric_filters
        ):
            continue
        searchable = _row_searchable(row, record)
        searchable_terms = _row_terms(row, record)
        if entity_terms:
            # Ignore unmatched filler words instead of requiring every user token
            # to occur verbatim in a row. A candidate still needs meaningful overlap.
            matched_terms = len(entity_terms & searchable_terms)
            minimum_matches = max(1, (len(entity_terms) + 2) // 3)
            if matched_terms < minimum_matches:
                continue
        if exact_numbers and not exact_numbers.issubset(searchable_terms):
            continue
        score = _score(searchable, terms)
        if numeric_filters or requested_section or not terms or score > 0:
            matches.append((score, record))

    matches.sort(key=lambda item: (-item[0], item[1]["source_document"].casefold(), item[1]["record_number"] or 0))
    is_count = bool(re.search(
        r"\b(how many|counts?|number of|is there (?:a|any)|are there (?:any)?)\b", query, re.IGNORECASE
    ))
    if is_count and re.search(r"\b(applied|performed|removed|remove cement)\b", query, re.IGNORECASE):
        # "...with cement removed": keep rows whose own yes/no column says so.
        # Applies only to tables that actually have such a column, whatever
        # their section is called.
        flagged = [
            item for item in matches
            if "remove_cement" in item[1].get("data", {})
        ]
        if flagged:
            matches = [
                item for item in flagged
                if str(item[1]["data"]["remove_cement"]).strip().casefold() in {"yes", "y", "true"}
            ]
    records = [record for _, record in matches[:limit]]
    where = progress.pages_text(records)
    progress.emit("step", f"Looked up the {requested_section} table: {len(matches)} matching row(s)" + (f", {where}" if where else "")
                  if requested_section else f"Searched the extracted tables: {len(matches)} matching row(s)" + (f", {where}" if where else ""))
    missing_query = bool(re.search(r"\bmissing|not included|not recorded\b", query, re.IGNORECASE))
    if missing_query:
        return {
            "query": query,
            "documents": [
                {
                    "source_document": doc["source_name"],
                    "missing_sections": doc["missing_sections"],
                }
                for doc in documents
                if not requested_source or requested_source in doc["source_name"].casefold()
            ],
            "matches": [],
            "found": bool(documents),
        }
    section_total = sum(
        1 for row in section_rows
        if requested_section and row["section"].casefold() == requested_section.casefold()
        and json.loads(row["record_json"]).get("record_type") == "table_row"
    )
    if unresolved_comparison:
        return {
            "query": query,
            "count": None,
            "matches": [],
            "found": False,
            "resolved_section": requested_section,
            "section_total": section_total,
            "unresolved_comparison": unresolved_comparison,
        }
    count_by_document = {}
    if is_count:
        for _, record in matches:
            source = record["source_document"]
            count_by_document[source] = count_by_document.get(source, 0) + 1
    return {
        "query": query,
        "resolved_section": requested_section,
        "section_total": section_total,
        "listing": bool(re.search(
            r"\b(list|show|which|enumerate|what are|give me|all (?:the )?)\b", query, re.IGNORECASE
        )),
        "filters": [
            {"field": field, "operator": operator, "value": threshold}
            for field, operator, threshold in numeric_filters
        ],
        "count": len(matches) if is_count else None,
        "count_by_document": count_by_document if is_count else None,
        "matches": records,
        "documents": [
            {
                "source_document": doc["source_name"],
                "present_sections": doc["present_sections"],
                "missing_sections": doc["missing_sections"],
            }
            for doc in documents
            if not requested_source or requested_source in doc["source_name"].casefold()
        ] if not records else [],
        "found": bool(records),
    }


def _section_for_query(query, rows):
    """Resolve a section from labels actually present in the indexed report."""
    query_terms = _query_terms(query)
    query_terms.difference_update(_matched_field_terms(query, rows))
    section_terms = {}
    for row in rows:
        section = row["section"]
        words = set(re.findall(r"[a-z0-9]+", section.casefold()))
        words |= {_singularize(word) for word in words}
        section_terms[section] = words
    scored = sorted(
        (
            (sum(1 for term in query_terms if _word_matches(term, words)), section)
            for section, words in section_terms.items()
        ),
        reverse=True,
    )
    if not scored or scored[0][0] == 0:
        return None
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


_NUMBER = r"\d[\d,]*(?:\.\d+)?(?:\s*k\b)?"
# Ordered most-specific first ("no less than" before "less than", ">=" before ">").
# The "greater" pattern tolerates common misspellings (greather, grater, greter).
_COMPARISON_WORDS = (
    (">=", r"at\s+least|no\s+less\s+than|not\s+less\s+than|minimum(?:\s+of)?|>=|≥"),
    ("<=", r"at\s+most|no\s+more\s+than|not\s+more\s+than|maximum(?:\s+of)?|up\s+to|<=|≤"),
    (">", r"(?:gr\w{0,3}t\w{0,3}r|bigger|larger|more|higher|deeper|longer|heavier|wider)\s+th[ae]n"
          r"|above|over|exceed(?:s|ing)?|beyond|>"),
    ("<", r"(?:les+|lower|smaller|shallower|fewer|shorter|lighter|narrower)\s+th[ae]n"
          r"|below|under|beneath|<"),
    ("==", r"equal\s+to|equals|exactly|="),
)
_PREFIX_COMPARISON = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(
        f"(?P<op{index}>{pattern})" for index, (_, pattern) in enumerate(_COMPARISON_WORDS)
    ) + rf")\s*(?:to\s+)?(?P<value>{_NUMBER})",
    re.IGNORECASE,
)
_RANGE_COMPARISON = re.compile(
    rf"(?<![a-z0-9])(?:between|from)\s+(?P<low>{_NUMBER})\s*(?:and|to|-)\s*(?P<high>{_NUMBER})",
    re.IGNORECASE,
)
_POSTFIX_COMPARISON = re.compile(
    rf"(?P<value>{_NUMBER})\s*(?:\w+\s+)?(?:"
    r"(?P<ge>\+|or\s+(?:more|greater|higher|above|deeper|over)|and\s+(?:above|over|up|more))"
    r"|(?P<le>or\s+(?:less|lower|below|fewer|shallower|under)|and\s+(?:below|under|less)))(?![a-z])",
    re.IGNORECASE,
)
_UNIT_WORDS = {"ft", "feet", "foot", "m", "meter", "meters", "metre", "metres", "in", "inch", "inches", "psi", "ppg"}


def _parse_number(text):
    """Parse '10,000', '10000.5', or '10k' into a float."""
    text = text.strip().casefold()
    multiplier = 1000 if text.endswith("k") else 1
    return float(text.rstrip("k").strip().replace(",", "")) * multiplier


def _numeric_filters(query, rows):
    """Find every numeric condition in the query and the column each one refers to.

    Returns (filters, unresolved). filters is a list of (field, operator,
    value); unresolved describes a comparison whose column couldn't be
    identified, so the caller can say so instead of silently returning
    nothing or applying a guessed column.
    """
    found = []
    for match in _RANGE_COMPARISON.finditer(query):
        low, high = sorted((_parse_number(match.group("low")), _parse_number(match.group("high"))))
        found.append((match.start(), match.end(), "between", (low, high)))
    for match in _PREFIX_COMPARISON.finditer(query):
        index = next(i for i in range(len(_COMPARISON_WORDS)) if match.group(f"op{i}"))
        found.append((match.start(), match.end(), _COMPARISON_WORDS[index][0], _parse_number(match.group("value"))))
    for match in _POSTFIX_COMPARISON.finditer(query):
        operator = ">=" if match.group("ge") else "<="
        found.append((match.start(), match.end(), operator, _parse_number(match.group("value"))))
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    comparisons = []
    for item in found:
        if comparisons and item[0] < comparisons[-1][1]:
            continue
        comparisons.append(item)
    if not comparisons:
        return [], None

    # Only columns that actually hold numbers can satisfy "> 7600"; otherwise a
    # word like "packers" fuzzy-matches the text column "Packer" (the row
    # names) and the comparison silently matches nothing.
    field_names = set()
    for row in rows:
        record = json.loads(row["record_json"])
        if record.get("record_type") != "table_row":
            continue
        data = record.get("data", {})
        numeric_keys = {
            key for key, value in data.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        field_names.update(numeric_keys)
        field_names.update(
            header for header in record.get("raw_values", {})
            if header and normalize_field(header) in numeric_keys
        )

    filters = []
    previous_end = 0
    for start, end, operator, value in comparisons:
        field = (
            _resolve_field(query[previous_end:start], field_names)
            or _resolve_field(query[end:], field_names, from_start=True)
        )
        if field is None and re.search(
            r"deep|shallow|depth", query[previous_end:end], re.IGNORECASE
        ):
            # "deeper than 5000" / "depth over 5000" names no column. Measured
            # depth of the top is the conventional reading; the answer states
            # the column used, so a different intent is visible to the user.
            depth_fields = sorted(
                {normalize_field(name) for name in field_names if normalize_field(name)},
                key=lambda name: (not name.startswith("md"), "top" not in name, name),
            )
            field = next((name for name in depth_fields if "top" in name or "depth" in name), None)
        if field is None:
            numeric_columns = sorted({
                normalize_field(name) for name in field_names
                if normalize_field(name) and re.search(r"md|tvd|depth|top|base|size|length|volume|pressure|weight", normalize_field(name))
            })
            return [], {
                "text": query[start:end].strip(),
                "available_fields": numeric_columns or sorted(filter(None, map(normalize_field, field_names))),
            }
        filters.append((field, operator, value))
        previous_end = end
    return filters, None


def _resolve_field(text, field_names, from_start=False):
    """Map words in the query to one of this table's actual column names.

    Tries, in order: an exact alias match ("mdtop", "md top", "top md" all
    resolve to md_top_ft), a word that belongs to exactly one column ("base"
    -> md_base_ft when that's the only base column), then a typo-tolerant
    match ("mdtpo"). Nearest words to the comparison win.
    """
    if not field_names:
        return None
    words = [
        word for word in re.findall(r"[a-z0-9]+", text.casefold())
        if not word.isdigit() and word not in _UNIT_WORDS
    ]
    if not words:
        return None
    alias_to_field = {}
    for name in field_names:
        for alias in _field_aliases(name):
            alias_to_field.setdefault(alias, name)

    grams = []
    positions = range(len(words)) if from_start else range(len(words), 0, -1)
    for position in positions:
        for size in (3, 2, 1):
            start, stop = (position, position + size) if from_start else (position - size, position)
            if start < 0 or stop > len(words):
                continue
            gram = words[start:stop]
            if all(word in STOP_WORDS for word in gram):
                continue
            grams.append(gram)
    if from_start:
        grams = grams[:9]

    for gram in grams:
        for candidate in (normalize_field(" ".join(gram)), "".join(gram), "_".join(gram)):
            if candidate and candidate in alias_to_field:
                return candidate

    for gram in grams:
        if len(gram) != 1 or gram[0] in STOP_WORDS or len(gram[0]) < 3:
            continue
        owners = {
            alias_to_field[alias] for alias in alias_to_field
            if gram[0] in alias.split("_")
        }
        owners = {normalize_field(owner) for owner in owners}
        if len(owners) == 1:
            return owners.pop()

    best_ratio, best_alias = 0.0, None
    compact_aliases = {
        alias.replace("_", ""): alias for alias in alias_to_field if len(alias.replace("_", "")) >= 4
    }
    for gram in grams:
        compact = "".join(gram)
        if len(compact) < 4:
            continue
        for compact_alias, alias in compact_aliases.items():
            ratio = difflib.SequenceMatcher(None, compact, compact_alias).ratio()
            if ratio > best_ratio:
                best_ratio, best_alias = ratio, alias
    return best_alias if best_ratio >= 0.85 else None


def _word_matches(term, words):
    """Exact or typo-tolerant match of one query word against a set of words."""
    if term in words:
        return True
    if len(term) < 5:
        return False
    return any(
        len(word) >= 5 and difflib.SequenceMatcher(None, term, word).ratio() >= 0.85
        for word in words
    )


def _record_field_value(record, field):
    """Read a normalized field from parsed data or original source table headers."""
    for key, value in record.get("data", {}).items():
        if field in _field_aliases(key):
            return value
    for key, value in record.get("raw_values", {}).items():
        if field in _field_aliases(key):
            return value
    return None


def _field_aliases(name):
    """Return normalized names, including common units attached to table headers."""
    field = normalize_field(name)
    aliases = {field} if field else set()
    for suffix in ("_ft", "_feet", "_in", "_inch", "_inches", "_psi", "_ppg", "_mm", "_m"):
        if field and field.endswith(suffix):
            aliases.add(field[:-len(suffix)])
    aliases.update(alias.replace("_", "") for alias in tuple(aliases))
    return aliases


def _entity_terms(query, requested_section, rows):
    """Keep subject words for matching while removing fields, section labels, and operators."""
    terms = _query_terms(query)
    terms.difference_update(_matched_field_terms(query, rows))
    if requested_section:
        section_words = set(re.findall(r"[a-z0-9]+", requested_section.casefold()))
        terms.difference_update(section_words)
        terms.difference_update(_singularize(word) for word in section_words)
    terms = {term for term in terms if not term.isdigit()}
    return terms


def _matched_field_terms(query, rows):
    """Identify actual indexed field names included in a natural-language query."""
    matched = set()
    query_compact = "".join(re.findall(r"[a-z0-9]+", query.casefold()))
    fields = set()
    for row in rows:
        record = json.loads(row["record_json"])
        for key in record.get("data", {}):
            fields.update(_field_aliases(key))
        for header in record.get("raw_values", {}):
            fields.update(_field_aliases(header))
    for field in fields:
        field_words = set(re.findall(r"[a-z0-9]+", field.casefold()))
        field_phrase = " ".join(re.findall(r"[a-z0-9]+", field.replace("_", " ").casefold()))
        if field_words and (
            field_phrase in query.casefold()
            or field.replace("_", "") in query_compact
        ):
            matched.update(field_words)
    return matched


def _matches_numeric_filter(value, operator, threshold):
    """Check a numeric record field against a parsed comparison, skipping blanks."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        match = re.search(r"[-+]?(?:\d[\d,]*)(?:\.\d+)?", str(value or ""))
        if not match:
            return False
        number = float(match.group(0).replace(",", ""))
    if operator == "between":
        low, high = threshold
        return low <= number <= high
    return {
        ">": number > threshold,
        ">=": number >= threshold,
        "<": number < threshold,
        "<=": number <= threshold,
        "==": number == threshold,
    }[operator]


def _singularize(term):
    """Strip a simple plural ending so e.g. 'punches'/'casing punch' overlap.

    Stripping only a trailing "s" turns "punches" into "punche", which then
    never overlaps with the section's own word "punch" - silently breaking
    section resolution (and disambiguation against other sections sharing a
    word, like "Hole Casing Data") for any -ch/-sh/-x/-z plural, on any
    document, not just well-report ones.
    """
    if len(term) > 5 and term.endswith(("ches", "shes", "xes", "zes", "sses")):
        return term[:-2]
    if term.endswith("s") and len(term) > 4:
        return term[:-1]
    return term


def _query_terms(query):
    """Normalize query terms and simple plurals for lexical matching."""
    terms = set(re.findall(r"[a-z0-9]+", query.casefold())) - STOP_WORDS
    return {_singularize(term) for term in terms}


def _score(text, terms):
    """Score records by query-term overlap, favoring explicit field-name matches."""
    words = set(re.findall(r"[a-z0-9]+", text.casefold()))
    words |= {_singularize(word) for word in words}
    return sum(2 if term in words else 0 for term in terms)
