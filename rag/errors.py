"""Shared exceptions for document loading and indexing."""


class DocumentProcessingError(ValueError):
    """Describe a document that cannot be safely processed."""


class OcrUnavailableError(DocumentProcessingError):
    """Report that a scanned PDF needs OCR software that is not installed."""
