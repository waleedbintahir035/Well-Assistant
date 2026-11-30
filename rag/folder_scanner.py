"""Recursively discover supported files in registered directories."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from .document_registry import (
    add_folder, list_folders, list_registry, mark_deleted, record_discovery,
)
from .document_loader import SUPPORTED_SUFFIXES
from .settings import CHROMA_DIR
from .structured_store import remove_document
from .vector_store import delete_source


def scan_folders(folder_paths=None, *, remove_deleted_indexes=True):
    """Hash files under configured roots, update statuses, and report changes."""
    roots = [Path(path).expanduser().resolve() for path in folder_paths] if folder_paths else [
        Path(item["folder_path"]) for item in list_folders()
    ]
    for root in roots:
        if not root.is_dir():
            raise ValueError(f"Folder does not exist or is not a directory: {root}")
        add_folder(root)

    current_paths = set()
    discovered = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.casefold() not in SUPPORTED_SUFFIXES:
                continue
            resolved = path.resolve()
            current_paths.add(str(resolved))
            stat = resolved.stat()
            digest = _hash_file(resolved)
            document_id, status, duplicate_of = record_discovery(
                resolved, digest, stat.st_size,
                datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                SUPPORTED_SUFFIXES[resolved.suffix.casefold()],
            )
            discovered.append({
                "document_id": document_id, "file_name": resolved.name,
                "file_path": str(resolved), "file_size": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "file_type": SUPPORTED_SUFFIXES[resolved.suffix.casefold()],
                "file_hash": digest, "indexing_status": status,
                "duplicate_of": duplicate_of,
            })

    removed = []
    for item in list_registry():
        old_path = item["file_path"]
        if item["indexing_status"] != "deleted" and _under_roots(old_path, roots) and old_path not in current_paths:
            mark_deleted(old_path)
            removed.append(old_path)
            if remove_deleted_indexes:
                delete_source(old_path, CHROMA_DIR)
                remove_document(old_path)
    return {
        "folders": [str(root) for root in roots],
        "documents": discovered,
        "document_count": len(discovered),
        "new_or_changed": sum(item["indexing_status"] == "discovered" for item in discovered),
        "deleted": removed,
    }


def _hash_file(path, chunk_size=1024 * 1024):
    """Compute SHA-256 incrementally without loading the entire file into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _under_roots(path, roots):
    """Check whether a discovered path belongs to one of the scanned roots."""
    resolved = Path(path).resolve()
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False
