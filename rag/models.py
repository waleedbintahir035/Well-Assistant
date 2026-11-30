"""Data structures shared by document processors and the RAG indexer."""

from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class DocumentBlock:
    """Represent one ordered paragraph or table with its source location."""

    source_name: str
    source_path: str
    block_type: str
    text: str
    section: str | None = None
    page_number: int | None = None
    table_index: int | None = None
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    needs_review: bool = False
    review_reason: str | None = None
    extraction_method: str = "text"
    warning: str | None = None

    def to_dict(self):
        """Return a JSON-compatible representation of the document block."""
        return asdict(self)


@dataclass
class LoadedDocument:
    """Hold extracted blocks and identifying metadata for one source file."""

    source_name: str
    source_path: str
    file_type: str
    sha256: str
    blocks: list[DocumentBlock]
    file_size: int | None = None
    modified_at: str | None = None

    def to_dict(self):
        """Return document metadata and blocks as JSON-compatible values."""
        return {
            "source_name": self.source_name,
            "source_path": self.source_path,
            "file_type": self.file_type,
            "sha256": self.sha256,
            "blocks": [block.to_dict() for block in self.blocks],
        }


def safe_source_name(filename):
    """Return only the basename so uploaded paths cannot escape storage folders."""
    return Path(filename).name.strip()
