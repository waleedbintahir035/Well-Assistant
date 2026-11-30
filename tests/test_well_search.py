"""Tests for fast report-search defaults and one-report lazy indexing."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rag.structured_store import DOCUMENT_PARSER_VERSION
from tools.well_search import search_well_data


class WellSearchScopeTests(unittest.TestCase):
    """Use existing indexes and avoid rescanning every uploaded PDF per query."""

    def test_active_index_is_reused_without_reindexing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "uploaded-report.pdf").write_bytes(b"report")
            manifest = [{
                "source_name": "uploaded-report.pdf",
                "parser_version": DOCUMENT_PARSER_VERSION,
            }]
            with patch("tools.well_search.DOCUMENTS_DIR", root), \
                 patch("tools.well_search.get_active_document", return_value="uploaded-report.pdf"), \
                 patch("tools.well_search.list_documents", return_value=manifest), \
                 patch("tools.well_search.ingest_document") as ingest, \
                 patch("tools.well_search.search_structured_data", return_value={"matches": [], "found": False}) as search:
                result = search_well_data("section mill count")

        search.assert_called_once_with("section mill count", "uploaded-report.pdf", None)
        ingest.assert_not_called()
        self.assertEqual(result["indexing_errors"], [])

    def test_only_unindexed_active_report_is_indexed_on_demand(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report_path = root / "active.pdf"
            report_path.write_bytes(b"report")
            with patch("tools.well_search.DOCUMENTS_DIR", root), \
                 patch("tools.well_search.get_active_document", return_value="active.pdf"), \
                 patch("tools.well_search.list_documents", return_value=[]), \
                 patch("tools.well_search.ingest_document", return_value={"status": "indexed"}) as ingest, \
                 patch("tools.well_search.search_structured_data", return_value={"matches": [], "found": False}):
                search_well_data("well name")

        ingest.assert_called_once_with(report_path, structured_only=True)

    def test_all_documents_scope_does_not_select_or_reindex_active_file(self):
        with patch("tools.well_search.get_active_document") as get_active, \
             patch("tools.well_search.list_documents") as list_docs, \
             patch("tools.well_search.ingest_document") as ingest, \
             patch("tools.well_search.search_structured_data", return_value={"matches": [], "found": False}) as search:
            search_well_data("compare reports", all_documents=True)

        search.assert_called_once_with("compare reports", None, None)
        get_active.assert_not_called()
        list_docs.assert_not_called()
        ingest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
