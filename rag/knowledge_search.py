"""Search report passages using vector similarity and page-aware text matching."""

import re

from . import progress
from .document_cache import load_parsed_document
from .embeddings import embed_texts
from .indexer import ingest_document
from .reranker import rerank
from .settings import CHROMA_DIR, DOCUMENTS_DIR
from .structured_store import DOCUMENT_PARSER_VERSION, list_documents
from .vector_store import query_chunks


_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
    "have", "how", "i", "in", "include", "is", "it", "me", "of", "on", "or",
    "please", "report", "the", "their", "this", "to", "was", "were", "what",
    "when", "where", "which", "with", "would", "you",
}


_NUMBERED_HEADING_PATTERN = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+\S")


def _looks_like_bare_heading(text):
    """Detect heading-shaped text purely from its own shape, independent of
    whether it happens to match its own section label exactly.

    The report's detected section for a chunk (e.g. "6.2 Non Conformance
    Reports") often does not exactly match a heading line as OCR'd elsewhere
    in the same report (e.g. "NON - CONFORMANCE REPORT", unnumbered and
    singular) — different enough that a direct text/section comparison
    misses it. A short, all-caps or numbered line with no sentence-ending
    punctuation is a title regardless of what its own section field says.
    """
    stripped = text.strip()
    if not stripped or len(stripped) > 80:
        return False
    if stripped.rstrip().endswith((".", "!", "?", ":")):
        return False
    words = re.findall(r"[A-Za-z]+", stripped)
    numbered = bool(_NUMBERED_HEADING_PATTERN.match(stripped))
    if not words:
        return numbered
    if len(words) > 8:
        return False
    all_caps = all(word.isupper() for word in words if len(word) > 2)
    return all_caps or numbered


def _is_heading_only_match(text, section):
    """Detect a chunk that's just a section heading, not actual content.

    A bare heading (e.g. "11.0 POTENTIAL GEOLOGICAL AND DRILLING HAZARDS")
    can score a perfect lexical or vector match for a question using those
    same words, but it is a navigational label, not an answer — the actual
    content sits in the paragraphs under it. Surfacing it alone produces an
    empty non-answer instead of the substance the user asked for.
    """
    def normalize(value):
        return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()
    norm_text = normalize(text)
    if not norm_text:
        return True
    norm_section = normalize(section)
    if norm_text == norm_section:
        return True
    if norm_section and norm_section in norm_text and len(norm_text) <= len(norm_section) + 10:
        return True
    return _looks_like_bare_heading(text)


def search_knowledge(query, source_document=None, max_results=5, *, embedder=None,
                     folder=DOCUMENTS_DIR, chroma_path=CHROMA_DIR,
                     all_documents=False, ingest=True):
    """Search only the selected report, combining semantic and full-text matches.

    ingest=False never indexes anything: reports that are not indexed yet are
    simply not searched (used by the read-only MCP server).
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A non-empty knowledge query is required.")
    max_results = max(1, min(int(max_results), 10))
    documents = list_documents()
    if all_documents:
        selected = documents or [
            {"source_name": path.name, "source_path": str(path), "sha256": None}
            for path in folder.glob("*") if path.is_file()
        ]
    elif source_document:
        selected = [
            item for item in documents
            if source_document.casefold() in item["source_name"].casefold()
        ]
        if not selected:
            selected = [
                {"source_name": path.name, "source_path": str(path), "sha256": None}
                for path in folder.glob("*")
                if path.is_file() and path.name.casefold() == source_document.casefold()
            ]
    else:
        selected = documents or [
            {"source_name": path.name, "source_path": str(path), "sha256": None}
            for path in folder.glob("*") if path.is_file()
        ]

    # Refresh only the requested report. Scanning every document on every chat
    # question made retrieval slow and could silently mix in unrelated reports.
    index_outcomes = []
    for item in (selected if ingest else []):
        path = item.get("source_path") or str(folder / item["source_name"])
        if (
            item.get("vector_indexed")
            and item.get("parser_version", 0) >= DOCUMENT_PARSER_VERSION
            and item.get("sha256")
            and path
        ):
            continue
        try:
            index_outcomes.append(ingest_document(path, chroma_path=chroma_path))
        except (OSError, ValueError, RuntimeError) as error:
            index_outcomes.append({
                "status": "failed", "source_document": item["source_name"], "error": str(error),
            })
    documents = list_documents()
    if source_document and not all_documents:
        documents = [
            item for item in documents
            if source_document.casefold() in item["source_name"].casefold()
        ]
    document_names = [item["source_name"] for item in documents]
    where = (
        {"source_document": {"$in": document_names}} if document_names
        else {"source_document": source_document} if source_document and not all_documents
        else None
    )

    progress.emit("searching", "Searching the knowledge base")
    embedder = embedder or embed_texts
    query_vector = embedder([query.strip()])[0]
    candidates = query_chunks(
        query_vector, count=max(20, max_results * 4), path=chroma_path, where=where
    )
    matches = []
    seen = set()

    # Search every cached page too. This catches exact names, values, and table
    # text that may rank below the vector search's small top-results window.
    for item in documents:
        parsed = load_parsed_document(
            item["sha256"], source_name=item["source_name"], source_path=item["source_path"]
        )
        if parsed is None:
            continue
        # Gather a wider candidate pool than max_results here, same as the
        # vector query below — the reranker needs real options to choose
        # from, and the short correct answer can otherwise lose out to a
        # longer passage that merely shares more surface words with the
        # question before reranking even gets a chance to compare them.
        matches.extend(_rank_cached_blocks(query, parsed, max(20, max_results * 4)))
    seen = {
        (item.get("source_document"), item.get("page_number"), item.get("text"))
        for item in matches
    }

    for item in candidates:
        metadata = item["metadata"]
        source = metadata.get("source_document")
        if document_names and source not in document_names:
            continue
        text = item["text"]
        page = metadata.get("page_number")
        key = (source, page, text)
        if key in seen:
            continue
        seen.add(key)
        matches.append({
            "text": text,
            "source_document": source,
            "page_number": page if isinstance(page, int) and page >= 1 else None,
            "section": metadata.get("section", "Unclassified"),
            "distance": item["distance"],
        })
    # Drop bare section-heading matches before ranking, not after, so a
    # content-bearing paragraph that scored slightly lower never loses its
    # spot in the final top-k to a heading that merely repeats the query.
    matches = [
        item for item in matches
        if not _is_heading_only_match(item.get("text"), item.get("section"))
    ]
    # A well report commonly repeats the same cover-page facts verbatim
    # across several appendices/sections, so the candidate pool can contain
    # many near-identical copies of one fact (e.g. five separate "Latitude
    # ... sec" lines). Without deduplication the reranker can legitimately
    # fill every top-k slot with repeats of that one fact, crowding out a
    # different, equally relevant fact (e.g. "Longitude ... sec") that never
    # gets a chance to compete at all. Keep only the first (highest-ranked
    # from the lexical/vector pass) copy of each distinct passage.
    seen_text = set()
    deduped = []
    for item in matches:
        key = re.sub(r"\s+", " ", (item.get("text") or "").strip().casefold())
        if not key or key in seen_text:
            continue
        seen_text.add(key)
        deduped.append(item)
    matches = deduped
    # Vector and lexical results are each scored on their own scale and were
    # simply concatenated above (lexical first); re-rank the combined pool so
    # the final top results reflect actual relevance to this query.
    progress.emit("reranking", f"Re-ranking {len(matches)} passages for accuracy")
    matches = rerank(query, matches, top_k=max_results)
    where = progress.pages_text(matches)
    progress.emit("step", f"Kept the {len(matches)} best passage(s)" + (f" from {where}" if where else ""))
    failed = [outcome for outcome in index_outcomes if outcome["status"] == "failed"]
    return {
        "query": query,
        "matches": matches,
        "found": bool(matches),
        "indexing_errors": failed,
    }


def _rank_cached_blocks(query, document, limit):
    """Return the strongest literal matches across every page of one cached file."""
    terms = _query_terms(query)
    if not terms:
        return []
    ranked = []
    cover_query = bool(re.search(r"\bcover\s+page|\bfront\s+page|\btitle\s+page", query, re.IGNORECASE))
    blocks = document.blocks
    for index, block in enumerate(blocks):
        if cover_query and block.page_number and block.page_number > 3:
            continue
        text = block.text.strip()
        if not text:
            continue
        normalized = _query_terms(text)
        overlap = terms & normalized
        if not overlap and not cover_query:
            continue
        score = len(overlap) / len(terms)
        if cover_query and block.page_number:
            score += max(0, 4 - block.page_number) * 2
        if len(terms) > 1 and len(overlap) == len(terms):
            score += 0.5
        if len(query.strip()) > 5 and query.strip().casefold() in text.casefold():
            score += 1
        ranked.append((score, len(overlap), index))
    ranked.sort(key=lambda value: (-value[0], -value[1], blocks[value[2]].page_number or 0))
    return [
        {
            "text": _with_following_context(blocks, index),
            "source_document": blocks[index].source_name,
            "page_number": blocks[index].page_number,
            "section": blocks[index].section or "Unclassified",
            "distance": None,
        }
        for _, _, index in ranked[:limit]
    ]


_CONTEXT_CHARS = 700


def _with_following_context(blocks, index):
    """Extend a matched block with the text that follows it on the same page.

    PDF text is stored one line per block, so a literal match is often just a
    title ("Clyde Well A04 Sidetrack") whose substance is in the lines below
    it. Handing the model only the title produces "the report doesn't detail
    this" even though the details are right there.
    """
    block = blocks[index]
    parts = [block.text.strip()]
    length = len(parts[0])
    if block.block_type == "table" or length >= _CONTEXT_CHARS:
        return block.text
    for following in blocks[index + 1:]:
        if following.page_number != block.page_number or following.block_type == "table":
            break
        text = (following.text or "").strip()
        if not text:
            continue
        if length + len(text) > _CONTEXT_CHARS:
            break
        parts.append(text)
        length += len(text) + 1
    return "\n".join(parts)


def _query_terms(text):
    """Normalize words for broad literal matching while dropping question filler."""
    terms = set(re.findall(r"[a-z0-9]+", text.casefold())) - _STOP_WORDS
    return {_singularize(term) for term in terms}


def _singularize(term):
    """Strip a simple plural ending (see rag/well_data_search.py's twin helper).

    Stripping only a trailing "s" turns "punches" into "punche" instead of
    "punch", breaking overlap with the un-pluralized word anywhere it's
    checked - not specific to any one word or document.
    """
    if len(term) > 5 and term.endswith(("ches", "shes", "xes", "zes", "sses")):
        return term[:-2]
    if term.endswith("s") and len(term) > 4:
        return term[:-1]
    return term
