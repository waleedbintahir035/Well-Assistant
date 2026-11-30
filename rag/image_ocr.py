"""Local OCR helper for text embedded in report images and schematics."""

import os
import shutil
from functools import lru_cache

# The Windows installer does not add Tesseract to PATH, so a fresh install
# silently disabled OCR and every scanned page was indexed as blank.
_WINDOWS_TESSERACT_PATHS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
)


def _configure_tesseract(pytesseract):
    if shutil.which("tesseract"):
        return
    for candidate in _WINDOWS_TESSERACT_PATHS:
        if os.path.isfile(candidate):
            pytesseract.pytesseract.tesseract_cmd = candidate
            return


@lru_cache(maxsize=1)
def tesseract_status():
    """Check once whether the Tesseract executable is available to pytesseract."""
    try:
        import pytesseract
        _configure_tesseract(pytesseract)
        pytesseract.get_tesseract_version()
        return True, None
    except Exception as error:
        return False, (
            "Tesseract OCR is unavailable. Install the Tesseract application and "
            "ensure it is on PATH to extract text from scanned pages and images. "
            f"Details: {error}"
        )


def ocr_image(image):
    """Read visible text from a Pillow image with the installed Tesseract adapter."""
    try:
        import pytesseract
    except ImportError as error:
        raise RuntimeError("Install pytesseract and the Tesseract OCR application to read images.") from error
    _configure_tesseract(pytesseract)
    try:
        return pytesseract.image_to_string(image).strip()
    except Exception as error:
        raise RuntimeError(f"Image OCR failed: {error}") from error
