"""Re-rank retrieved chunks with a local cross-encoder before trimming results.

Vector search and the lexical fallback in knowledge_search.py each score
chunks independently, then get merged in list order rather than relevance
order. A cross-encoder reads the query and each candidate chunk together,
which is slower per item but far more accurate than cosine similarity alone
at judging whether a chunk actually answers the question.
"""

import logging

log = logging.getLogger("llama_chat.rag")

RERANKER_MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"

_MODEL = None
_LOAD_FAILED = False


def _get_model():
    """Load the cross-encoder once per process, local weights only after first pull."""
    global _MODEL, _LOAD_FAILED
    if _MODEL is not None or _LOAD_FAILED:
        return _MODEL
    try:
        from sentence_transformers import CrossEncoder
        _MODEL = CrossEncoder(RERANKER_MODEL_NAME)
    except Exception:
        log.exception(
            "Reranker model unavailable; falling back to unranked order. "
            "Install with: pip install sentence-transformers"
        )
        _LOAD_FAILED = True
    return _MODEL


def rerank(query, candidates, top_k=None):
    """Return candidates best-first by cross-encoder relevance to the query.

    candidates: a list of dicts, each with a "text" key. Order and content
    of each dict are otherwise preserved. Falls back to the original order,
    truncated to top_k, if the reranker model can't be loaded.
    """
    if not candidates:
        return candidates
    model = _get_model()
    if model is None:
        return candidates[:top_k] if top_k else candidates
    pairs = [(query, item["text"]) for item in candidates]
    scores = model.predict(pairs)
    # Keep the cross-encoder score on each result: the answer's confidence
    # badge is derived from how strongly the best passage matched. (Plain
    # float, since numpy scalars can't be JSON-serialised into the prompt.)
    ranked = [
        {**item, "rerank_score": float(score)} for score, item in sorted(
            zip(scores, candidates), key=lambda pair: pair[0], reverse=True
        )
    ]
    return ranked[:top_k] if top_k else ranked
