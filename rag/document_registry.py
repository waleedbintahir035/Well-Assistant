"""Manage indexed-folder settings and discovered-file metadata in SQLite."""

from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .settings import STRUCTURED_DB_PATH
from .structured_store import connect


def add_folder(folder_path, db_path=STRUCTURED_DB_PATH):
    """Register an existing local directory for explicit scans."""
    path = Path(folder_path).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"Folder does not exist or is not a directory: {path}")
    with connect(db_path) as connection:
        connection.execute(
            "INSERT OR IGNORE INTO document_folders(folder_path) VALUES (?)", (str(path),)
        )
    return str(path)


def remove_folder(folder_path, db_path=STRUCTURED_DB_PATH):
    """Remove a folder from future scans without deleting its files or index."""
    path = str(Path(folder_path).expanduser().resolve())
    with connect(db_path) as connection:
        connection.execute("DELETE FROM document_folders WHERE folder_path = ?", (path,))
    return path


def list_folders(db_path=STRUCTURED_DB_PATH):
    """Return all configured local folders."""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT folder_path, added_at FROM document_folders ORDER BY folder_path COLLATE NOCASE"
        ).fetchall()
    return [dict(row) for row in rows]


def list_registry(db_path=STRUCTURED_DB_PATH, *, statuses=None):
    """Return discovered document metadata, optionally filtered by indexing status."""
    query = "SELECT * FROM document_registry"
    parameters = []
    if statuses:
        query += f" WHERE indexing_status IN ({','.join('?' for _ in statuses)})"
        parameters.extend(statuses)
    query += " ORDER BY file_name COLLATE NOCASE, file_path"
    with connect(db_path) as connection:
        rows = connection.execute(query, parameters).fetchall()
    return [dict(row) for row in rows]


def record_discovery(path, file_hash, file_size, modified_at, file_type, db_path=STRUCTURED_DB_PATH):
    """Insert or refresh one discovered file while preserving successful status when unchanged."""
    path = str(Path(path).resolve())
    name = Path(path).name
    document_id = str(uuid5(NAMESPACE_URL, path.casefold()))
    with connect(db_path) as connection:
        old = connection.execute(
            "SELECT * FROM document_registry WHERE file_path = ?", (path,)
        ).fetchone()
        status = "discovered"
        processed_at = None
        error_detail = None
        if old and old["file_hash"] == file_hash:
            status = old["indexing_status"]
            processed_at = old["processed_at"]
            error_detail = old["error_detail"]
        duplicate = connection.execute(
            "SELECT document_id FROM document_registry WHERE file_hash = ? AND file_path != ? "
            "AND indexing_status != 'deleted' ORDER BY discovered_at LIMIT 1",
            (file_hash, path),
        ).fetchone()
        duplicate_of = duplicate["document_id"] if duplicate else None
        connection.execute(
            """INSERT INTO document_registry
               (document_id,file_path,file_name,file_hash,file_size,modified_at,file_type,
                indexing_status,processed_at,error_detail,duplicate_of)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(file_path) DO UPDATE SET
                 file_name=excluded.file_name,file_hash=excluded.file_hash,
                 file_size=excluded.file_size,modified_at=excluded.modified_at,
                 file_type=excluded.file_type,indexing_status=excluded.indexing_status,
                 processed_at=excluded.processed_at,error_detail=excluded.error_detail,
                 duplicate_of=excluded.duplicate_of""",
            (document_id,path,name,file_hash,file_size,modified_at,file_type,status,
             processed_at,error_detail,duplicate_of),
        )
    return document_id, status, duplicate_of


def set_status(path, status, *, error_detail=None, db_path=STRUCTURED_DB_PATH):
    """Update a discovered document's processing status and error details."""
    path = str(Path(path).resolve())
    with connect(db_path) as connection:
        connection.execute(
            "UPDATE document_registry SET indexing_status=?, error_detail=?, "
            "processed_at=CASE WHEN ? IN ('fully_processed','failed') THEN CURRENT_TIMESTAMP "
            "ELSE processed_at END WHERE file_path=?",
            (status, error_detail, status, path),
        )


def mark_deleted(path, db_path=STRUCTURED_DB_PATH):
    """Mark a missing file without touching its original location or removing its record."""
    with connect(db_path) as connection:
        connection.execute(
            "UPDATE document_registry SET indexing_status='deleted' WHERE file_path=?",
            (str(Path(path).resolve()),),
        )


def remove_entry(path, db_path=STRUCTURED_DB_PATH):
    """Permanently remove one file's discovery record, e.g. after the user deletes it."""
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM document_registry WHERE file_path=?",
            (str(Path(path).resolve()),),
        )
