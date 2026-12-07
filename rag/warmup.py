"""Load the slow-to-start pieces once, in the background, when the server starts.

Without this the first question after a restart pays for loading the re-ranker
model, opening the vector database and (if Ollama had unloaded it) loading the
embedding model - 10 to 20 seconds. Nothing here is required: every step is
skipped quietly if it fails, and the first real question would just do it later.
"""

import logging
import os
import threading
import time

log = logging.getLogger("llama_chat.rag")


def warm_up():
    started = time.monotonic()
    steps = []
    try:
        from .reranker import rerank
        rerank("warm up", [{"text": "warm up"}])
        steps.append("re-ranker")
    except Exception:
        log.exception("Warm-up: re-ranker not loaded")
    try:
        from .vector_store import get_collection
        get_collection().count()
        steps.append("vector database")
    except Exception:
        log.exception("Warm-up: vector database not opened")
    try:
        from .embeddings import embed_texts
        embed_texts(["warm up"])
        steps.append("embedding model")
    except Exception:
        log.warning("Warm-up: embedding model not reachable (the first question will load it)")
    log.info("Warm-up finished in %.1fs: %s", time.monotonic() - started, ", ".join(steps) or "nothing loaded")


def start_in_background():
    """Run warm_up on a daemon thread so server start-up is never delayed."""
    if os.environ.get("WELL_SKIP_WARMUP"):
        return None
    thread = threading.Thread(target=warm_up, name="warm-up", daemon=True)
    thread.start()
    return thread
