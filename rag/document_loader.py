"""Detect supported report formats and route bytes to the correct processor."""

import hashlib
from pathlib import Path

from .errors import DocumentProcessingError
from .models import LoadedDocument, safe_source_name
from .pdf_processor import extract_pdf
from .word_processor import extract_docx


SUPPORTED_SUFFIXES = {".pdf": "pdf", ".docx": "docx"}
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024


def load_document(path):
    """Read and process one PDF or DOCX file from disk."""
    path = Path(path)
    try:
        content = path.read_bytes()
    except OSError as error:
        raise DocumentProcessingError(f"Could not read '{path.name}': {error}") from error
    return load_document_bytes(content, path.name, str(path.resolve()))


def load_document_bytes(content, filename, source_path=None, progress_callback=None):
    """Validate uploaded bytes and return extracted blocks with a stable content hash."""
    source_name = safe_source_name(filename)
    if not source_name:
        raise DocumentProcessingError("A document filename is required.")
    file_type = SUPPORTED_SUFFIXES.get(Path(source_name).suffix.casefold())
    if not file_type:
        raise DocumentProcessingError("Only PDF and DOCX reports are supported.")
    if not isinstance(content, bytes) or not content:
        raise DocumentProcessingError(f"'{source_name}' is empty.")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise DocumentProcessingError("Document exceeds the 50 MB size limit.")
    if file_type == "pdf" and not content.startswith(b"%PDF"):
        raise DocumentProcessingError(f"'{source_name}' is not a valid PDF file.")
    if file_type == "docx" and not content.startswith(b"PK"):
        raise DocumentProcessingError(f"'{source_name}' is not a valid DOCX file.")

    source_path = source_path or source_name
    processor = extract_pdf if file_type == "pdf" else extract_docx
    if file_type == "pdf":
        blocks = processor(content, source_name, source_path, progress_callback=progress_callback)
    else:
        blocks = processor(content, source_name, source_path)
        if progress_callback:
            progress_callback(55, "Parsing document", "DOCX text and tables extracted")
    return LoadedDocument(
        source_name=source_name,
        source_path=source_path,
        file_type=file_type,
        sha256=hashlib.sha256(content).hexdigest(),
        blocks=blocks,
    )
