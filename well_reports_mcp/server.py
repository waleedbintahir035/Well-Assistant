"""Read-only MCP server over the locally indexed well reports.

An AI app (Claude Desktop, Gemini CLI, your own agent...) connects to this and
gets evidence with page numbers; the AI app writes the answer. Nothing here
uploads, indexes, changes or deletes a report, and nothing leaves the machine.

Run:  python -m well_reports_mcp          (stdio, what MCP clients launch)
"""

import json

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from rag import knowledge_search, structured_store, well_data_search
from rag.overview import build_overview

from alerts import dispatch as alert_dispatch
from alerts.rules import scan_document

MAX_PASSAGE_CHARS = 1500
MAX_RESULTS = 10
MAX_TABLE_ROWS = 50

INSTRUCTIONS = (
    "Evidence tools for indexed oil and gas well reports. Call list_reports first to get the exact "
    "report names. Use search_report for questions about what a report says, get_table_rows for exact "
    "values, counts and filters on tables, data_quality_findings for impossible values. Answer only from "
    "what the tools return, quote the page number, and say the report does not state something when "
    "the evidence is not there. Do not guess values from memory."
)

mcp = MCPServer("well-reports", instructions=INSTRUCTIONS)


class ReportError(ToolError):
    """A problem the AI client can act on (unknown report, bad input); its text reaches the client."""


def _indexed_reports():
    return structured_store.list_documents()


def _resolve(report):
    """Map the caller's text onto exactly one indexed report name."""
    if not isinstance(report, str) or not report.strip():
        raise ReportError("report is required; call list_reports to see the names.")
    wanted = report.strip().casefold()
    names = [item["source_name"] for item in _indexed_reports()]
    exact = [name for name in names if name.casefold() == wanted]
    if exact:
        return exact[0]
    partial = [name for name in names if wanted in name.casefold()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise ReportError(f"'{report}' matches several reports: {', '.join(partial)}. Use the full name.")
    raise ReportError(f"No indexed report named '{report}'. Available: {', '.join(names) or 'none indexed yet'}.")


def _clip(text, limit=MAX_PASSAGE_CHARS):
    text = text or ""
    return text if len(text) <= limit else text[:limit].rstrip() + " ..."


@mcp.tool()
def list_reports() -> dict:
    """List the indexed well reports. Call this first: other tools need the exact report name."""
    return {"reports": [
        {
            "report": item["source_name"],
            "file_type": item.get("file_type"),
            "tables_detected": len(item["present_sections"]),
            "example_tables": item["present_sections"][:8],
            "searchable": bool(item.get("vector_indexed")),
        }
        for item in _indexed_reports()
    ]}


@mcp.tool()
def get_report_overview(report: str) -> dict:
    """Overview of one report: page count, key facts (well name, operator...), table sections with
    row counts, main headings and any data-quality warnings. Good for orientation before searching."""
    name = _resolve(report)
    overview = build_overview(name)
    if overview is None:
        raise ReportError(f"'{name}' is listed but could not be read; it may need re-indexing in the app.")
    keep = ("source_name", "pages", "tables", "scanned_pages", "facts", "sections", "headings", "anomalies")
    return {key: overview[key] for key in keep if key in overview}


@mcp.tool()
def search_report(report: str, query: str, max_results: int = 5) -> dict:
    """Find the passages of one report that best match a question, with page numbers. Use for what the
    report says (descriptions, procedures, events, narrative). For exact table values or counts use
    get_table_rows. If nothing relevant comes back, the report probably does not state it."""
    name = _resolve(report)
    if not isinstance(query, str) or not query.strip():
        raise ReportError("query must be a non-empty question or phrase.")
    limit = max(1, min(int(max_results), MAX_RESULTS))
    result = knowledge_search.search_knowledge(query, source_document=name, max_results=limit, ingest=False)
    passages = [
        {
            "report": item.get("source_document"),
            "page": item.get("page_number"),
            "section": item.get("section"),
            "text": _clip(item.get("text")),
            "relevance": round(item["rerank_score"], 2) if item.get("rerank_score") is not None else None,
        }
        for item in result["matches"]
    ]
    scores = [item["relevance"] for item in passages if item["relevance"] is not None]
    best = max(scores) if scores else None
    # Cross-encoder scores: above 0 is a clear match, below about -4 is usually unrelated.
    match_strength = None if best is None else "strong" if best >= 0 else "moderate" if best >= -4 else "weak"
    note = "Relevance is a ranking score (higher is better), not a probability. Cite the page number."
    if match_strength == "weak":
        note += (" The best match is weak: these passages probably do not answer the question. "
                 "If so, say the report does not state it instead of guessing.")
    return {
        "report": name,
        "query": query,
        "passages": passages,
        "found": bool(passages),
        "match_strength": match_strength,
        "note": note,
    }


def _row(record):
    data = record.get("data") or {}
    return {
        "section": record.get("section"),
        "page": record.get("page_number"),
        "row": record.get("record_name"),
        "values": data if data else record.get("raw_values"),
    }


@mcp.tool()
def get_table_rows(report: str, query: str, section: str | None = None, limit: int = 25) -> dict:
    """Exact rows from the report's tables (casing, formations, perforations...), with counts and numeric
    filters done in code, e.g. 'how many casing strings have MD top greater than 5000'. Use this, not
    search_report, whenever an exact number, a count or a list of table entries is needed. Optionally
    restrict to one table with 'section'."""
    name = _resolve(report)
    if not isinstance(query, str) or not query.strip():
        raise ReportError("query must be a non-empty question or phrase.")
    limit = max(1, min(int(limit), MAX_TABLE_ROWS))
    result = well_data_search.search_structured_data(query, source_document=name, section=section, limit=limit)
    out = {
        "report": name,
        "table": result.get("resolved_section"),
        "rows_in_table": result.get("section_total"),
        "count": result.get("count"),
        "filters_applied": result.get("filters"),
        "rows": [_row(record) for record in result.get("matches", [])],
        "found": bool(result.get("found")),
    }
    if not out["table"] and out["rows"]:
        tables = sorted({row["section"] for row in out["rows"] if row["section"]})
        out["note"] = (
            "No single table was identified, so rows come from several tables: " + ", ".join(tables)
            + ". Repeat the call with section=<one of these> for an exact count or list."
        )
    # Rows that break a hard rule (a base shallower than its top...) are flagged to the AI, and the team is
    # alerted once per bad row on Slack/GitHub when those are configured.
    problems = alert_dispatch.check_shown_records(name, result.get("matches", []))
    if problems:
        out["data_quality_warnings"] = [
            {key: item.get(key) for key in ("message", "section", "page_number", "record_name")}
            for item in problems[:20]
        ]
    if result.get("unresolved_comparison"):
        out["needs_clarification"] = result["unresolved_comparison"]
    if not out["rows"]:
        out["available_tables"] = [
            doc.get("present_sections") for doc in result.get("documents", [])
        ]
    return out


@mcp.tool()
def data_quality_findings(report: str) -> dict:
    """Values in the report's tables that cannot be right (a base depth shallower than its top, negative
    footage...). Each finding says where it is. It may be a mistake in the report or a misread table,
    so check the cited page before relying on it."""
    name = _resolve(report)
    findings = scan_document(name)
    return {
        "report": name,
        "count": len(findings),
        "findings": [
            {key: item.get(key) for key in ("message", "section", "page_number", "record_name")}
            for item in findings[:100]
        ],
        "truncated": len(findings) > 100,
    }


@mcp.resource("report://{name}/overview")
def report_overview_resource(name: str) -> str:
    """The overview of one report as JSON text."""
    return json.dumps(get_report_overview(name), ensure_ascii=False, indent=2)


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
