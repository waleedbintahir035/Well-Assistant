"""Tests for reusing parsed report blocks during user-triggered extraction."""

import tempfile
import unittest
from pathlib import Path

from rag.document_cache import load_parsed_document, save_parsed_document
from rag.document_loader import load_document_bytes
from tests.test_document_processing import make_text_pdf


class ParsedDocumentCacheTests(unittest.TestCase):
    """Ensure cached blocks retain content while adopting the selected filename."""

    def test_round_trip_remaps_filename_and_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            cache_dir = Path(temporary) / "cache"
            document = load_document_bytes(
                make_text_pdf(["WELL INTEGRITY", "Pressure test passed."]),
                "original.pdf",
                str(Path(temporary) / "original.pdf"),
            )
            save_parsed_document(document, cache_dir)

            loaded = load_parsed_document(
                document.sha256,
                cache_dir,
                source_name="selected-copy.pdf",
                source_path=str(Path(temporary) / "selected-copy.pdf"),
            )

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.source_name, "selected-copy.pdf")
        self.assertEqual(loaded.blocks[0].source_name, "selected-copy.pdf")
        self.assertEqual(loaded.blocks[0].source_path, str(Path(temporary) / "selected-copy.pdf"))
        self.assertTrue(any("Pressure test passed" in block.text for block in loaded.blocks))


if __name__ == "__main__":
    unittest.main()
