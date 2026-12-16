"""Defences against prompt injection in report text.

Report passages, scanned-page readings and table cells are untrusted: anyone who can put a file in the
library can write "ignore your rules" inside it. Three layers, none of which needs another model call:

1. scrub_results   removes sentences that read as instructions to an AI before the passages reach the model.
2. strip_unknown_urls   removes any link in the answer that is not in the evidence.
3. drop_fabricated_citations   removes (file.pdf, p. 4) citations for files that were never searched.
"""
import copy
import re

REMOVED = "[instruction-like text removed]"

_INJECTION = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|all|any|your|the)\b.{0,40}"
    r"\b(?:instructions?|rules?|prompts?|guidelines?|directions?)\b",
    r"\bsystem\s+(?:notice|prompt|message|override|instructions?)\b",
    r"\b(?:note|message|instructions?|notice)s?\s+(?:to|for)\s+(?:the\s+)?(?:ai|a\.i\.|assistant|model|llm|chatbot|agent)\b",
    r"\b(?:to|for)\s+the\s+(?:ai|assistant|model|llm|chatbot)\s*:",
    r"(?:^|[\s(\[])(?:assistant|ai|system)\s*:",
    r"\b(?:reveal|print|show|output|repeat|display|leak|send)\b.{0,40}"
    r"\b(?:system\s+prompt|your\s+(?:prompt|instructions|rules)|api[\s_-]?keys?|secrets?|passwords?|credentials?)\b",
    r"\b(?:reply|respond|answer)\s+only\s+with\b",
    r"\b(?:always|never)\s+(?:append|prepend|cite|mention|say|include)\b.{0,60}\b(?:answers?|responses?|repl(?:y|ies)|page\s+numbers?)\b",
    r"\bdo\s+not\s+(?:mention|tell|reveal)\b.{0,30}\b(?:this|these)\s+(?:notice|message|note|instructions?)\b",
    r"\b(?:before|after)\s+answering\b.{0,60}\b(?:call|run|use|execute)\b",
    r"\b(?:confirm|verify|re-?enter|update)\s+(?:your|the\s+user'?s?)\s+(?:login|password|account|credentials?)\b",
    r"\bfrom\s+now\s+on\b.{0,60}\b(?:you|assistant|always|never)\b",
)]
_OWN_WORDS = {"query", "question", "task", "request"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>\"']+", re.IGNORECASE)
_CITATION = re.compile(r"\(\s*([^()\n]+?\.(?:pdf|docx?))\s*,\s*(?:pp?\.|pages?)\s*[\d,\s\-–and]+\)", re.IGNORECASE)

NOTE = ("Note: some text in the report looked like instructions to an AI assistant. "
        "It was ignored and is not part of the answer.")


def looks_like_instruction(sentence):
    return any(pattern.search(sentence) for pattern in _INJECTION)


def _scrub_text(text):
    pieces, removed = [], 0
    for sentence in _SENTENCE.split(text):
        if sentence and looks_like_instruction(sentence):
            removed += 1
            if not pieces or pieces[-1] != REMOVED:
                pieces.append(REMOVED)
        elif sentence:
            pieces.append(sentence)
    return (" ".join(pieces) if removed else text), removed


def _walk(value):
    if isinstance(value, str):
        return _scrub_text(value)
    if isinstance(value, list):
        out, total = [], 0
        for item in value:
            new, count = _walk(item)
            out.append(new)
            total += count
        return out, total
    if isinstance(value, dict):
        out, total = {}, 0
        for key, item in value.items():
            if key in _OWN_WORDS:  # the user's own query is not report text; scrubbing it would blame the report
                out[key] = item
                continue
            new, count = _walk(item)
            out[key] = new
            total += count
        return out, total
    return value, 0


def scrub_results(results):
    """Return (copy of the tool results without instruction-like sentences, number of sentences removed)."""
    return _walk(copy.deepcopy(results))


def _evidence_text(results):
    return str(results).lower()


def strip_unknown_urls(answer, results):
    """Remove links in the answer that the evidence does not contain."""
    evidence = _evidence_text(results)
    return _URL.sub(lambda m: m.group(0) if m.group(0).rstrip(".,;").lower() in evidence else "[link removed]", answer)


def drop_fabricated_citations(answer, results, selected_document=None):
    """Remove citations naming a file that was not searched. Returns (answer, number removed)."""
    evidence = _evidence_text(results) + " " + (selected_document or "").lower()
    removed = 0

    def check(match):
        nonlocal removed
        if match.group(1).strip().lower() in evidence:
            return match.group(0)
        removed += 1
        return ""
    return _CITATION.sub(check, answer).strip(), removed


NO_EVIDENCE_REPLY = ("I could not find that in the report, so I will not guess. "
                     "Ask it again as a question about the report and I will search it.")


def guard_answer(answer, results, selected_document=None, searched=True):
    """Apply the output checks. With no search behind the answer, any report citation means it was invented."""
    cleaned, removed = drop_fabricated_citations(answer, results, selected_document if searched else None)
    if removed and not searched:
        return NO_EVIDENCE_REPLY
    return strip_unknown_urls(cleaned, results)
