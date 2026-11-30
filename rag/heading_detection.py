"""Small layout heuristics for discovering headings without a report taxonomy."""

import re


def is_heading_text(text):
    """Recognize concise title-like lines while avoiding normal prose sentences."""
    value = re.sub(r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+|[A-Z][.)]\s+)", "", text or "").strip()
    if not value or len(value) > 100 or len(value.split()) > 8:
        return False
    numeric_values = re.findall(r"(?<![A-Za-z])[+-]?\d[\d,.]*(?![A-Za-z])", value)
    numbered_heading = bool(
        re.match(r"^\s*\d+(?:\.\d+)*[.)]?\s+\D", value)
        or re.search(r"\b(?:section|part|phase)\s+\d+\b", value, re.IGNORECASE)
    )
    if numeric_values and not numbered_heading:
        return False
    if len(value.split()) >= 7 and (
        value.count("(") >= 2 or len(re.findall(r"\b[A-Z]{2,}\b", value)) >= 3
    ):
        return False
    if value.endswith((".", "?", "!", ";", ",")):
        return False
    if value.isupper() or value.endswith(":"):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", value)
    if not words:
        return False
    titled = sum(word[0].isupper() for word in words)
    return titled / len(words) >= 0.75
