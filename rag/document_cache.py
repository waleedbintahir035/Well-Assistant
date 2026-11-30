"""Persist parsed document blocks so extraction can reuse upload-time work."""

import json
import logging
import os
from pathlib import Path

from .models import DocumentBlock, LoadedDocument
from .settings import EXTRACTED_DATA_DIR


PARSED_DOCUMENTS_DIR = EXTRACTED_DATA_DIR / "parsed_documents"
# Bumped: pdf_processor.py's table/heading extraction changed (tables now get
# the heading that actually precedes them by position, not whichever heading
# was last seen anywhere on the page) - invalidates every cached parse so
# already-uploaded reports get reparsed instead of reusing stale blocks.
PARSED_CACHE_VERSION = 4
log = logging.getLogger("llama_chat.rag")


def _cache_path(sha256, cache_dir=PARSED_DOCUMENTS_DIR):
    """Return the content-addressed parsed-document cache file path."""
    return Path(cache_dir) / f"{sha256}.v{PARSED_CACHE_VERSION}.json"


def save_parsed_document(document, cache_dir=PARSED_DOCUMENTS_DIR):
    """Save extracted blocks by content hash for later JSON extraction."""
    path = _cache_path(document.sha256, cache_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(document.to_dict(), ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary_path, path)
        return path
    except OSError:
        log.warning("Could not save parsed-document cache for %s", document.source_name, exc_info=True)
        return None


def delete_parsed_document(sha256, cache_dir=PARSED_DOCUMENTS_DIR):
    """Remove a parsed-document cache file, ignoring one that is already gone."""
    _cache_path(sha256, cache_dir).unlink(missing_ok=True)


def load_parsed_document(sha256, cache_dir=PARSED_DOCUMENTS_DIR, *, source_name=None,
                         source_path=None):
    """Load a parsed-document cache when its JSON is valid; otherwise return None."""
    path = _cache_path(sha256, cache_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        blocks = [DocumentBlock(**block) for block in payload["blocks"]]
        resolved_name = source_name or payload["source_name"]
        resolved_path = source_path or payload["source_path"]
        for block in blocks:
            block.source_name = resolved_name
            block.source_path = resolved_path
        return LoadedDocument(
            source_name=resolved_name,
            source_path=resolved_path,
            file_type=payload["file_type"],
            sha256=payload["sha256"],
            blocks=blocks,
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
