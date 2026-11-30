"""Answer metadata for the UI: a confidence rating and an exportable table."""

# Cross-encoder (ms-marco MiniLM) logits: a passage that directly answers the
# question usually scores well above 5, an unrelated one is negative.
_STRONG_SCORE = 5.0
_WEAK_SCORE = 0.0


def _top_rerank_score(results):
    scores = [
        match["rerank_score"]
        for record in results
        if record.get("tool") == "search_knowledge" and record.get("status") == "completed"
        for payload in record.get("results", []) if isinstance(payload, dict)
        for match in payload.get("matches", [])
        if isinstance(match, dict) and isinstance(match.get("rerank_score"), (int, float))
    ]
    return max(scores) if scores else None


def _by_score(score, strong_reason, medium_reason):
    if score is None:
        return "medium", medium_reason
    if score >= _STRONG_SCORE:
        return "high", strong_reason
    if score >= _WEAK_SCORE:
        return "medium", medium_reason
    return "low", "The best matching passage was only weakly related to the question."


def assess_confidence(kind, check, results):
    """Rate an answer High/Medium/Low from how it was produced.

    kind says which answer path ran. Exact table results are computed in
    Python so they are High; passages shown or summarised depend on how well
    the best one matched; anything not backed by report evidence is Low.
    """
    if kind in ("structured", "extraction"):
        level, reason = "high", "Computed exactly from the report's extracted tables."
    elif kind == "no_evidence":
        level, reason = "low", "No matching text or table entry was found in the report."
    elif kind == "chat":
        level, reason = "low", "Not based on the report - no report text was used."
    elif kind == "lookup":
        level, reason = _by_score(
            _top_rerank_score(results),
            "Quoted directly from a page that closely matches the question.",
            "Quoted from a page that partly matches the question.",
        )
    elif kind == "smart_matches":
        level, reason = _by_score(
            _top_rerank_score(results),
            "Shows report passages that closely match the question.",
            "Shows report passages that partly match the question.",
        )
    elif kind == "llm":
        level, reason = _by_score(
            _top_rerank_score(results),
            "Written by the model from passages that closely match the question.",
            "Written by the model from passages that partly match the question.",
        )
    else:
        level, reason = "medium", "Based on tool results."
    if check and not check.get("passed", True):
        level, reason = "low", "The answer could not be fully verified against the report."
    return {"level": level, "reason": reason}


def build_table(results):
    """Rows behind a structured (count/filter/list) answer, for CSV/Excel export."""
    for record in results:
        if record.get("tool") != "search_well_data" or record.get("status") != "completed":
            continue
        for payload in record.get("results", []):
            if not isinstance(payload, dict):
                continue
            matches = [m for m in payload.get("matches", []) if isinstance(m, dict)]
            if not matches or not payload.get("resolved_section"):
                continue
            columns = []
            for match in matches:
                for key in (match.get("raw_values") or match.get("data") or {}):
                    if key and not str(key).startswith("column_") and key not in columns:
                        columns.append(key)
            if not columns:
                continue
            rows = []
            for match in matches:
                values = match.get("raw_values") or match.get("data") or {}
                rows.append(
                    [values.get(column, "") for column in columns]
                    + [match.get("source_document", ""), match.get("page_number") or ""]
                )
            return {
                "title": payload["resolved_section"],
                "columns": columns + ["Report", "Page"],
                "rows": rows,
            }
    return None


_METHODS = {
    "structured": "Exact lookup in the report's extracted tables - counted and filtered in code, no model guessing.",
    "extraction": "Extracted all structured data from the report.",
    "lookup": "Searched the report and quoted the best matching line directly.",
    "smart_matches": "Searched the report and showed the best matching passages as written.",
    "llm": "Searched the report, then the language model wrote the answer from the top passages.",
    "chat": "No report search was needed for this message.",
    "no_evidence": "Searched the report but found nothing relevant.",
    "tool": "Ran the requested tools.",
}
_TOOL_LABELS = {
    "search_well_data": "Table search", "search_knowledge": "Passage search",
    "extract_well_data": "Data extraction", "calculator": "Calculator", "get_weather": "Weather",
}


def build_trace(results, answer_kind):
    """What the answer was built from, for the 'Show how I got this' panel."""
    from .response import _describe_filters

    trace = {
        "method": _METHODS.get(answer_kind, _METHODS["tool"]),
        "tools": [],
        "passages": [],
    }
    for record in results:
        label = _TOOL_LABELS.get(record.get("tool"), record.get("tool"))
        if label and label not in trace["tools"] and record.get("status") == "completed":
            trace["tools"].append(label)
        for payload in record.get("results", []):
            if not isinstance(payload, dict):
                continue
            if record.get("tool") == "search_well_data" and payload.get("resolved_section"):
                trace["table"] = {
                    "section": payload["resolved_section"],
                    "total_rows": payload.get("section_total"),
                    "matched_rows": payload.get("count") if payload.get("count") is not None
                    else len(payload.get("matches", [])),
                    "filters": _describe_filters(payload) or None,
                }
            if record.get("tool") == "search_knowledge":
                for match in payload.get("matches", []):
                    if isinstance(match, dict) and match.get("text"):
                        trace["passages"].append({
                            "document": match.get("source_document"),
                            "page": match.get("page_number"),
                            "section": match.get("section"),
                            "score": round(match["rerank_score"], 1)
                            if isinstance(match.get("rerank_score"), (int, float)) else None,
                            "snippet": " ".join(match["text"].split())[:260],
                        })
    trace["passages"] = trace["passages"][:5]
    return trace


def _clean_section_title(value):
    import re
    text = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", (value or "").strip())
    return text if re.fullmatch(r"[A-Za-z][A-Za-z ,&/\-]{5,55}", text) and text.lower() != "unclassified" else None


def build_followups(user_request, results, overview, limit=3):
    verified_headings = {h.casefold() for h in (overview or {}).get("headings", [])}
    """Up to three next questions, chosen from the answer's own context.

    Deterministic on purpose: a model-written suggestion costs another slow
    call on this CPU and could propose something the report can't answer.
    """
    asked = {" ".join(user_request.casefold().split())}
    candidates = []
    stats = (overview or {}).get("section_stats", [])
    table = next((
        payload for record in results
        if record.get("tool") == "search_well_data" and record.get("status") == "completed"
        for payload in record.get("results", [])
        if isinstance(payload, dict) and payload.get("resolved_section") and payload.get("matches")
    ), None)
    if table:
        section = table["resolved_section"]
        median = next((s["median_md_top"] for s in stats if s["section"] == section), None)
        if table.get("filters"):
            candidates.append(f"List all {section} entries")
        elif median:
            candidates.append(f"How many {section} entries have MD top greater than {int(median)}?")
        other = next((s["section"] for s in stats if s["section"] != section), None)
        if other:
            candidates.append(f"How many {other} entries are there?")
    else:
        for record in results:
            if record.get("tool") != "search_knowledge":
                continue
            for payload in record.get("results", []):
                for match in (payload.get("matches", []) if isinstance(payload, dict) else [])[:2]:
                    title = _clean_section_title(match.get("section"))
                    # Only a heading the overview verified as a clean, real title;
                    # OCR fragments like "Section A General Data and Section C
                    # summarised" produce questions with no real answer.
                    if title and title.casefold() in verified_headings:
                        candidates.append(f"What else does the report say about {title}?")
    candidates.extend((overview or {}).get("starter_questions", []))
    followups = []
    for question in candidates:
        key = " ".join(question.casefold().split())
        if key in asked:
            continue
        asked.add(key)
        followups.append(question)
        if len(followups) >= limit:
            break
    return followups
