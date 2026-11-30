"""Tests for choosing a newly uploaded report before indexing has completed."""

import tempfile
import unittest
from pathlib import Path

from rag.structured_store import connect, get_active_document, set_active_document


class ActiveDocumentTests(unittest.TestCase):
    """Ensure an unindexed active upload does not resolve to an older report."""

    def test_active_file_is_used_when_not_yet_in_the_index_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path = root / "well_data.sqlite3"
            active_file = root / "new-report.pdf"
            active_file.write_bytes(b"uploaded report")
            older_file = root / "older-report.pdf"
            older_file.write_bytes(b"older report")
            with connect(db_path) as connection:
                connection.execute(
                    """INSERT INTO documents
                       (source_path, source_name, sha256, file_type, present_sections, missing_sections)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (str(older_file.resolve()), older_file.name, "old-hash", "pdf", "[]", "[]"),
                )

            set_active_document(active_file, db_path)

            self.assertEqual(get_active_document(db_path), "new-report.pdf")

    def test_missing_active_file_falls_back_to_latest_indexed_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path = root / "well_data.sqlite3"
            missing_file = root / "missing-report.pdf"
            indexed_file = root / "indexed-report.pdf"
            with connect(db_path) as connection:
                connection.execute(
                    """INSERT INTO documents
                       (source_path, source_name, sha256, file_type, present_sections, missing_sections)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (str(indexed_file.resolve()), indexed_file.name, "hash", "pdf", "[]", "[]"),
                )

            set_active_document(missing_file, db_path)

            self.assertEqual(get_active_document(db_path), "indexed-report.pdf")


if __name__ == "__main__":
    unittest.main()
