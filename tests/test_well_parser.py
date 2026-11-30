"""Tests for cautious well-report record normalization."""

import unittest

from rag.models import DocumentBlock, LoadedDocument
from rag.well_parser import parse_well_document


class WellParserTests(unittest.TestCase):
    """Check normalized values, raw values, units, missing fields, and review flags."""

    def test_casing_and_formation_rows_keep_sources_and_units(self):
        """Normalize common casing and formation headers without losing raw cells."""
        document = LoadedDocument(
            source_name="well-report.docx",
            source_path="well-report.docx",
            file_type="docx",
            sha256="abc123",
            blocks=[
                DocumentBlock(
                    source_name="well-report.docx",
                    source_path="well-report.docx",
                    block_type="table",
                    text="Casing table",
                    section="Hole Casing Data",
                    headers=["Casing", "Hole Size", "Casing Size", "MD Top", "MD Base", "TOC", "Unit"],
                    rows=[["Surface Casing", "28.00", "24.00", "30.00", "1000.00", "500.00", "FT"]],
                ),
                DocumentBlock(
                    source_name="well-report.docx",
                    source_path="well-report.docx",
                    block_type="table",
                    text="Formation table",
                    section="Formation",
                    page_number=2,
                    headers=["Formation Name", "MD Top", "Type", "Show", "Unit"],
                    rows=[["Formation 3", "6561.70", "Oil", "Yes", "FT"]],
                ),
            ],
        )

        parsed = parse_well_document(document)
        casing, formation = parsed["records"]
        self.assertEqual(casing["data"]["hole_size"], 28)
        self.assertEqual(casing["data"]["casing_size"], 24)
        self.assertEqual(casing["data"]["md_base"], 1000)
        self.assertEqual(casing["data"]["toc"], 500)
        self.assertEqual(casing["data"]["unit"], "FT")
        self.assertEqual(casing["raw_values"]["Hole Size"], "28.00")
        self.assertEqual(formation["data"]["formation_name"], "Formation 3")
        self.assertEqual(formation["data"]["type"], "Oil")
        self.assertEqual(formation["page_number"], 2)
        self.assertEqual(parsed["present_sections"], ["Hole Casing Data", "Formation"])
        self.assertEqual(parsed["missing_sections"], [])

    def test_unclear_measurements_keep_original_value_and_need_review(self):
        """Preserve unclear values verbatim instead of replacing them with guesses."""
        document = LoadedDocument(
            source_name="partial.pdf",
            source_path="partial.pdf",
            file_type="pdf",
            sha256="def456",
            blocks=[DocumentBlock(
                source_name="partial.pdf",
                source_path="partial.pdf",
                block_type="table",
                text="Casing row",
                section="Hole Casing Data",
                page_number=1,
                headers=["Casing", "MD Top", "MD Base"],
                rows=[["Production Liner", "unclear", ""]],
            )],
        )

        record = parse_well_document(document)["records"][0]
        self.assertEqual(record["data"]["md_top"], "unclear")
        self.assertIsNone(record["data"]["md_base"])
        self.assertEqual(record["raw_values"]["MD Top"], "unclear")
        self.assertTrue(record["needs_review"])
        self.assertTrue(parse_well_document(document)["review_items"])

    def test_unknown_sections_and_fields_are_preserved(self):
        """Keep dynamic headings, arbitrary columns, parsed values, and raw fields."""
        document = LoadedDocument(
            source_name="well.pdf", source_path="well.pdf", file_type="pdf", sha256="xyz",
            blocks=[
                DocumentBlock(
                    source_name="well.pdf", source_path="well.pdf", block_type="heading",
                    text="Subsea Barrier Verification", section="Subsea Barrier Verification",
                ),
                DocumentBlock(
                    source_name="well.pdf", source_path="well.pdf", block_type="table",
                    text="Barrier table", section="Subsea Barrier Verification",
                    headers=["Barrier Component", "Differential Pressure (psi)", "Test Passed"],
                    rows=[["Annular Element", "1,250 psi", "true"]],
                ),
                DocumentBlock(
                    source_name="well.pdf", source_path="well.pdf", block_type="table",
                    text="Unknown values table", section="Subsea Barrier Verification",
                    headers=["Unmapped Property", "Nested Value"],
                    rows=[["alpha", "[1, 2, 3]"]],
                ),
            ],
        )

        parsed = parse_well_document(document)
        self.assertEqual(len(parsed["records"]), 2)
        self.assertEqual(parsed["present_sections"], ["Subsea Barrier Verification"])
        self.assertEqual(parsed["missing_sections"], [])
        self.assertEqual(parsed["records"][0]["data"]["barrier_component"], "Annular Element")
        self.assertEqual(parsed["records"][0]["data"]["differential_pressure_psi"], 1250)
        self.assertIs(parsed["records"][0]["data"]["test_passed"], True)
        self.assertEqual(parsed["records"][1]["data"]["unmapped_property"], "alpha")
        self.assertEqual(parsed["records"][1]["data"]["nested_value"], [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
