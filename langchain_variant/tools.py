"""LangChain @tool wrappers around your existing tool functions.

This replaces agent/common.py's TOOL_REGISTRY (hand-written OpenAI-style JSON
schemas) with LangChain's @tool decorator, which generates the same kind of
schema automatically from each function's type hints and docstring.

Every tool here calls straight into tools/*.py - the exact same,
already-debugged functions agent/__init__.py calls, unmodified except for
search_well_data's output trim below (see _trim_well_data_result).

search_knowledge briefly ran through retrieval.py's own LangChain retriever
composition (Chroma + BM25Retriever + EnsembleRetriever) instead, for a
"fully LangChain end to end" version. Testing on 2026-11-23 found that
composition's fusion of vector + BM25 results could surface a noisier,
multi-line chunk in place of the clean single-line block your production
rag/knowledge_search.py reliably finds for the same query (e.g. a chunk
bundling several OCR lines together, versus the clean "Well Name:
30/17b-A30 (27)" your real system finds) - retrieval.py has no dedup step
to prefer the clean version, unlike knowledge_search.py's fix for the exact
same class of problem earlier this session. Rather than keep tuning
EnsembleRetriever's fusion to match an already-correct pipeline, this now
calls that proven pipeline directly. retrieval.py is kept in the repo as
the "what would this look like in native LangChain retrievers" reference -
just no longer the one actually answering questions.
"""

import logging
from typing import Optional

from langchain_core.tools import tool

from tools.calculator import calculate as _calculate
from tools.weather import get_weather as _get_weather
from tools.well_extraction import extract_well_data as _extract_well_data
from tools.well_search import search_knowledge as _search_knowledge
from tools.well_search import search_well_data as _search_well_data

log = logging.getLogger("llama_chat.langchain_variant")


@tool
def calculate(a: float, b: float, operation: str) -> dict:
    """Perform a basic arithmetic operation on two numbers.

    operation must be one of: add, subtract, multiply, divide.
    """
    return _calculate(a, b, operation)


@tool
def get_weather(city: str) -> dict:
    """Get live current weather for a city."""
    result = _get_weather(city)
    log.info("[langchain] tool=get_weather arguments=%s result=%s", city, result)
    return result


def _trim_well_data_result(result):
    """Drop the raw document-manifest dump when there's no actual match.

    search_structured_data() falls back to listing every indexed document's
    full present_sections/missing_sections (hundreds of raw OCR'd heading
    strings per report) when it finds no matching record, as a hint for a
    human glancing at the UI. Handed to a small local model as tool output,
    that's just noise it can't use - in testing it caused the model to
    "summarize everything in front of it" instead of answering the actual
    question, or to overlook the one useful fact buried in the list. The
    hand-written agent never sends this field to the model at all - it only
    reads `found`/`matches` in agent/response.py's formatters, so dropping
    it here costs no real information, only removes clutter.
    """
    if isinstance(result, dict) and not result.get("found", True):
        result = {**result, "documents": "(omitted - no section list needed for a direct answer)"}
    return result


@tool
def search_well_data(
    query: str,
    source_document: Optional[str] = None,
    section: Optional[str] = None,
    all_documents: bool = False,
) -> dict:
    """Search exact structured records from well reports: counts, casing
    sizes, formation classifications, plug depths, and named section data.
    Returns found=false with no document list when nothing matches - in
    that case, call search_knowledge next instead of guessing from headings.
    """
    result = _trim_well_data_result(_search_well_data(query, source_document, section, all_documents))
    # Same tool=... status=... result=... shape as agent/executor.py's own
    # logging, so a server log line from this module is directly comparable
    # to one from the production agent instead of looking unrelated.
    log.info("[langchain] tool=search_well_data arguments=%s result=%s", query, result)
    return result


@tool
def search_knowledge(
    query: str,
    source_document: Optional[str] = None,
    max_results: int = 5,
    all_documents: bool = False,
) -> dict:
    """Search report text semantically for explanations, descriptions, and
    context. Returns source filenames, sections, and page numbers.
    """
    result = _search_knowledge(query, source_document, max_results, all_documents)
    log.info("[langchain] tool=search_knowledge arguments=%s result=%s", query, result)
    return result


@tool
def extract_well_data(source_document: Optional[str] = None) -> dict:
    """Extract the active upload, or a selected uploaded filename, into JSON."""
    return _extract_well_data(source_document)


ALL_TOOLS = [calculate, get_weather, search_well_data, search_knowledge, extract_well_data]
