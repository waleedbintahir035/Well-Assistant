"""Extract page text and tables from searchable or scanned PDF reports."""

from concurrent.futures import ThreadPoolExecutor
import logging
from io import BytesIO
import re
from statistics import median

from .errors import DocumentProcessingError, OcrUnavailableError
from .heading_detection import is_heading_text
from .image_ocr import ocr_image, tesseract_status
from .image_prep import clean_for_ocr, render_scale
from .page_vision import indexing_enabled, noise_score, poor_text, read_page_bytes
from .models import DocumentBlock
from .table_extractor import extract_table, table_to_text

log = logging.getLogger(__name__)


def extract_pdf(content, source_name, source_path, progress_callback=None):
    """Extract ordered text, tables, page numbers, and section headings from PDF bytes."""
    try:
        import pdfplumber
    except ImportError as error:
        raise DocumentProcessingError("Install pdfplumber to read PDF reports.") from error

    blocks = []
    active_section = None
    ocr_available, ocr_error = tesseract_status()
    vision_on = indexing_enabled()
    vision_pool = ThreadPoolExecutor(max_workers=4) if vision_on else None
    vision_jobs = []  # (page_number, first_block, end_block, section, future)
    try:
        with pdfplumber.open(BytesIO(content)) as pdf:
            if not pdf.pages:
                raise DocumentProcessingError("The PDF contains no pages.")
            page_furniture = _page_furniture(pdf)
            for page_number, page in enumerate(pdf.pages, start=1):
                # Many generated reports fake bold by drawing each glyph twice,
                # which extracts as "BBaarrrriieerrss". Drop the duplicates.
                page = page.dedupe_chars()
                text = (page.extract_text() or "").strip()
                # find_tables() is what extract_tables() calls internally and
                # returns identical row data, but also exposes each table's
                # bounding box - needed below to assign the heading that
                # actually precedes each table, instead of whichever heading
                # happened to be last on the page (see heading_timeline).
                table_objects = page.find_tables()
                tables = [
                    _strip_furniture_from_cells(table_object.extract(), page_furniture)
                    for table_object in table_objects
                ]
                line_styles = _extract_line_styles(page)
                page_ocr_used = False
                page_ocr_warning = None
                if not text and not tables:
                    page_ocr_used = True
                    if ocr_available:
                        try:
                            text = _ocr_page(content, page_number)
                        except Exception as error:
                            page_ocr_warning = (
                                f"OCR failed on PDF page {page_number}; continuing without scanned-page text: {error}"
                            )
                    else:
                        page_ocr_warning = f"OCR skipped on PDF page {page_number}: {ocr_error}"
                    if page_ocr_warning:
                        blocks.append(DocumentBlock(
                            source_name=source_name,
                            source_path=source_path,
                            block_type="paragraph",
                            text="",
                            section=active_section,
                            page_number=page_number,
                            extraction_method="ocr",
                            warning=page_ocr_warning,
                        ))

                # Snapshot the section carried in from earlier pages, and build a
                # top-to-bottom timeline of heading positions on this page. A table
                # whose own text doesn't self-identify its section (most don't -
                # their headers/rows are just values, not the section name) needs
                # whichever heading actually precedes it on the page: text lines
                # and tables are extracted in two separate passes below, so without
                # this timeline every such table on the page would silently fall
                # back to the LAST heading found anywhere on the page, regardless
                # of which heading it actually sits under.
                section_before_page = active_section
                heading_timeline = []
                if not page_ocr_used:
                    try:
                        position_lines = [
                            item for item in page.extract_text_lines(return_chars=False)
                            if item.get("text", "").strip()
                            and _furniture_key(item["text"]) not in page_furniture
                        ]
                    except Exception:
                        position_lines = []
                    position_texts = [item["text"].strip() for item in position_lines]
                    for line_index, line in enumerate(position_texts):
                        following_lines = position_texts[line_index + 1:line_index + 4]
                        if _classify_line(line, following_lines, line_styles)[0]:
                            heading_timeline.append((position_lines[line_index]["top"], line.rstrip(":").strip()))

                vision_future = None
                if vision_on and not tables and poor_text(text):
                    # Handwriting and heavy noise defeat OCR: a vision model reads
                    # the page image instead (cached; results are merged below).
                    vision_future = vision_pool.submit(read_page_bytes, content, source_name, page_number)
                    page_ocr_used = True
                first_block = len(blocks)

                page_lines = [
                    line.strip() for line in text.splitlines()
                    if line.strip() and _furniture_key(line) not in page_furniture
                ]
                for line_index, line in enumerate(page_lines):
                    following_lines = page_lines[line_index + 1:line_index + 4]
                    is_heading, _ = _classify_line(line, following_lines, line_styles)
                    if is_heading:
                        active_section = line.rstrip(":").strip()
                    blocks.append(DocumentBlock(
                        source_name=source_name,
                        source_path=source_path,
                        block_type="heading" if is_heading else "paragraph",
                        text=line,
                        section=active_section,
                        page_number=page_number,
                        extraction_method="ocr" if page_ocr_used else "text",
                    ))

                for table_index, (raw_rows, table_object) in enumerate(zip(tables, table_objects), start=1):
                    table = extract_table(raw_rows, table_index)
                    table_text = table_to_text(table["headers"], table["rows"])
                    detected = detect_section(table_text)
                    section = detected or _section_at_position(
                        heading_timeline, table_object.bbox[1], section_before_page
                    )
                    blocks.append(DocumentBlock(
                        source_name=source_name,
                        source_path=source_path,
                        block_type="table",
                        text=table_text,
                        section=section,
                        page_number=page_number,
                        table_index=table_index,
                        headers=table["headers"],
                        rows=table["rows"],
                        needs_review=table["needs_review"],
                        review_reason="Table header could not be identified confidently" if table["needs_review"] else None,
                    ))

                if not page_ocr_used:
                    for image_index, image_info in enumerate(page.images, start=1):
                        if not ocr_available:
                            image_text = ""
                            warning = ocr_error
                        else:
                            try:
                                image = page.crop((
                                    image_info["x0"], image_info["top"],
                                    image_info["x1"], image_info["bottom"],
                                )).to_image(resolution=200).original
                                image_text = ocr_image(image)
                                warning = None
                            except Exception as error:
                                image_text = ""
                                warning = str(error)
                        blocks.append(DocumentBlock(
                            source_name=source_name,
                            source_path=source_path,
                            block_type="image_ocr",
                            text=image_text or f"[Embedded image {image_index}]",
                            section=active_section or "Embedded Images",
                            page_number=page_number,
                            extraction_method="image_ocr",
                            warning=warning,
                        ))
                if vision_future is not None:
                    vision_jobs.append((page_number, first_block, len(blocks), active_section, vision_future))
                if progress_callback:
                    progress_callback(
                        5 + int(50 * page_number / len(pdf.pages)),
                        "Parsing PDF",
                        f"Page {page_number} of {len(pdf.pages)}",
                    )
    except DocumentProcessingError:
        raise
    except Exception as error:
        raise DocumentProcessingError(f"Could not read PDF '{source_name}': {error}") from error
    finally:
        if vision_pool is not None:
            vision_pool.shutdown(wait=False)

    # Swap in the vision readings, last page first so earlier block positions stay valid.
    for page_number, first, end, section, future in reversed(vision_jobs):
        try:
            reading = future.result()
        except Exception as error:
            log.warning("Page image reading failed for page %s; keeping OCR text: %s", page_number, error)
            continue
        lines = [line.strip() for line in (reading or "").splitlines() if line.strip()]
        if not lines:
            continue
        blocks[first:end] = [
            DocumentBlock(
                source_name=source_name,
                source_path=source_path,
                block_type="paragraph",
                text=line,
                section=section,
                page_number=page_number,
                extraction_method="ocr",
            )
            for line in lines
        ]

    if not blocks:
        raise DocumentProcessingError(f"PDF '{source_name}' contains no extractable text or tables.")
    return blocks


def detect_section(text):
    """Return a known well-report section when a heading appears in text."""
    normalized = " ".join(text.casefold().replace("/", " ").split())
    aliases = (
        ("Well Schematic", ("well schematic",)),
        ("Hole Casing Data", ("hole casing data", "casing data")),
        ("Formation", ("formation", "formations")),
        ("Section Mill", ("section mill",)),
        ("PBR", ("pbr", "polished bore receptacle")),
        ("Perforation", ("perforation", "perforations")),
        ("Solid Base", ("solid base",)),
        ("CBL/VDL", ("cbl vdl", "cbl", "vdl")),
        ("Casing Punch", ("casing punch",)),
        ("Fluid Base", ("fluid base",)),
    )
    for section, labels in aliases:
        if any(label in normalized for label in labels):
            return section
    return None


def _furniture_key(line):
    """Compare lines ignoring case, spacing and numbers ("Page 3 of 9")."""
    return re.sub(r"\d+", "#", " ".join(line.casefold().split()))


def _page_furniture(pdf):
    """Find running headers/footers: lines in the top or bottom band of the
    page that repeat on most pages (letterheads, dates, "Page N of M").

    They carry no report content, so they're kept out of text chunks, never
    treated as section headings, and stripped from table cells they bleed
    into. Requires repetition across pages, so a real heading that happens
    to sit near the top of one page is unaffected.
    """
    counts = {}
    pages_with_text = 0
    for page in pdf.pages:
        try:
            lines = page.dedupe_chars().extract_text_lines(return_chars=False)
        except Exception:
            continue
        height = float(page.height or 0) or 1.0
        keys = {
            _furniture_key(item["text"]) for item in lines
            if item.get("text", "").strip()
            and (item["top"] < height * 0.12 or item["bottom"] > height * 0.9)
        }
        if lines:
            pages_with_text += 1
        for key in keys:
            counts[key] = counts.get(key, 0) + 1
    if pages_with_text < 3:
        return set()
    threshold = max(3, -(-pages_with_text * 6 // 10))
    return {key for key, count in counts.items() if count >= threshold and len(key) >= 6}


def _strip_furniture_from_cells(raw_rows, page_furniture):
    """Remove header/footer fragments that a table cell absorbed from above it.

    Only removes a line when the cell has other lines too, so a cell is never
    emptied, and only fragments of at least 6 characters.
    """
    if not page_furniture:
        return raw_rows
    cleaned = []
    for row in raw_rows:
        new_row = []
        for cell in row:
            if isinstance(cell, str) and "\n" in cell:
                lines = cell.split("\n")
                kept = [
                    line for line in lines
                    if len(_furniture_key(line)) < 6
                    or not any(_furniture_key(line) in furniture for furniture in page_furniture)
                ]
                cell = "\n".join(kept) if kept else cell
            new_row.append(cell)
        cleaned.append(new_row)
    return cleaned


def _classify_line(line, following_lines, line_styles):
    """Return (is_heading, detected_section) for one text line.

    Shared by the page's text-line pass (which emits heading/paragraph
    blocks in original reading order) and its position-aware pass (which
    only needs to know where each heading sits, to attribute tables
    correctly - see heading_timeline in extract_pdf). Both must classify an
    identical line of text the same way, so this logic lives in one place.
    """
    detected = detect_section(line)
    table_header_line = _looks_like_table_header_line(line, following_lines)
    is_heading = bool(
        (is_heading_text(line) and not table_header_line and (
            line.isupper()
            or line.endswith(":")
            or _is_numbered_heading(line)
            or line_styles.get(line.casefold(), False)
        ))
        or (detected and not table_header_line and len(line.split()) <= 6
            and not line.endswith((".", "?", "!")))
    )
    return is_heading, detected


def _section_at_position(heading_timeline, top, default):
    """Return whichever heading's section was active at this vertical position."""
    section = default
    for heading_top, heading_section in heading_timeline:
        if heading_top >= top:
            break
        section = heading_section
    return section


def _looks_like_table_header_line(line, following_lines):
    """Avoid treating an uppercase table header as a new document section."""
    words = re.findall(r"[A-Za-z]+", line)
    if len(words) < 3 or sum(word.isupper() for word in words) < 3:
        return False
    numeric_rows = sum(
        bool(re.search(r"(?<![A-Za-z])[+-]?\d[\d,.]*(?![A-Za-z])", candidate))
        for candidate in following_lines
    )
    return numeric_rows >= 2


def _extract_line_styles(page):
    """Mark PDF lines that stand out by font size or weight on their page."""
    try:
        lines = page.extract_text_lines(return_chars=True)
        page_sizes = [float(char["size"]) for char in page.chars if char.get("size")]
    except Exception:
        return {}
    if not page_sizes:
        return {}
    typical_size = median(page_sizes)
    styles = {}
    for line in lines:
        chars = line.get("chars", [])
        if not chars:
            continue
        sizes = [float(char["size"]) for char in chars if char.get("size")]
        bold = any(
            re.search(r"bold|demi|semibold", char.get("fontname", ""), re.IGNORECASE)
            for char in chars
        )
        if bold or (sizes and median(sizes) >= typical_size * 1.12):
            styles[line.get("text", "").strip().casefold()] = True
    return styles


def _is_numbered_heading(line):
    """Recognize numbered report titles even when their font style is ordinary."""
    return bool(re.match(r"^\s*\d+(?:\.\d+)*[.)]?\s+\D", line))


def _text_quality(text):
    """Higher is better: many words, few stray symbols."""
    return len(text.split()) * (1.0 - min(1.0, noise_score(text) * 5))


def _ocr_page(content, page_number):
    """Use local PyMuPDF and Tesseract when a PDF page has no selectable text."""
    try:
        import fitz
        import pytesseract
        from PIL import Image
    except ImportError as error:
        raise OcrUnavailableError(
            f"PDF page {page_number} appears scanned; install PyMuPDF, Pillow, and pytesseract, plus the Tesseract OCR application."
        ) from error
    try:
        pdf = fitz.open(stream=content, filetype="pdf")
        page = pdf[page_number - 1]
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        raw_text = pytesseract.image_to_string(Image.open(BytesIO(pixmap.tobytes("png")))).strip()
        if not poor_text(raw_text):
            return raw_text
        # Poor first read: retry at 300 DPI with cleaning (deskew, denoise,
        # threshold) and keep whichever reading looks more like real text.
        scale = render_scale()
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        cleaned = clean_for_ocr(Image.open(BytesIO(pixmap.tobytes("png"))))
        cleaned_text = pytesseract.image_to_string(cleaned).strip()
        return max((raw_text, cleaned_text), key=_text_quality)
    except Exception as error:
        raise OcrUnavailableError(f"OCR failed on PDF page {page_number}: {error}") from error
