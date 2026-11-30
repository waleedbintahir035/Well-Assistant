"""Central local paths and model settings for report ingestion and retrieval."""

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS_DIR = Path(os.getenv("WELL_DOCUMENTS_DIR", PROJECT_ROOT / "documents"))
EXTRACTED_DATA_DIR = Path(os.getenv("WELL_DATA_DIR", PROJECT_ROOT / "extracted_data"))
CHROMA_DIR = Path(os.getenv("WELL_CHROMA_DIR", PROJECT_ROOT / "chroma_db"))
STRUCTURED_DB_PATH = EXTRACTED_DATA_DIR / "well_data.sqlite3"
EXTRACTION_EXPORT_DIR = EXTRACTED_DATA_DIR / "exports"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBEDDING_MODEL = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
