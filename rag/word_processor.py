"""Extract Word paragraphs, headings, and tables in their document order."""

from io import BytesIO

from .errors import DocumentProcessingError
from .heading_detection import is_heading_text
from .image_ocr import ocr_image, tesseract_status
from .models import DocumentBlock
from .pdf_processor import detect_section
from .table_extractor import extract_table, table_to_text


def _is_bold(paragraph):
    """True when every visible run is bold (directly or via its style)."""
    runs = [run for run in paragraph.runs if run.text.strip()]
    if not runs:
        return False
    style_bold = bool(paragraph.style is not None and paragraph.style.font.bold)
    return all(run.bold or (run.bold is None and style_bold) for run in runs)


def _next_block_is_table(element):
    """True when the next non-empty body element is a table (i.e. a caption)."""
    sibling = element.getnext()
    while sibling is not None:
        tag = sibling.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            return True
        if tag == "p" and "".join(sibling.itertext()).strip():
            return False
        sibling = sibling.getnext()
    return False


def extract_docx(content, source_name, source_path):
    """Read DOCX paragraph/table elements while carrying headings forward as sections."""
    try:
        from docx import Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as error:
        raise DocumentProcessingError("Install python-docx to read Word reports.") from error

    try:
        document = Document(BytesIO(content))
        blocks = []
        active_section = None
        table_index = 0
        ocr_available, ocr_error = tesseract_status()
        for child in document.element.body.iterchildren():
            if isinstance(child, CT_P):
                paragraph = Paragraph(child, document)
                text = paragraph.text.strip()
                if not text:
                    continue
                detected = detect_section(text)
                style = getattr(paragraph.style, "name", "") or ""
                is_heading = (
                    style.casefold().startswith("heading")
                    or (is_heading_text(text) and (
                        active_section is None or len(text.split()) >= 3 or text.endswith(":")
                        # Layout signals, not vocabulary: many generated reports
                        # title each table with plain bold text ("Bridge Plug")
                        # rather than a Word Heading style. Without these, such
                        # a table was filed under the previous heading.
                        or _is_bold(paragraph)
                        or _next_block_is_table(child)
                    ))
                    or (detected and len(text.split()) <= 6 and not text.endswith((".", "?", "!")))
                )
                if is_heading:
                    active_section = text.rstrip(":").strip()
                blocks.append(DocumentBlock(
                    source_name=source_name,
                    source_path=source_path,
                    block_type="heading" if is_heading else "paragraph",
                    text=text,
                    section=active_section,
                ))
            elif isinstance(child, CT_Tbl):
                table_index += 1
                table = Table(child, document)
                extracted = extract_table(
                    [[cell.text for cell in row.cells] for row in table.rows],
                    table_index,
                )
                text = table_to_text(extracted["headers"], extracted["rows"])
                blocks.append(DocumentBlock(
                    source_name=source_name,
                    source_path=source_path,
                    block_type="table",
                    text=text,
                    section=active_section,
                    table_index=table_index,
                    headers=extracted["headers"],
                    rows=extracted["rows"],
                    needs_review=extracted["needs_review"],
                    review_reason="Table header could not be identified confidently" if extracted["needs_review"] else None,
                ))
        for part in document.part.related_parts.values():
            if not getattr(part, "content_type", "").startswith("image/"):
                continue
            if not ocr_available:
                image_text = ""
                warning = ocr_error
            else:
                try:
                    from PIL import Image
                    image = Image.open(BytesIO(part.blob))
                    image_text = ocr_image(image)
                    warning = None
                except Exception as error:
                    image_text = ""
                    warning = str(error)
            blocks.append(DocumentBlock(
                source_name=source_name,
                source_path=source_path,
                block_type="image_ocr",
                text=image_text or "[Embedded image]",
                section="Embedded Images",
                extraction_method="image_ocr",
                warning=warning,
            ))
    except DocumentProcessingError:
        raise
    except Exception as error:
        raise DocumentProcessingError(f"Could not read DOCX '{source_name}': {error}") from error

    if not blocks:
        raise DocumentProcessingError(f"DOCX '{source_name}' contains no paragraphs or tables.")
    return blocks
