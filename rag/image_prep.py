"""Clean scanned page images before OCR: grayscale, denoise, deskew, binarize.

OpenCV does the work when it is installed. Without it a lighter Pillow-only
clean-up (grayscale, median filter, auto-contrast) is used, so OCR still runs.
Any failure returns the original image, so cleaning can never block indexing.
"""

OCR_DPI = 300
_MAX_DESKEW_DEGREES = 10.0
_MIN_DESKEW_DEGREES = 0.3


def render_scale(dpi=OCR_DPI):
    """PyMuPDF scale factor for rendering a PDF page at the given DPI (72 = 1.0)."""
    return dpi / 72.0


def clean_for_ocr(image):
    """Return a cleaned copy of a Pillow image, or the original if cleaning fails."""
    try:
        try:
            import cv2
        except ImportError:
            return _clean_with_pillow(image)
        return _clean_with_opencv(image, cv2)
    except Exception:
        return image


def _clean_with_pillow(image):
    from PIL import ImageFilter, ImageOps

    gray = ImageOps.grayscale(image)
    gray = gray.filter(ImageFilter.MedianFilter(3))
    return ImageOps.autocontrast(gray, cutoff=1)


def _clean_with_opencv(image, cv2):
    import numpy as np
    from PIL import Image

    gray = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    gray = cv2.medianBlur(gray, 3)  # speckles and scanner dust
    gray = _deskew(gray, cv2, np)
    block = max(15, (min(gray.shape) // 40) | 1)  # odd window, scales with page size
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 15
    )
    return Image.fromarray(binary)


def _deskew(gray, cv2, np):
    """Straighten a slightly tilted page; leave it alone if the angle is tiny or implausible."""
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    points = cv2.findNonZero(ink)
    if points is None or len(points) < 500:
        return gray
    angle = cv2.minAreaRect(points)[-1]
    if angle > 45:
        angle -= 90
    elif angle < -45:
        angle += 90
    if abs(angle) < _MIN_DESKEW_DEGREES or abs(angle) > _MAX_DESKEW_DEGREES:
        return gray
    height, width = gray.shape
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(
        gray, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )
