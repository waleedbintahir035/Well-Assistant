"""Tests for exact, source-linked SQLite well-data queries."""

import tempfile
import unittest
from pathlib import Path

from rag.structured_store import replace_document
from rag.well_data_search import search_structured_data


def record(source, section, name, data, page=1):
    """Build one normalized record fixture with source citation fields."""
    return {
        "source_document": source,
        "source_path": f"{source}",
        "page_number": page,
        "section": section,
        "record_type": "table_row",
        "record_number": 1,
        "record_name": name,
        "data": data,
        "raw_values": data,
        "source_text": f"{section} {name} {data}",
        "needs_review": False,
        "review_reason": None,
    }


class WellDataSearchTests(unittest.TestCase):
    """Check counts, field searches, and missing-section reporting."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "well.sqlite3"
        records = [
            record("report.docx", "Solid Base", "Bridge Plug 1", {"md_top": 6400, "md_base": 6420}),
            record("report.docx", "Solid Base", "Bridge Plug 2", {"md_top": 6500, "md_base": 6520}, 2),
            record("report.docx", "Solid Base", "Cement Retainer 1", {"md_top": 6200, "md_base": 6300}, 3),
            record("report.docx", "PBR", "PBR Setting Tool", {"setting_depth": 6000}, 4),
            record("report.docx", "Formation", "Formation 3", {"type": "Oil", "md_top": 6561.7}, 5),
            record("report.docx", "Hole Casing Data", "Production Liner", {"casing_size": 7, "md_top": 5000}, 6),
        ]
        replace_document({
            "source_path": "report.docx",
            "source_document": "report.docx",
            "sha256": "hash-report",
            "present_sections": ["PBR", "Solid Base", "Formation", "Hole Casing Data"],
            "missing_sections": ["Section Mill", "Perforation"],
            "records": records,
        }, "docx", self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_count_counts_matching_bridge_plugs_not_all_pbr_rows(self):
        """Count only matching bridge-plug records within the PBR section."""
        result = search_structured_data("How many bridge plugs are recorded?", db_path=self.db_path)
        self.assertEqual(result["count"], 2)
        self.assertEqual(len(result["matches"]), 2)
        self.assertEqual(result["matches"][0]["source_document"], "report.docx")

    def test_md_top_query_returns_page_citation_and_exact_fields(self):
        """Find the named plug and keep its exact measured-depth values and page."""
        result = search_structured_data("MD Top and MD Base of Bridge Plug 1", db_path=self.db_path)
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["matches"][0]["data"]["md_top"], 6400)
        self.assertEqual(result["matches"][0]["page_number"], 1)

    def test_missing_section_query_reports_document_gaps(self):
        """Return section-coverage metadata for questions about missing information."""
        result = search_structured_data("What information is missing?", db_path=self.db_path)
        self.assertEqual(result["documents"][0]["missing_sections"], ["Section Mill", "Perforation"])

    def test_queries_can_return_records_from_multiple_documents(self):
        """Keep each source distinct when exact questions span multiple reports."""
        second = record("other.pdf", "Solid Base", "Bridge Plug 1", {"md_top": 7000, "md_base": 7020})
        replace_document({
            "source_path": "other.pdf", "source_document": "other.pdf", "sha256": "hash-other",
            "present_sections": ["PBR"], "missing_sections": [], "records": [second],
        }, "pdf", self.db_path)

        result = search_structured_data("How many bridge plugs are recorded?", db_path=self.db_path)
        self.assertEqual(result["count"], 3)
        self.assertEqual({item["source_document"] for item in result["matches"]}, {
            "report.docx", "other.pdf",
        })

    def test_applied_section_mill_count_uses_remove_cement_yes_rows_only(self):
        """Count only explicitly applied/removed-cement section-mill table rows."""
        section_mills = [
            record("report.docx", "Section Mill", "Liner A", {"remove_cement": "Yes", "md_top": 100}),
            record("report.docx", "Section Mill", "Liner B", {"remove_cement": "No", "md_top": 200}, 2),
            record("report.docx", "Section Mill", "Liner C", {"md_top": 300}, 3),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Section Mill"], "missing_sections": [], "records": section_mills,
        }, "pdf", self.db_path)

        result = search_structured_data(
            "Section-mill counts marked applied", db_path=self.db_path
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["matches"][0]["record_name"], "Liner A")

    def test_counts_do_not_depend_on_a_section_specific_column(self):
        """A table is counted by its rows, whatever columns it has or what it is called."""
        rows = [
            record("report.docx", "Section Mill", "Mill A", {"remove_cement": "Yes"}),
            record("report.docx", "Section Mill", "Mill B", {"remove_cement": "No"}),
            record("report.docx", "Section Mill", "Casing Row", {"casing_size": 9.625}),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Section Mill"], "missing_sections": [], "records": rows,
        }, "pdf", self.db_path)

        result = search_structured_data("How many section-mill entries are listed?", db_path=self.db_path)
        self.assertEqual(result["count"], 3)

    def test_applied_filter_works_for_any_section_with_a_yes_no_column(self):
        """The 'applied' filter follows the data, not the name of the section."""
        rows = [
            record("report.docx", "Casing Cut", "Cut A", {"remove_cement": "Yes"}),
            record("report.docx", "Casing Cut", "Cut B", {"remove_cement": "No"}, 2),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Casing Cut"], "missing_sections": [], "records": rows,
        }, "pdf", self.db_path)

        result = search_structured_data("How many casing cut entries were applied?", db_path=self.db_path)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["matches"][0]["record_name"], "Cut A")

    def test_section_mill_md_top_comparison_filters_numeric_depths(self):
        """Apply generic numeric MD-top comparisons without matching the threshold as text."""
        rows = [
            record("report.docx", "Section Mill", "Mill 1", {"remove_cement": "Yes", "md_top": 9555}),
            record("report.docx", "Section Mill", "Mill 2", {"remove_cement": "Yes", "md_top": 13932}, 2),
            record("report.docx", "Section Mill", "Mill 3", {"remove_cement": "Yes", "md_top_ft": 15022}, 3),
            record("report.docx", "Section Mill", "Mill 4", {"remove_cement": "Yes", "md_top": None}, 4),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Section Mill"], "missing_sections": [], "records": rows,
        }, "pdf", self.db_path)

        result = search_structured_data(
            "Find those section mills which have MDtop greater than 10000", db_path=self.db_path
        )
        self.assertEqual([item["record_name"] for item in result["matches"]], ["Mill 2", "Mill 3"])

    def test_solid_plug_term_retrieves_records_using_indexed_section_and_fields(self):
        """Use the report's own section and record text instead of a plug synonym map."""
        rows = [
            record("report.docx", "Solid Base", "Bismuth Alloy Plug - 1", {
                "plug_type": "Bismuth Alloy Plug - 1", "md_top_ft": 4269,
            }),
            record("report.docx", "Solid Base", "Bismuth Alloy Plug - 2", {
                "plug_type": "Bismuth Alloy Plug - 2", "md_top_ft": 6241,
            }, 2),
            record("report.docx", "PBR", "Setting Tool", {"md_top_ft": 8000}, 3),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Solid Base", "PBR"], "missing_sections": [], "records": rows,
        }, "pdf", self.db_path)

        result = search_structured_data(
            "List all solid plugs with MDtop greater than 6000 too", db_path=self.db_path
        )
        self.assertEqual([item["record_name"] for item in result["matches"]], ["Bismuth Alloy Plug - 2"])

    def test_numeric_comparison_works_for_a_different_report_section_and_field(self):
        """Resolve a requested numeric field from any extracted table section."""
        rows = [
            record("report.docx", "Hole Casing Data", "Casing 1", {"casing_size": 9.625}),
            record("report.docx", "Hole Casing Data", "Casing 2", {"casing_size": 13.375}, 2),
        ]
        replace_document({
            "source_path": "report.docx", "source_document": "report.docx", "sha256": "hash-report",
            "present_sections": ["Hole Casing Data"], "missing_sections": [], "records": rows,
        }, "pdf", self.db_path)

        result = search_structured_data(
            "Find casing entries with casing size greater than 10", db_path=self.db_path
        )
        self.assertEqual([item["record_name"] for item in result["matches"]], ["Casing 2"])


if __name__ == "__main__":
    unittest.main()
