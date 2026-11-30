"""Format final answers and check whether the planned work was completed."""
import json
import logging
import re

from .common import _decode_json, _message_content
from .config import CHECK_PROMPT, CHECK_SCHEMA, EXPLANATORY_QUESTION_PATTERN

log = logging.getLogger("llama_chat.agent")


_DANGLING_ENDINGS = {
    "and", "or", "but", "the", "a", "an", "of", "in", "on", "to", "for",
    "with", "is", "are", "was", "were", "at", "by", "as", "that", "which",
}


def _ends_mid_sentence(text):
    """Detect a fragment cut off mid-clause, not a clean field value's ending."""
    stripped = text.rstrip()
    if stripped.endswith(","):
        return True
    words = re.findall(r"[A-Za-z']+", stripped)
    return bool(words) and words[-1].casefold() in _DANGLING_ENDINGS


def _trim_trailing_fragment(text):
    """Drop a dangling trailing sentence fragment left by a source page break.

    The report's own text occasionally gets OCR'd into a block right where a
    page/column boundary fell, not where the sentence actually ends (e.g.
    "...on 5\" drillpipe. A cement" — the next block continues "head and
    surface lines were made up..." on the following page). When an earlier
    sentence is already complete, keep only that and drop the short dangling
    remainder rather than show a visibly unfinished clause as the answer.
    """
    stripped = text.rstrip()
    if stripped[-1:] in ".!?":
        return stripped
    sentences = re.split(r"(?<=[.!?])\s+", stripped)
    if len(sentences) > 1 and len(sentences[-1].split()) <= 4:
        return " ".join(sentences[:-1]).rstrip()
    return stripped


_QUESTION_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "did",
    "do", "does", "for", "from", "has", "have", "how", "i", "in", "is", "it",
    "me", "of", "on", "or", "please", "tell", "the", "this", "to", "was",
    "were", "what", "when", "where", "which", "who", "why", "will", "with",
    "would", "you", "your",
}


def _normalized_terms(text):
    return {
        word for word in re.findall(r"[a-z0-9]+", text.casefold())
        if word not in _QUESTION_STOPWORDS
    }


def _is_query_echo(text, user_request):
    """Detect a retrieved fragment that only repeats the question's own words.

    A table's label cell (e.g. "Well Name") can score as a short, clean,
    single-line match for "what is the well name?" even though it carries no
    actual value — it is the column header the real value sits next to, not
    an answer. If every meaningful word in the candidate already appears in
    the question itself, it adds no information and should not be presented
    as the answer.
    """
    candidate_terms = _normalized_terms(text)
    if not candidate_terms:
        return True
    return candidate_terms.issubset(_normalized_terms(user_request))


def _looks_like_compound_heading(text):
    """Detect a compound section/table title (e.g. "Total Depth & KOP's").

    This joins two short topic phrases with "&"/"and", so it is not a pure
    echo of the question's own words (_is_query_echo won't catch it) — but
    it is still just a heading introducing a table or sub-section, not a
    value. A genuine short answer (a name, a rig, an operator) never needs
    "&"/"and" to join two different topics, and almost always carries a
    digit or a colon; a bare topic-joining title carries neither.
    """
    if ":" in text or re.search(r"\d", text):
        return False
    return bool(re.search(r"\s(?:&|and)\s", text, re.IGNORECASE))


_FIELD_SPLIT_PATTERN = re.compile(r"\s*(?:,|/|&|\band\b)\s*", re.IGNORECASE)
_LEADING_QUESTION_PATTERN = re.compile(
    r"^(?:what|where|who|when|which|how)\s+(?:is|are|was|were)\s+(?:the\s+)?(?:well'?s\s+)?",
    re.IGNORECASE,
)


def _split_requested_fields(user_request):
    """Split "latitude and longitude" style questions into separate fields.

    A single retrieved line only ever states one fact, so a question asking
    for two distinct fields at once needs two separate matches, not one.
    Returns an empty list for anything that isn't clearly a multi-field ask.
    """
    text = re.sub(r"[?.!]", "", user_request).strip()
    text = _LEADING_QUESTION_PATTERN.sub("", text)
    parts = [part.strip() for part in _FIELD_SPLIT_PATTERN.split(text) if part.strip()]
    return parts if len(parts) > 1 else []


def _format_simple_lookup_answer(user_request, results):
    """Answer a short field-style match directly, skipping the LLM entirely.

    A one-line retrieved fact (e.g. "Well Name: 30/17b-A30 (27)") needs no
    narrative synthesis. Asking the local model to phrase it only risks it
    hedging between several near-duplicate OCR'd matches instead of stating
    the value plainly, and a cross-encoder reranks by topical relevance, not
    by which match is the cleanest, so even the top match can be noisier than
    one further down. Only short, single-line candidates qualify; a long
    paragraph still needs the LLM to summarize, so this returns None (the
    caller falls through to the normal LLM path) for anything else, whenever
    more than one search_knowledge call ran, and whenever the question itself
    asks for an explanation/summary rather than a single fact — those always
    need real synthesis even when the top match happens to be short.
    """
    if EXPLANATORY_QUESTION_PATTERN.search(user_request):
        return None
    search_results = [
        record for record in results
        if record.get("tool") == "search_knowledge" and record.get("status") == "completed"
    ]
    if len(search_results) != 1:
        return None
    payloads = search_results[0].get("results", [])
    if len(payloads) != 1:
        return None
    matches = payloads[0].get("matches") or []
    candidates = [
        item for item in matches[:4]
        if isinstance(item, dict) and item.get("text")
        and len(item["text"].strip()) <= 150 and "\n" not in item["text"]
        # A fragment cut off mid-clause (e.g. ending in "and") is not a
        # standalone statement worth presenting on its own, but a clean
        # field value ending in a unit/number/code is fine as-is.
        and not _ends_mid_sentence(item["text"])
        # A bare label (e.g. "Well Name") can still pass every check above
        # yet carry no actual value — it just echoes the question's own
        # words back, so it is not a usable answer.
        and not _is_query_echo(item["text"], user_request)
        # A compound title (e.g. "Total Depth & KOP's") passes the echo
        # check too (it has extra words beyond the question), but it is
        # still just a heading, not a value.
        and not _looks_like_compound_heading(item["text"])
    ]
    if not candidates:
        return None
    # A compound question ("latitude and longitude") asks for more than one
    # fact, and each retrieved line only ever states one of them — so match
    # each requested field to its own candidate instead of picking a single
    # "top" line that can only ever answer half the question.
    fields = _split_requested_fields(user_request)
    if fields:
        matched, used = [], set()
        for field in fields:
            field_terms = _normalized_terms(field)
            if not field_terms:
                continue
            for index, item in enumerate(candidates):
                if index in used:
                    continue
                if field_terms & _normalized_terms(item["text"]):
                    matched.append(item)
                    used.add(index)
                    break
        if len(matched) >= 2:
            lines = []
            for item in matched:
                text = _trim_trailing_fragment(item["text"].strip())
                source = item.get("source_document") or "the report"
                page = item.get("page_number")
                citation = source + (f", p. {page}" if isinstance(page, int) and page >= 1 else "")
                lines.append(f"{text} ({citation})")
            return "\n".join(lines)
    # The reranker scores topical relevance, which can still rank a related
    # but different field (e.g. "...rotary table at MSL: 118 ft", about the
    # wellhead datum) above the one actually asked for (e.g. "Rotary Table
    # Elevation 195ft above MSL", which names every word in the question).
    # Prefer whichever candidate's own words cover the most of the
    # question's words, and only use the reranker's order to break ties.
    query_terms = _normalized_terms(user_request)
    def _coverage(item):
        if not query_terms:
            return 0
        return len(_normalized_terms(item["text"]) & query_terms) / len(query_terms)
    best_coverage = max((_coverage(item) for item in candidates), default=0)
    top_tier = [item for item in candidates if _coverage(item) == best_coverage]
    # Among equally-covering candidates, prefer a clean "Label: Value" line
    # over a noisier same-fact match (e.g. one missing its colon from an
    # OCR artifact).
    top = next((item for item in top_tier if ":" in item["text"]), top_tier[0])
    text = _trim_trailing_fragment(top["text"].strip())
    source = top.get("source_document") or "the report"
    page = top.get("page_number")
    citation = source + (f", p. {page}" if isinstance(page, int) and page >= 1 else "")
    return f"{text} ({citation})"


def _format_search_matches_answer(user_request, results, limit=3):
    """Present retrieved passages directly, with no LLM synthesis.

    Smart Search mode never calls the model to write the final answer, so
    once none of the earlier deterministic shortcuts apply, this is the
    fallback: show the best matching passages and their citations exactly
    as retrieved, instead of a model's rephrasing of them.
    """
    lines = []
    for record in results:
        if record.get("tool") not in {"search_well_data", "search_knowledge"}:
            continue
        if record.get("status") != "completed":
            continue
        for payload in record.get("results", []):
            if not isinstance(payload, dict):
                continue
            for item in payload.get("matches", []):
                if not isinstance(item, dict):
                    continue
                source = item.get("source_document") or "the report"
                page = item.get("page_number")
                citation = source + (f", p. {page}" if isinstance(page, int) and page >= 1 else "")
                text = item.get("text")
                if text:
                    # A bare label match (e.g. "Well Name") echoing the
                    # question's own words carries no real content, so skip
                    # it rather than present it as if it were the answer.
                    if _is_query_echo(text, user_request):
                        continue
                    # Likewise, a compound section title (e.g. "Total Depth
                    # & KOP's") is still just a heading, not a value.
                    if _looks_like_compound_heading(text):
                        continue
                    lines.append(f"- {_trim_trailing_fragment(text.strip())} ({citation})")
                    continue
                fields = item.get("data") or item.get("raw_values") or {}
                if fields:
                    detail = ", ".join(f"{key.replace('_', ' ')}: {value}" for key, value in fields.items())
                    label = item.get("record_name") or item.get("section", "Record")
                    lines.append(f"- {label}: {detail} ({citation})")
                if len(lines) >= limit:
                    break
    if not lines:
        return "I couldn't find matching information in the indexed reports."
    return "\n".join(lines[:limit])


def _format_well_data_answer(user_request, results):
    """Turn exact SQLite results into a concise cited answer without another LLM call."""
    records = [
        result
        for call in results
        if call.get("tool") == "search_well_data" and call.get("status") == "completed"
        for result in call.get("results", [])
    ]
    if not records:
        return None
    sections = []
    for result in records:
        if result.get("indexing_errors"):
            failed = ", ".join(
                item.get("source_document", "a report")
                for item in result["indexing_errors"]
            )
            return f"I couldn't check every report because indexing failed for: {failed}."
        if re.search(r"\bjson\b", user_request, re.IGNORECASE):
            records_by_document = {}
            for item in result.get("matches", []):
                source = item.get("source_document", "unknown report")
                record = {
                    key: item.get(key)
                    for key in (
                        "source_document", "page_number", "section", "record_name", "data",
                        "raw_values", "needs_review", "review_reason",
                    )
                    if item.get(key) is not None
                }
                records_by_document.setdefault(source, []).append(record)
            sections.append(json.dumps({
                "query": result.get("query"),
                "count": result.get("count"),
                "count_by_document": result.get("count_by_document"),
                "records_by_document": records_by_document,
                "found": result.get("found", False),
            }, ensure_ascii=False, indent=2))
            continue
        if result.get("unresolved_comparison"):
            unresolved = result["unresolved_comparison"]
            table = f" in the {result['resolved_section']} table" if result.get("resolved_section") else ""
            columns = ", ".join(name.replace("_", " ") for name in unresolved.get("available_fields", []))
            sections.append(
                f"I couldn't tell which column \"{unresolved.get('text', 'that comparison')}\" "
                f"refers to{table}."
                + (f" Available columns: {columns}." if columns else "")
                + " Please name the column, for example \"MD Top greater than 10000\"."
            )
            continue
        condition = _describe_filters(result)
        label = result.get("resolved_section")
        if result.get("count") is not None:
            count = result["count"]
            sources = result.get("count_by_document") or {}
            if not sources:
                for item in result.get("matches", []):
                    source = item.get("source_document")
                    if source:
                        sources[source] = sources.get(source, 0) + 1
            if count == 0:
                if label and result.get("section_total"):
                    sections.append(
                        f"None of the {result['section_total']} {label} entries"
                        f"{' have ' + condition if condition else ' match'}."
                    )
                else:
                    sections.append("I found no matching records in the indexed reports.")
            elif label and not re.search(
                r"\b(applied|performed|removed|remove cement)\b", result.get("query", ""), re.IGNORECASE
            ):
                pages = sorted({item["page_number"] for item in result.get("matches", []) if item.get("page_number")})
                where = ", ".join(sources) if sources else "the report"
                page_text = f", p. {', '.join(map(str, pages))}" if pages else ""
                sections.append(
                    f"{count} {label} entr{'y' if count == 1 else 'ies'}"
                    f"{' ' + ('has' if count == 1 else 'have') + ' ' + condition if condition else ''}"
                    f" ({where}{page_text}):"
                )
                sections.extend(_format_record_lines(result.get("matches", [])[:50]))
            else:
                pages_by_source = {}
                for item in result.get("matches", []):
                    if item.get("source_document") and item.get("page_number"):
                        pages_by_source.setdefault(item["source_document"], set()).add(item["page_number"])
                source_details = []
                for source, source_count in sources.items():
                    pages = pages_by_source.get(source, set())
                    page_text = f" (pp. {', '.join(map(str, sorted(pages)))})" if pages else ""
                    source_details.append(f"{source_count} in {source}{page_text}")
                breakdown = "; ".join(source_details)
                sections.append(
                    f"The reports record {count} matching entr{'y' if count == 1 else 'ies'}"
                    f"{': ' + breakdown if breakdown else ''}."
                )
                if count <= 50:
                    sections.extend(_format_record_lines(result.get("matches", [])))
            continue
        matches = result.get("matches", [])
        if not matches:
            sections.append("I couldn't find matching information in the indexed reports.")
            continue
        if label:
            sections.append(
                f"{len(matches)} {label} entr{'y' if len(matches) == 1 else 'ies'}"
                f"{' ' + ('has' if len(matches) == 1 else 'have') + ' ' + condition if condition else ''}:"
            )
        sections.append("\n".join(_format_record_lines(matches)))
    return "\n".join(sections)


_OPERATOR_WORDS = {
    ">": "greater than", ">=": "at least", "<": "less than", "<=": "at most", "==": "equal to",
}


def _format_number(value):
    """10000.0 -> '10,000'; 12.5 -> '12.5'."""
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,}"


def _describe_filters(result):
    """Plain-English description of the numeric conditions that were applied."""
    from rag.well_data_search import _field_aliases

    parts = []
    for item in result.get("filters") or []:
        field = item.get("field")
        column = field.replace("_", " ") if field else "value"
        for match in result.get("matches", [])[:1]:
            for header in (match.get("raw_values") or {}):
                if header and field in _field_aliases(header):
                    column = header
                    break
        value = item.get("value")
        if item.get("operator") == "between":
            low, high = value
            parts.append(f"{column} between {_format_number(low)} and {_format_number(high)}")
        else:
            parts.append(f"{column} {_OPERATOR_WORDS.get(item.get('operator'), item.get('operator'))} {_format_number(value)}")
    return " and ".join(parts)


def _format_record_lines(matches):
    """One cited bullet per record, using the report's own column headers."""
    lines = []
    for item in matches:
        fields = item.get("raw_values") or item.get("data") or {}
        label = item.get("record_name") or item.get("section", "Record")
        detail = ", ".join(
            f"{key}: {value}" for key, value in fields.items()
            if key and value not in (None, "", "-") and not str(key).startswith("column_")
            and str(value).strip() != str(label).strip()
        )
        citation = item.get("source_document", "unknown report")
        if item.get("page_number"):
            citation += f", p. {item['page_number']}"
        lines.append(f"- {label}: {detail} ({citation})")
    return lines


def _structured_answer_is_authoritative(results):
    """Whether exact table results should answer the question without the LLM.

    True when the structured search identified the report's table and either
    counted, filtered, or listed its rows - all computed exactly in Python - or
    couldn't identify a requested column (answered honestly, not guessed).
    Falls back to the older rule for counts over an unidentified table: a 0
    there may just mean the data lives in prose, so the LLM gets to use any
    text evidence instead.
    """
    structured = [
        item
        for record in results
        if record.get("tool") == "search_well_data" and record.get("status") == "completed"
        for item in record.get("results", [])
        if isinstance(item, dict)
    ]
    if not structured:
        return False
    for item in structured:
        if item.get("unresolved_comparison"):
            return True
        if item.get("resolved_section") and item.get("section_total", 0) > 0 and (
            item.get("count") is not None or item.get("filters") or (item.get("listing") and item.get("matches"))
        ):
            return True
    counted = [item for item in structured if item.get("count") is not None]
    if not counted:
        return False
    text_found = any(
        isinstance(item, dict) and item.get("found")
        for record in results
        if record.get("tool") == "search_knowledge" and record.get("status") == "completed"
        for item in record.get("results", [])
    )
    return not (all(item.get("count") == 0 for item in counted) and text_found)


def _format_extraction_answer(results):
    """Display extracted JSON directly and clearly report review warnings."""
    extraction = next((
        item for call in results if call.get("tool") == "extract_well_data"
        for item in call.get("results", []) if isinstance(item, dict)
    ), None)
    if not extraction:
        return "The report extraction did not return a result."
    if extraction.get("extracted_json"):
        message = f"```json\n{extraction['extracted_json']}\n```"
    elif extraction.get("download_filename"):
        message = (
            "Extracted the report as structured JSON: "
            f"{extraction.get('section_count', 0)} sections, "
            f"{extraction.get('table_count', 0)} tables, "
            f"{extraction.get('row_count', 0)} rows, and "
            f"{extraction.get('text_block_count', 0)} text blocks. "
            "Download the complete JSON file below."
        )
    else:
        return "The report extraction completed without producing JSON."
    warnings = extraction.get("warnings", [])
    if warnings:
        message += f"\n\nExtraction warnings ({len(warnings)}):"
        for warning in warnings[:8]:
            page = warning.get("page_number")
            citation = f" (page {page})" if page is not None else ""
            detail = str(warning.get("message", "Review extracted content."))
            if len(detail) > 220:
                detail = detail[:217].rstrip() + "..."
            message += f"\n- {detail}{citation}"
        if len(warnings) > 8:
            message += "\n- See the JSON warnings array for the remaining items."
    return message


def _format_tool_fallback(results, prefix="I couldn't format the final answer. Here are the tool results:"):
    """Build a readable answer if the model returns a JSON envelope by mistake."""
    lines = [prefix] if prefix else []
    for record in results:
        task = record.get("task", "Requested task")
        if record.get("status") != "completed":
            lines.append(f"- {task}: {record.get('error', 'could not be completed')}")
            continue
        for value in record.get("results", []):
            if record.get("tool") == "get_weather":
                lines.append(
                    f"- Weather in {value['city']}: {value['temperature']}°C, "
                    f"feels like {value.get('feelsLike', 'unknown')}°C, "
                    f"humidity {value.get('humidity', 'unknown')}%, "
                    f"precipitation {value.get('precipitation', 'unknown')}, "
                    f"wind {value.get('windSpeed', 'unknown')} km/h."
                )
            elif record.get("tool") == "calculate":
                condition = record.get("condition_result")
                if condition:
                    branch = "met" if condition["condition_met"] else "was not met"
                    lines.append(
                        f"- {condition['city']} was {condition['temperature']}°C. "
                        f"The condition ({condition['comparison']} "
                        f"{condition['threshold']}°C) {branch}, so "
                        f"{condition['selected_percent']}% of {value['a']} "
                        f"= {value['result']}."
                    )
                else:
                    lines.append(
                        f"- {value['a']} {value['operation']} {value['b']} "
                        f"= {value['result']}."
                    )
            else:
                lines.append(f"- {task}: completed.")
    return "\n".join(lines)

def _answer_content(response, results):
    'Extract a user-facing answer, including one wrapped in a JSON envelope.'
    content = _message_content(response).strip()
    decoder = json.JSONDecoder()
    for index, character in enumerate(content):
        if character != "{":
            continue
        try:
            envelope, _ = decoder.raw_decode(content[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(envelope, dict):
            for key in ("answer", "draft", "content"):
                value = envelope.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            log.warning("Model returned an answer envelope without readable text")
            return _format_tool_fallback(results)
    try:
        envelope = json.loads(content)
    except json.JSONDecodeError:
        return content or _format_tool_fallback(results)
    if isinstance(envelope, str):
        return envelope.strip() or _format_tool_fallback(results)
    log.warning("Model returned a JSON object instead of a final answer")
    return _format_tool_fallback(results)

def _is_grounded_search_answer(plan, results):
    """Check whether every planned tool succeeded and a search tool found matches.

    Skips the extra self-check/repair Ollama round trips: the answer is
    already synthesized from cited search_well_data/search_knowledge matches,
    so there is nothing left for a second model call to usefully catch.
    """
    if any(step["tool"] is not None and step.get("status") != "completed" for step in plan):
        return False
    if not any(step["tool"] in {"search_well_data", "search_knowledge"} for step in plan):
        return False
    return any(
        record.get("tool") in {"search_well_data", "search_knowledge"}
        and record.get("status") == "completed"
        and any(
            isinstance(item, dict) and item.get("found")
            for item in record.get("results", [])
        )
        for record in results
    )


_HEDGE_PHRASES = (
    "i don't have", "i do not have", "without accessing", "without the full report",
    "cannot provide the exact", "would need to", "i don't have access",
    "i do not have access", "without seeing the full",
)


def _answer_matches_evidence(answer, results):
    """Reject an answer that hedges, or cites a page the evidence never returned.

    _is_grounded_search_answer only checks that search_knowledge/
    search_well_data found *something*; it never checks the final answer
    actually used it. A small local model occasionally ignores good
    retrieved content anyway and either hedges ("I don't have access...") or
    cites a page number that was never in the matches at all — this catches
    both, so the repair pass still runs for those cases instead of letting a
    hallucinated or evasive answer through unchecked.
    """
    lowered = answer.casefold()
    if any(phrase in lowered for phrase in _HEDGE_PHRASES):
        return False
    evidence_pages = set()
    for record in results:
        if record.get("tool") not in {"search_well_data", "search_knowledge"}:
            continue
        if record.get("status") != "completed":
            continue
        for payload in record.get("results", []):
            if not isinstance(payload, dict):
                continue
            for item in payload.get("matches", []):
                if isinstance(item, dict) and isinstance(item.get("page_number"), int):
                    evidence_pages.add(item["page_number"])
    if not evidence_pages:
        # Nothing page-numbered was retrieved (e.g. a conversational reply,
        # or a count-only structured result) — no citation to require.
        return True
    cited_pages = {int(value) for value in re.findall(r"\bp(?:age|\.)?\s*(\d+)\b", lowered)}
    if not cited_pages:
        # FINAL_PROMPT asks for a page citation, but a model that skips one
        # on an otherwise accurate, non-hedging answer hasn't invented
        # anything - only a citation to a page the evidence never returned
        # is actual evidence of a problem. Treating a missing citation as
        # equally bad used to force a repair pass; now that repair is
        # skipped for grounded well-report answers (see run_agent), it only
        # left a confusing "could not verify" note under a correct answer.
        return True
    return cited_pages.issubset(evidence_pages)


def _check_completion(user_request, plan, results, answer, call_ollama):
    'Ask Ollama to check whether the request was completed and keep real tool failures.'
    response = call_ollama(
        [
            {"role": "system", "content": CHECK_PROMPT},
            {
                "role": "user",
                "content": json.dumps({
                    "request": user_request,
                    "plan": plan,
                    "tool_results": results,
                    "draft_answer": answer,
                }),
            },
        ],
        json_schema=CHECK_SCHEMA,
    )
    check = _decode_json(response, "self-check")
    if not isinstance(check, dict) or not isinstance(check.get("completed"), bool):
        raise ValueError("Ollama returned an invalid self-check response.")
    missing = check.get("missing", [])
    if not isinstance(missing, list) or not all(isinstance(item, str) for item in missing):
        raise ValueError("Ollama returned invalid self-check details.")
    plan_tasks = [step["task"].casefold() for step in plan]
    missing = [
        item for item in missing
        if any(
            word in task
            for task in plan_tasks
            for word in re.findall(r"[a-z0-9]+", item.casefold())
            if len(word) > 3
        )
    ]
    tool_failures = [step["task"] for step in plan if step["status"] == "failed"]
    for task in tool_failures:
        if task not in missing:
            missing.append(task)
    tools_completed = all(
        step["tool"] is None or step["status"] == "completed" for step in plan
    )
    passed = not missing and not tool_failures and (
        check["completed"] or (tools_completed and bool(answer.strip()))
    )
    return {"passed": passed, "missing": missing}
