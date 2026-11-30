"""Tests for local embedding and duplicate-safe document indexing."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rag.indexer import index_document_folder, ingest_document
from rag.vector_store import close_client, get_collection
from tests.test_document_processing import make_text_pdf


class IndexerTests(unittest.TestCase):
    """Verify repeat indexing is idempotent and updates stored chunks."""

    def test_same_document_is_indexed_only_once(self):
        """Reuse deterministic embeddings to test Chroma and SQLite persistence locally."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "well.pdf"
            source.write_bytes(make_text_pdf(["Hole Casing Data", "Casing information recorded."]))
            embedder = lambda texts: [[1.0, float(index + 1), 0.5] for index, _ in enumerate(texts)]

            first = ingest_document(
                source,
                embedder=embedder,
                chroma_path=root / "chroma",
                db_path=root / "structured" / "records.sqlite3",
            )
            with patch("rag.indexer.load_document_bytes") as parse_document:
                second = ingest_document(
                    source,
                    embedder=embedder,
                    chroma_path=root / "chroma",
                    db_path=root / "structured" / "records.sqlite3",
                )

            self.assertEqual(first["status"], "indexed")
            self.assertEqual(second["status"], "already_indexed")
            parse_document.assert_not_called()
            self.assertEqual(
                get_collection(root / "chroma").count(),
                first["chunks_added"],
            )
            close_client(root / "chroma")

    def test_upload_never_overwrites_a_different_same_name_file(self):
        """Report a duplicate upload name and leave existing document bytes untouched."""
        from rag.indexer import store_uploaded_document

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.pdf"
            target.write_bytes(b"original")
            result = store_uploaded_document("report.pdf", b"new content", directory)
            self.assertEqual(result["status"], "duplicate_name")
            self.assertEqual(target.read_bytes(), b"original")

    def test_structured_only_index_can_be_completed_later_with_embeddings(self):
        """Allow exact lookup first and semantic indexing later for the same hash."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "well.pdf"
            source.write_bytes(make_text_pdf(["Hole Casing Data", "Production casing information."]))
            kwargs = {
                "folder": root,
                "chroma_path": root / "chroma",
                "db_path": root / "data" / "records.sqlite3",
            }
            first = index_document_folder(
                **kwargs, structured_only=True,
            )
            completed = ingest_document(
                source,
                embedder=lambda texts: [[1.0, float(index + 1), 0.5] for index, _ in enumerate(texts)],
                chroma_path=kwargs["chroma_path"],
                db_path=kwargs["db_path"],
            )

            self.assertEqual(first[0]["status"], "indexed")
            self.assertEqual(completed["status"], "indexed")
            close_client(kwargs["chroma_path"])


if __name__ == "__main__":
    unittest.main()
