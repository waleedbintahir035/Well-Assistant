"""Tests for local PDF and Word report extraction."""

import io
import unittest
from unittest.mock import patch

from docx import Document

from rag.document_loader import load_document_bytes
from rag.errors import DocumentProcessingError


def make_text_pdf(lines):
    """Build a small one-page PDF fixture containing selectable text."""
    commands = ["BT", "/F1 12 Tf", "50 780 Td"]
    for index, line in enumerate(lines):
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if index:
            commands.append("0 -18 Td")
        commands.append(f"({safe}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode())
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode()
    )
    return bytes(pdf)


class DocumentProcessingTests(unittest.TestCase):
    """Verify supported formats preserve text, tables, sections, and locations."""

    def test_pdf_text_keeps_page_number_and_section(self):
        """Extract searchable PDF text and keep its page and detected section."""
        report = load_document_bytes(
            make_text_pdf(["Well Schematic", "Hole Casing Data", "Surface Casing"]),
            "sample.pdf",
        )

        self.assertEqual(report.file_type, "pdf")
        self.assertTrue(any(block.page_number == 1 for block in report.blocks))
        casing = next(block for block in report.blocks if block.text == "Surface Casing")
        self.assertEqual(casing.section, "Hole Casing Data")

    def test_pdf_plain_title_case_values_do_not_become_sections(self):
        """Do not mistake ordinary field/value lines for visually marked headings."""
        report = load_document_bytes(
            make_text_pdf(["Block / Field BARONIA", "Operator PETRONAS CARIGALI"]),
            "daily-report.pdf",
        )

        self.assertFalse(any(block.block_type == "heading" for block in report.blocks))
        self.assertTrue(all(block.block_type == "paragraph" for block in report.blocks))

    def test_docx_preserves_heading_and_table_cells(self):
        """Extract DOCX headings and table rows without flattening cell labels."""
        document = Document()
        document.add_heading("Hole Casing Data", level=1)
        table = document.add_table(rows=1, cols=3)
        table.rows[0].cells[0].text = "Casing"
        table.rows[0].cells[1].text = "MD Top"
        table.rows[0].cells[2].text = "MD Base"
        row = table.add_row().cells
        row[0].text = "Production Liner"
        row[1].text = "6,561.7 FT"
        row[2].text = "8,200 FT"
        buffer = io.BytesIO()
        document.save(buffer)

        report = load_document_bytes(buffer.getvalue(), "sample.docx")
        extracted = next(block for block in report.blocks if block.block_type == "table")
        self.assertEqual(extracted.section, "Hole Casing Data")
        self.assertEqual(extracted.headers, ["Casing", "MD Top", "MD Base"])
        self.assertEqual(extracted.rows[0][1], "6,561.7 FT")
        self.assertIsNone(extracted.page_number)

    def test_empty_unsupported_and_wrong_signature_files_fail_clearly(self):
        """Reject empty, unsupported, and mislabeled uploads with useful errors."""
        cases = [
            (b"", "empty.pdf", "empty"),
            (b"data", "report.txt", "Only PDF and DOCX"),
            (b"not a pdf", "report.pdf", "not a valid PDF"),
        ]
        for content, filename, message in cases:
            with self.subTest(filename=filename), self.assertRaisesRegex(
                DocumentProcessingError, message
            ):
                load_document_bytes(content, filename)

    def test_scanned_pdf_page_uses_local_ocr_fallback(self):
        """Route a page without selectable text through the local OCR adapter."""
        with patch("rag.pdf_processor.tesseract_status", return_value=(True, None)), \
             patch("rag.pdf_processor._ocr_page", return_value="Formation\nOil sand") as ocr:
            report = load_document_bytes(make_text_pdf([]), "scan.pdf")

        ocr.assert_called_once()
        self.assertTrue(any("Oil sand" in block.text for block in report.blocks))

    def test_scanned_pdf_without_tesseract_returns_warning_instead_of_failure(self):
        """Keep selectable report content extractable when local OCR is unavailable."""
        with patch("rag.pdf_processor.tesseract_status", return_value=(False, "Install Tesseract.")):
            report = load_document_bytes(make_text_pdf([]), "scan.pdf")

        warning = next(block for block in report.blocks if block.warning)
        self.assertIn("OCR skipped on PDF page 1", warning.warning)
        self.assertEqual(warning.page_number, 1)

    def test_runtime_ocr_failure_is_kept_as_warning(self):
        """Continue extraction if Tesseract disappears after the availability check."""
        with patch("rag.pdf_processor.tesseract_status", return_value=(True, None)), \
             patch("rag.pdf_processor._ocr_page", side_effect=RuntimeError("tesseract missing")):
            report = load_document_bytes(make_text_pdf([]), "scan.pdf")

        warning = next(block for block in report.blocks if block.warning)
        self.assertIn("OCR failed on PDF page 1", warning.warning)


if __name__ == "__main__":
    unittest.main()
