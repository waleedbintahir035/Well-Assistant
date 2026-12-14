"""Read scanned pages with a vision model so handwriting is not lost to OCR.

Tesseract cannot read handwriting, and the answer model only ever saw its text.
For the few best-matching pages that are pure scans, the page picture is sent to
Gemini once, the transcription is cached on disk, and it is added to the
evidence as a clearly labelled passage. Used only when Gemini is the chosen
backend; Smart Search and Structured answers never reach this code.
Set PAGE_VISION=off to disable it.
"""

import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

log = logging.getLogger(__name__)

MAX_PAGES_PER_QUESTION = 2
RENDER_DPI = 200
SCANNED_IMAGE_SHARE = 0.6  # a page is a scan when one picture covers this share of it
LABEL = ("[Read from the page image by a vision model, including handwriting. "
         "More reliable than the OCR text for handwritten items.]")

PROMPT = (
    "Transcribe every piece of text on this scanned page exactly as written, in reading order. "
    "Put handwritten text in square brackets like [handwritten: ...]. Copy digits carefully, "
    "and write ? for any character you cannot read. Do not add, explain or guess anything "
    "that is not on the page."
)

_lock = threading.Lock()


def enabled():
    return os.environ.get("PAGE_VISION", "on").strip().lower() not in {"off", "0", "false", "no"}


def _cache_path():
    from .settings import EXTRACTED_DATA_DIR
    return EXTRACTED_DATA_DIR / "page_readings.json"


def _load_cache():
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache):
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def _pdf_path(source_document):
    from .settings import DOCUMENTS_DIR
    path = DOCUMENTS_DIR / str(source_document)
    return path if path.suffix.lower() == ".pdf" and path.is_file() else None


def _is_scan(page):
    """True when the page is essentially one big picture (a scan), even if it carries an OCR text layer."""
    area = page.rect.width * page.rect.height
    if area <= 0:
        return False
    try:
        boxes = page.get_image_info()
    except Exception:
        return False
    return any(
        (min(b["bbox"][2], page.rect.x1) - max(b["bbox"][0], page.rect.x0) > 0)
        and (max(0, min(b["bbox"][2], page.rect.x1) - max(b["bbox"][0], page.rect.x0))
             * max(0, min(b["bbox"][3], page.rect.y1) - max(b["bbox"][1], page.rect.y0))) / area >= SCANNED_IMAGE_SHARE
        for b in boxes
    )


def _render_scanned_page(path, page_number):
    """JPEG bytes of the page if it is a pure scan, else None (path or raw PDF bytes)."""
    import fitz
    from PIL import Image

    pdf = fitz.open(stream=path, filetype="pdf") if isinstance(path, (bytes, bytearray)) else fitz.open(str(path))
    with pdf:
        if not 1 <= page_number <= len(pdf):
            return None
        page = pdf[page_number - 1]
        if not _is_scan(page):
            return None
        scale = RENDER_DPI / 72.0
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        buffer = BytesIO()
        Image.open(BytesIO(pixmap.tobytes("png"))).convert("RGB").save(buffer, "JPEG", quality=85)
        return buffer.getvalue()


def _read(key, render_source, page_number):
    import llm_gemini

    with _lock:
        cached = _load_cache().get(key)
    if cached:
        return cached
    image = _render_scanned_page(render_source, page_number)
    if image is None:
        return None
    text = llm_gemini.read_image(PROMPT, image)
    if text:
        with _lock:
            cache = _load_cache()
            cache[key] = text
            _save_cache(cache)
    return text or None


def read_page(source_document, page_number):
    """Transcription of one scanned page (cached), or None when not applicable."""
    path = _pdf_path(source_document)
    if path is None:
        return None
    return _read(f"{path.name}|{path.stat().st_size}|{page_number}", path, page_number)


def read_page_bytes(content, source_name, page_number):
    """Same as read_page, for a PDF already in memory (used while indexing)."""
    return _read(f"{source_name}|{len(content)}|{page_number}", content, page_number)


def indexing_enabled():
    """Vision reading during indexing needs the switch on and a Gemini key."""
    if not enabled():
        return False
    try:
        import llm_gemini
        return llm_gemini.available()
    except Exception:
        return False


_HANDWRITING_CUES = re.compile(
    r"\b(?:handwrit\w*|hand[- ]written|signature|signed|signatory|initials?|stamp(?:ed)?|"
    r"fax|facsimile|phone|telephone|written\s+(?:by|on|in)|addressed|to\s+whom|who\s+(?:wrote|signed|sent)|"
    r"sender|recipient|scribbled|annotation|annotated|marginal)\b",
    re.IGNORECASE,
)
_PLAIN_PUNCTUATION = set(".,:;()-/%\'\"&+#[]=_*!?$" + chr(176))
NOISE_LIMIT = 0.05  # share of odd characters in the OCR text above which a page is "noisy"


def noise_score(text):
    """Share of non-space characters that are not letters, digits or ordinary punctuation."""
    chars = [c for c in (text or "") if not c.isspace()]
    if not chars:
        return 0.0
    odd = sum(1 for c in chars if not (c.isalnum() or c in _PLAIN_PUNCTUATION))
    return odd / len(chars)


POOR_TEXT_WORDS = 40


GARBLED_LINE_SHARE = 0.12  # a line with this share of odd characters is OCR garbage
GARBLED_LINES_LIMIT = 2


def garbled_lines(text):
    """Number of lines that look like OCR garbage (often handwriting) amid good text."""
    count = 0
    for line in (text or "").splitlines():
        chars = [c for c in line if not c.isspace()]
        if len(chars) < 6:
            continue
        odd = sum(1 for c in chars if not (c.isalnum() or c in _PLAIN_PUNCTUATION))
        if odd / len(chars) >= GARBLED_LINE_SHARE:
            count += 1
    return count


def poor_text(text):
    """OCR text too short, too garbled, or with several garbage lines to trust."""
    return (
        len((text or "").split()) < POOR_TEXT_WORDS
        or noise_score(text) >= NOISE_LIMIT
        or garbled_lines(text) >= GARBLED_LINES_LIMIT
    )


def worth_reading(question, ocr_text):
    """A page image is only read when OCR looks unreliable or the question needs handwriting."""
    return bool(_HANDWRITING_CUES.search(question or "")) or noise_score(ocr_text) >= NOISE_LIMIT


def add_page_readings(results, question="", max_pages=MAX_PAGES_PER_QUESTION):
    """Append vision transcriptions of the best scanned pages to the search evidence.

    Only pages where OCR looks unreliable (or where the question asks about
    handwriting, names, phone or fax numbers) are read, and they are read at
    the same time. Never raises: any failure leaves the OCR evidence as it was.
    """
    if not enabled():
        return 0
    try:
        import llm_gemini
        if not llm_gemini.available():
            return 0
    except Exception:
        return 0
    wanted = {}  # (document, page) -> payload that holds its matches, in rank order
    for record in results:
        if record.get("tool") != "search_knowledge" or record.get("status") != "completed":
            continue
        for payload in record.get("results", []):
            if not isinstance(payload, dict):
                continue
            for match in payload.get("matches") or []:
                key = (match.get("source_document"), match.get("page_number"))
                if not key[0] or not isinstance(key[1], int):
                    continue
                if key not in wanted:
                    wanted[key] = [payload, match.get("text") or ""]
                else:
                    wanted[key][1] += "\n" + (match.get("text") or "")
    chosen = [key for key, (_, text) in wanted.items() if worth_reading(question, text)][:max_pages]
    if not chosen:
        return 0

    def fetch(key):
        try:
            return read_page(*key)
        except Exception as error:
            log.warning("Page image reading skipped for %s p.%s: %s", key[0], key[1], error)
            return None

    with ThreadPoolExecutor(max_workers=len(chosen)) as pool:
        readings = list(pool.map(fetch, chosen))
    added = 0
    for key, reading in zip(chosen, readings):
        if reading:
            wanted[key][0]["matches"].append({
                "text": f"{LABEL}\n{reading}",
                "source_document": key[0],
                "page_number": key[1],
                "section": "Page image reading",
                "distance": 0,
            })
            added += 1
    return added
