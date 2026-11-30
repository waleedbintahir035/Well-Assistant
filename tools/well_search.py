"""Tool definitions and adapters for exact and semantic well-report search."""

from pathlib import Path

from rag.knowledge_search import search_knowledge as _search_knowledge
from rag.indexer import ingest_document
from rag.settings import DOCUMENTS_DIR, STRUCTURED_DB_PATH
from rag.structured_store import (
    DOCUMENT_PARSER_VERSION, get_active_document, list_documents,
)
from rag.well_data_search import search_structured_data


SEARCH_WELL_DATA_TOOL = {
    "type": "function",
    "function": {
        "name": "search_well_data",
        "description": (
            "Search exact structured records from well reports for counts, casing sizes, "
            "formation classifications, plug depths, and named section data."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The exact value, record, or count requested."},
                "source_document": {"type": "string", "description": "Optional report filename to limit the search."},
                "section": {"type": "string", "description": "Optional original report section name."},
                "all_documents": {"type": "boolean", "description": "Search every indexed report instead of the active uploaded report."},
            },
            "required": ["query"],
        },
    },
}

SEARCH_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "Search report text semantically for explanations, descriptions, and context; "
            "returns source filenames, sections, and page numbers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The meaning or explanation to find in well reports."},
                "source_document": {"type": "string", "description": "Optional report filename to limit the search."},
                "max_results": {"type": "integer", "description": "Maximum passages to return, from 1 to 10."},
                "all_documents": {"type": "boolean", "description": "Search every indexed report instead of the active uploaded report."},
            },
            "required": ["query"],
        },
    },
}


def search_well_data(query, source_document=None, section=None, all_documents=False):
    """Search indexed rows, lazily indexing only the selected report if needed."""
    outcomes = []
    if not all_documents:
        active_document = get_active_document()
        if not source_document:
            source_document = active_document

        requested_path = DOCUMENTS_DIR / Path(source_document or "").name
        active_path = DOCUMENTS_DIR / Path(active_document or "").name
        selected_path = requested_path if requested_path.is_file() else active_path
        if selected_path.is_file():
            manifests = list_documents()
            current = any(
                item.get("source_name") == selected_path.name
                and item.get("parser_version", 0) >= DOCUMENT_PARSER_VERSION
                for item in manifests
            )
            if not current:
                try:
                    outcomes.append(ingest_document(selected_path, structured_only=True))
                except Exception as error:
                    outcomes.append({
                        "status": "failed",
                        "source_document": selected_path.name,
                        "error": str(error),
                    })
    result = search_structured_data(query, source_document, section)
    result["indexing_errors"] = [item for item in outcomes if item["status"] == "failed"]
    return result


def search_knowledge(query, source_document=None, max_results=5, all_documents=False):
    """Search the active upload by default, or every report when explicitly requested."""
    if not source_document and not all_documents:
        source_document = get_active_document()
    return _search_knowledge(
        query, source_document, max_results, all_documents=all_documents,
    )
