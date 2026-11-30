"""End-to-end tests for user-triggered dynamic report extraction."""

import json
import tempfile
import unittest
from pathlib import Path
from io import BytesIO
from unittest.mock import patch

from docx import Document
from PIL import Image

from rag.extraction import extract_uploaded_well_data
from rag.indexer import store_uploaded_document
from tests.test_document_processing import make_text_pdf


class DynamicExtractionTests(unittest.TestCase):
    """Verify file selection, flexible fields, source metadata, and exports."""

    def test_docx_extracts_unknown_heading_fields_and_original_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docx = Document()
            docx.add_heading("Subsea Barrier Verification", level=1)
            table = docx.add_table(rows=1, cols=3)
            for cell, value in zip(table.rows[0].cells, [
                "Barrier Component", "Differential Pressure (psi)", "Test Passed",
            ]):
                cell.text = value
            row = table.add_row().cells
            for cell, value in zip(row, ["Annular Element", "1,250 psi", "true"]):
                cell.text = value
            docx.add_heading("Downhole Fluid Sampling", level=2)
            second_table = docx.add_table(rows=1, cols=2)
            second_table.rows[0].cells[0].text = "Sample ID"
            second_table.rows[0].cells[1].text = "Gas Ratio"
            second_row = second_table.add_row().cells
            second_row[0].text = "S-1"
            second_row[1].text = "0.35"
            path = root / "new-format.docx"
            docx.save(path)

            result = extract_uploaded_well_data(
                path.name, documents_dir=root, exports_dir=root / "exports"
            )

        payload = json.loads(result["extracted_json"])
        self.assertEqual(payload["document"]["name"], "new-format.docx")
        section = payload["sections"][0]
        self.assertEqual(section["name"], "Subsea Barrier Verification")
        record = section["content"][0]["rows"][0]
        self.assertEqual(record["normalized"]["differential_pressure_psi"], 1250)
        self.assertEqual(record["normalized"]["test_passed"], True)
        self.assertEqual(record["values"]["Differential Pressure (psi)"], "1,250 psi")
        self.assertEqual(record["source"]["row_number"], 1)
        self.assertEqual(payload["sections"][1]["name"], "Downhole Fluid Sampling")
        self.assertEqual(
            payload["sections"][1]["content"][0]["rows"][0]["normalized"]["gas_ratio"],
            0.35,
        )

    def test_pdf_extracts_dynamic_headings_and_paragraphs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "custom.pdf").write_bytes(make_text_pdf([
                "WELL INTEGRITY ENVELOPE",
                "Pressure test was recorded at 1,250 psi.",
            ]))

            result = extract_uploaded_well_data(
                "custom.pdf", documents_dir=root, exports_dir=root / "exports"
            )

        payload = json.loads(result["extracted_json"])
        self.assertEqual(payload["sections"][0]["name"], "WELL INTEGRITY ENVELOPE")
        self.assertEqual(
            payload["sections"][0]["content"][0]["text"],
            "Pressure test was recorded at 1,250 psi.",
        )
        self.assertEqual(payload["sections"][0]["content"][0]["source"]["page_number"], 1)

    def test_active_upload_is_selected_when_multiple_documents_are_present(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, heading in (("older.pdf", "OLDER REPORT"), ("active.pdf", "ACTIVE REPORT")):
                store_uploaded_document(name, make_text_pdf([heading, "Pressure test record."]), root)

            with patch("rag.extraction.get_active_document", return_value="active.pdf"):
                result = extract_uploaded_well_data(
                    documents_dir=root, exports_dir=root / "exports"
                )

        payload = json.loads(result["extracted_json"])
        self.assertEqual(payload["document"]["name"], "active.pdf")
        self.assertEqual(payload["sections"][0]["name"], "ACTIVE REPORT")

    def test_scanned_pdf_text_is_included_and_flagged_for_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scan.pdf").write_bytes(make_text_pdf([]))
            with patch("rag.pdf_processor.tesseract_status", return_value=(True, None)), \
                 patch("rag.pdf_processor._ocr_page", return_value="BARRIER TEST\nPressure: 850 psi"):
                result = extract_uploaded_well_data(
                    "scan.pdf", documents_dir=root, exports_dir=root / "exports"
                )

        payload = json.loads(result["extracted_json"])
        self.assertEqual(payload["sections"][0]["name"], "BARRIER TEST")
        self.assertTrue(any("OCR text was extracted" in item["message"] for item in payload["warnings"]))

    def test_docx_image_labels_are_ocr_extracted_with_schematic_warning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image_bytes = BytesIO()
            Image.new("RGB", (8, 8), "white").save(image_bytes, format="PNG")
            docx = Document()
            docx.add_heading("Well Schematic", level=1)
            docx.add_picture(BytesIO(image_bytes.getvalue()))
            docx.save(root / "schematic.docx")

            with patch("rag.word_processor.tesseract_status", return_value=(True, None)), \
                 patch("rag.word_processor.ocr_image", return_value="Barrier A -> Barrier B"):
                result = extract_uploaded_well_data(
                    "schematic.docx", documents_dir=root, exports_dir=root / "exports"
                )

        payload = json.loads(result["extracted_json"])
        image_section = next(section for section in payload["sections"] if section["name"] == "Embedded Images")
        self.assertEqual(image_section["content"][0]["text"], "Barrier A -> Barrier B")
        self.assertTrue(any("schematic geometry" in item["message"].casefold() for item in payload["warnings"]))

    def test_large_extraction_is_saved_as_downloadable_json(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docx = Document()
            docx.add_heading("Unknown Test Notes", level=1)
            docx.add_paragraph("Pressure observation. " * 1600)
            docx.save(root / "large.docx")

            result = extract_uploaded_well_data(
                "large.docx", documents_dir=root, exports_dir=root / "exports"
            )

            saved = Path(result["saved_artifact"])
            self.assertTrue(saved.exists())
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["document"]["name"], "large.docx")
            self.assertEqual(result["download_content"], saved.read_text(encoding="utf-8"))

    def test_extraction_without_an_active_upload_returns_clear_error(self):
        with tempfile.TemporaryDirectory() as temporary, patch(
            "rag.extraction.get_active_document", return_value=None
        ):
            with self.assertRaisesRegex(ValueError, "Upload a PDF or DOCX"):
                extract_uploaded_well_data(documents_dir=temporary)


if __name__ == "__main__":
    unittest.main()
