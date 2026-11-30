"""Persist extracted well records and document manifests in local SQLite."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .settings import STRUCTURED_DB_PATH

# Bumped alongside document_cache.PARSED_CACHE_VERSION: the PDF table/heading
# extraction fix (pdf_processor.py) changes what already-indexed documents
# would parse to, so is_document_current() must treat them as stale and
# force a reindex rather than keeping their old, mis-sectioned records.
DOCUMENT_PARSER_VERSION = 9


@contextmanager
def connect(db_path=STRUCTURED_DB_PATH):
    """Create a SQLite connection after ensuring its parent folder exists."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    initialize(connection)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize(connection):
    """Create document and well-record tables when opening a new local database."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            source_path TEXT PRIMARY KEY,
            source_name TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            file_type TEXT NOT NULL,
            present_sections TEXT NOT NULL,
            missing_sections TEXT NOT NULL,
            vector_indexed INTEGER NOT NULL DEFAULT 0,
            parser_version INTEGER NOT NULL DEFAULT 1,
            indexed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS well_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_path TEXT NOT NULL,
            source_name TEXT NOT NULL,
            page_number INTEGER,
            section TEXT NOT NULL,
            record_name TEXT,
            record_json TEXT NOT NULL,
            source_text TEXT NOT NULL,
            needs_review INTEGER NOT NULL,
            FOREIGN KEY(source_path) REFERENCES documents(source_path) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS app_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_folders (
            folder_path TEXT PRIMARY KEY,
            added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS document_registry (
            document_id TEXT PRIMARY KEY,
            file_path TEXT NOT NULL UNIQUE,
            file_name TEXT NOT NULL,
            file_hash TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            modified_at TEXT NOT NULL,
            file_type TEXT NOT NULL,
            indexing_status TEXT NOT NULL,
            processed_at TEXT,
            error_detail TEXT,
            duplicate_of TEXT,
            discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_records_section ON well_records(section);
        CREATE INDEX IF NOT EXISTS idx_records_source ON well_records(source_name);
        """
    )
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(documents)")}
    if "vector_indexed" not in columns:
        connection.execute("ALTER TABLE documents ADD COLUMN vector_indexed INTEGER NOT NULL DEFAULT 0")
    if "parser_version" not in columns:
        connection.execute("ALTER TABLE documents ADD COLUMN parser_version INTEGER NOT NULL DEFAULT 1")
    connection.commit()


def is_document_current(source_path, sha256, db_path=STRUCTURED_DB_PATH, require_vector=False):
    """Return whether this path and content hash have already been indexed."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT sha256, vector_indexed, parser_version FROM documents WHERE source_path = ?",
            (str(source_path),),
        ).fetchone()
        return bool(
            row and row["sha256"] == sha256
            and row["parser_version"] >= DOCUMENT_PARSER_VERSION
            and (not require_vector or row["vector_indexed"])
        )


def replace_document(parsed, file_type, db_path=STRUCTURED_DB_PATH, vector_indexed=False):
    """Atomically replace one document manifest and its structured records."""
    with connect(db_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM well_records WHERE source_path = ?", (parsed["source_path"],))
        connection.execute("DELETE FROM documents WHERE source_path = ?", (parsed["source_path"],))
        connection.execute(
            """INSERT INTO documents
               (source_path, source_name, sha256, file_type, present_sections, missing_sections,
                vector_indexed, parser_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                parsed["source_path"], parsed["source_document"], parsed["sha256"],
                file_type, json.dumps(parsed["present_sections"]),
                json.dumps(parsed["missing_sections"]), int(vector_indexed), DOCUMENT_PARSER_VERSION,
            ),
        )
        connection.executemany(
            """INSERT INTO well_records
               (source_path, source_name, page_number, section, record_name,
                record_json, source_text, needs_review)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    record["source_path"], record["source_document"],
                    record["page_number"], record["section"], record["record_name"],
                    json.dumps(record, ensure_ascii=False), record["source_text"],
                    int(record["needs_review"]),
                )
                for record in parsed["records"]
            ],
        )
        connection.commit()


def remove_document(source_path, db_path=STRUCTURED_DB_PATH):
    """Remove indexed rows and manifest for a deleted source file."""
    with connect(db_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM well_records WHERE source_path = ?", (str(source_path),))
        connection.execute("DELETE FROM documents WHERE source_path = ?", (str(source_path),))


def get_document_by_name(source_name, db_path=STRUCTURED_DB_PATH):
    """Return one document's manifest row by its display name, or None."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM documents WHERE source_name = ?", (source_name,)
        ).fetchone()
    return dict(row) if row else None


def clear_active_document_if(source_path, db_path=STRUCTURED_DB_PATH):
    """Unset the active-document setting if it still points at this path."""
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM app_settings WHERE setting_key = 'active_document_path' AND setting_value = ?",
            (str(source_path),),
        )


def list_documents(db_path=STRUCTURED_DB_PATH):
    """Return indexed document names, hashes, and section coverage."""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM documents ORDER BY source_name COLLATE NOCASE"
        ).fetchall()
    return [
        {
            **dict(row),
            "present_sections": json.loads(row["present_sections"]),
            "missing_sections": json.loads(row["missing_sections"]),
        }
        for row in rows
    ]


def set_active_document(source_path, db_path=STRUCTURED_DB_PATH):
    """Remember which uploaded report chat searches should use by default."""
    resolved_path = str(Path(source_path).resolve())
    with connect(db_path) as connection:
        connection.execute(
            "INSERT OR REPLACE INTO app_settings (setting_key, setting_value) VALUES (?, ?)",
            ("active_document_path", resolved_path),
        )


def get_active_document(db_path=STRUCTURED_DB_PATH):
    """Return the active uploaded report name, falling back to the newest indexed report."""
    with connect(db_path) as connection:
        active = connection.execute(
            "SELECT setting_value FROM app_settings WHERE setting_key = 'active_document_path'"
        ).fetchone()
        if active:
            row = connection.execute(
                "SELECT source_name FROM documents WHERE source_path = ?",
                (active["setting_value"],),
            ).fetchone()
            if row:
                return row["source_name"]
            # Upload handlers mark a file active before indexing finishes. If parsing
            # or embedding fails, keep using that uploaded file instead of silently
            # falling back to an older indexed report.
            active_path = Path(active["setting_value"])
            if active_path.is_file():
                return active_path.name
        latest = connection.execute(
            "SELECT source_name FROM documents ORDER BY indexed_at DESC, source_name DESC LIMIT 1"
        ).fetchone()
    return latest["source_name"] if latest else None
