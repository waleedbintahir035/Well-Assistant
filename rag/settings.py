"""Central local paths and model settings for report ingestion and retrieval."""

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _data_home():
    """Where reports and indexes live.

    WELL_HOME wins. In a source checkout (pyproject.toml beside rag/) the repo folder is used, so the
    app and the MCP server share one index. When installed from PyPI there is no repo, so a per-user
    data folder is used instead of site-packages.
    """
    explicit = os.getenv("WELL_HOME")
    if explicit:
        return Path(explicit)
    if (PROJECT_ROOT / "pyproject.toml").is_file() and (PROJECT_ROOT / "rag").is_dir():
        return PROJECT_ROOT
    if os.name == "nt":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "well-reports"


DATA_HOME = _data_home()
DOCUMENTS_DIR = Path(os.getenv("WELL_DOCUMENTS_DIR", DATA_HOME / "documents"))
EXTRACTED_DATA_DIR = Path(os.getenv("WELL_DATA_DIR", DATA_HOME / "extracted_data"))
CHROMA_DIR = Path(os.getenv("WELL_CHROMA_DIR", DATA_HOME / "chroma_db"))
STRUCTURED_DB_PATH = EXTRACTED_DATA_DIR / "well_data.sqlite3"
EXTRACTION_EXPORT_DIR = EXTRACTED_DATA_DIR / "exports"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBEDDING_MODEL = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
