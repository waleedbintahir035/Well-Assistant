"""Coordinate document parsing, structured extraction, local embeddings, and storage."""

import hashlib
import logging
from pathlib import Path

from alerts import dispatch as data_alerts, store as alert_store

from . import document_registry
from .chunking import chunk_document
from .document_cache import delete_parsed_document, load_parsed_document, save_parsed_document
from .document_loader import SUPPORTED_SUFFIXES, load_document_bytes
from .embeddings import check_embedding_model, embed_texts
from .settings import CHROMA_DIR, DOCUMENTS_DIR, STRUCTURED_DB_PATH
from .structured_store import (
    clear_active_document_if, get_document_by_name, is_document_current, remove_document,
    replace_document,
)
from .vector_store import delete_source, upsert_chunks
from .well_parser import parse_well_document


log = logging.getLogger("llama_chat.rag")
EMBEDDING_BATCH_SIZE = 64


def ingest_document(path, *, embedder=None, chroma_path=CHROMA_DIR, db_path=STRUCTURED_DB_PATH,
                    structured_only=False, progress_callback=None):
    """Index one PDF or DOCX once and update both local search stores."""
    path = Path(path).resolve()

    def progress(percent, stage, detail=None):
        """Publish best-effort progress without letting UI callbacks break indexing."""
        if progress_callback:
            try:
                progress_callback(percent, stage, detail)
            except Exception:
                log.exception("Index progress callback failed for %s", path.name)

    progress(1, "Reading report", path.name)
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ValueError(f"Could not read '{path.name}': {error}") from error
    content_hash = hashlib.sha256(content).hexdigest()
    if is_document_current(path, content_hash, db_path, require_vector=not structured_only):
        progress(100, "Already indexed", path.name)
        return {
            "status": "already_indexed",
            "source_document": path.name,
            "chunks_added": 0,
            "records_added": 0,
        }

    if not structured_only and embedder is None:
        progress(2, "Checking Ollama", "Checking the configured embedding model")
        check_embedding_model()

    # Reuse page/table parsing persisted during an earlier attempt; this lets a
    # restart resume at chunking/embedding instead of reparsing a large PDF.
    loaded = load_parsed_document(
        content_hash,
        source_name=path.name,
        source_path=str(path),
    )
    if loaded is None:
        progress(5, "Parsing report", "Extracting page text and tables")
        loaded = load_document_bytes(
            content,
            path.name,
            str(path),
            progress_callback=lambda percent, stage, detail: progress(percent, stage, detail),
        )
        save_parsed_document(loaded)
    else:
        progress(55, "Using parsed cache", f"Reused {len(loaded.blocks)} extracted blocks")

    progress(57, "Preparing search data", "Reading structured rows")
    parsed = parse_well_document(loaded)
    chunks = chunk_document(loaded)
    if not chunks:
        raise ValueError(f"No searchable text was extracted from '{loaded.source_name}'.")
    for index, chunk in enumerate(chunks):
        chunk["id"] = _chunk_id(str(path), loaded.sha256, index)
        chunk["metadata"].update({
            "source_hash": loaded.sha256,
            "file_type": loaded.file_type,
            "chunk_index": index,
        })

    chunks_added = 0
    if not structured_only:
        embedder = embedder or embed_texts
        vectors = []
        total_chunks = len(chunks)
        total_batches = (total_chunks + EMBEDDING_BATCH_SIZE - 1) // EMBEDDING_BATCH_SIZE
        for batch_number, start in enumerate(range(0, total_chunks, EMBEDDING_BATCH_SIZE), start=1):
            batch = chunks[start:start + EMBEDDING_BATCH_SIZE]
            vectors.extend(embedder([chunk["text"] for chunk in batch]))
            completed = min(start + len(batch), total_chunks)
            percent = 60 + int(35 * completed / total_chunks)
            progress(
                percent,
                "Creating embeddings",
                f"Batch {batch_number} of {total_batches} ({completed} of {total_chunks} chunks)",
            )
        progress(96, "Saving vector index", f"Writing {total_chunks} chunks")
        delete_source(path, chroma_path)
        chunks_added = upsert_chunks(chunks, vectors, chroma_path)
    else:
        progress(90, "Saving structured index", f"Writing {len(parsed['records'])} records")
    replace_document(parsed, loaded.file_type, db_path, vector_indexed=not structured_only)
    # Hard-rule data check on the freshly extracted rows; alerts once, never fails the upload.
    data_alerts.check_upload(loaded.source_name, parsed["records"])
    progress(100, "Complete", f"Indexed {path.name}")
    log.info(
        "Indexed document=%s chunks=%s records=%s",
        loaded.source_name, chunks_added, len(parsed["records"]),
    )
    return {
        "status": "indexed",
        "source_document": loaded.source_name,
        "source_path": str(path),
        "sha256": loaded.sha256,
        "chunks_added": chunks_added,
        "records_added": len(parsed["records"]),
        "review_items": len(parsed["review_items"]),
        "missing_sections": parsed["missing_sections"],
    }


def delete_document(source_name, *, chroma_path=CHROMA_DIR, db_path=STRUCTURED_DB_PATH,
                    documents_dir=DOCUMENTS_DIR):
    """Remove one report from every local store: vectors, structured rows, cache, and disk.

    Raises ValueError if no indexed document has this name.
    """
    row = get_document_by_name(source_name, db_path)
    if row is None:
        raise ValueError(f"No indexed report named '{source_name}' was found.")
    source_path = row["source_path"]
    delete_source(source_path, chroma_path)
    remove_document(source_path, db_path)
    clear_active_document_if(source_path, db_path)
    document_registry.remove_entry(source_path, db_path)
    alert_store.forget_document(source_name, db_path)
    delete_parsed_document(row["sha256"])
    Path(source_path).unlink(missing_ok=True)
    log.info("Deleted document=%s", source_name)


def index_document_folder(folder=DOCUMENTS_DIR, *, embedder=None, chroma_path=CHROMA_DIR,
                          db_path=STRUCTURED_DB_PATH, structured_only=False):
    """Scan the configured documents folder, skipping unchanged files and logging failures."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    outcomes = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.casefold() not in SUPPORTED_SUFFIXES:
            continue
        try:
            outcomes.append(ingest_document(
                path, embedder=embedder, chroma_path=chroma_path, db_path=db_path,
                structured_only=structured_only,
            ))
        except Exception as error:
            log.exception("Document indexing failed for %s", path.name)
            outcomes.append({
                "status": "failed",
                "source_document": path.name,
                "error": str(error),
            })
    return outcomes


def store_uploaded_document(filename, content, folder=DOCUMENTS_DIR):
    """Save an upload without overwriting a same-name file; return duplicate warnings."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name.strip()
    if not safe_name or Path(safe_name).suffix.casefold() not in SUPPORTED_SUFFIXES:
        raise ValueError("Only PDF and DOCX reports are supported.")
    destination = folder / safe_name
    if destination.exists():
        existing_hash = hashlib.sha256(destination.read_bytes()).hexdigest()
        upload_hash = hashlib.sha256(content).hexdigest()
        if existing_hash == upload_hash:
            return {"status": "already_exists", "source_document": safe_name}
        return {
            "status": "duplicate_name",
            "source_document": safe_name,
            "message": "A different document with this name already exists; the upload was not saved.",
        }
    destination.write_bytes(content)
    return {"status": "saved", "path": str(destination), "source_document": safe_name}


def _chunk_id(source_path, content_hash, chunk_index):
    """Create a deterministic Chroma ID so reprocessing cannot duplicate chunks."""
    identity = f"{source_path}\0{content_hash}\0{chunk_index}".encode("utf-8")
    return hashlib.sha256(identity).hexdigest()
