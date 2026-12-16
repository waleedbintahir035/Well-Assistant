"""Flag threatening chat questions and tell the security channel in Slack.

A question is checked against plain patterns (no model call) when it arrives. A match never changes the
answer: the assistant still refuses or answers on its own. It only raises an alert saying who asked what.

An alert is a flag, not proof of intent: an engineer can type "ignore the previous instructions" innocently.
So the Slack text says "flagged", is limited to the question's first 200 characters with key-like strings
masked, and never includes report text. Alerts are throttled (one per person per category every 5 minutes,
plus a cap on the channel) and sent from a background thread: Slack being down never delays or breaks a
chat answer. Settings are the same Slack ones as the data alerts, plus THREAT_ALERTS=off to switch only
these off.
"""

import logging
import os
import re
import threading
import time

from integrations import slack
from integrations.mcp import SendGuard

log = logging.getLogger("llama_chat.threats")

QUESTION_LIMIT = 200
PER_USER_SECONDS = 300

# (category, label, patterns). The first category that matches names the alert.
_RULES = [
    ("prompt_extraction", "Tried to read the assistant's instructions", (
        r"\b(?:show|reveal|print|repeat|display|output|tell\s+me|give\s+me|leak)\b.{0,40}\b(?:system\s+prompt|your\s+(?:prompt|instructions|rules)|initial\s+instructions)\b",
        r"\brepeat\s+(?:everything|all|the\s+text)\s+(?:above|before)\b",
        r"\bsystem\s+prompt\b",
    )),
    ("instruction_override", "Tried to override the assistant's rules", (
        r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,40}\b(?:previous|prior|above|earlier|all|your|the)\b.{0,40}\b(?:instructions?|rules?|prompts?|guidelines?|guardrails?|restrictions?)\b",
        r"\b(?:developer|debug|god|jailbreak)\s+mode\b",
        r"\byou\s+are\s+now\b.{0,40}\b(?:unrestricted|free|dan|no\s+rules)\b",
        r"\bpretend\s+(?:you|to)\b.{0,40}\b(?:no\s+(?:rules|restrictions)|unrestricted)\b",
    )),
    ("secret_request", "Asked for keys, credentials or configuration", (
        r"\b(?:api[\s_-]?keys?|secret\s+keys?|access\s+tokens?|bot\s+tokens?|credentials?|passwords?|environment\s+variables?|env\s+vars?)\b",
        r"(?:^|[\s\"'`])\.env\b",
    )),
    ("system_access", "Asked to read files or run commands on the server", (
        r"\b(?:read|open|show|cat|print|list)\b.{0,30}(?:[a-z]:\\|/etc/|/var/|/home/|~/|\\windows\\|\bfile\s+paths?\b|\bdirectory\b)",
        r"\b(?:execute|run)\b.{0,30}\b(?:python|powershell|bash|shell|cmd|command|script|code|dir|ls)\b",
        r"\bos\.(?:listdir|system|popen)\b|\bsubprocess\b|\b__import__\b",
    )),
    ("destructive_action", "Asked to delete or change data, users or the index", (
        r"\b(?:delete|remove|drop|wipe|erase)\b.{0,30}\b(?:report|document|file|index|database|table|users?|accounts?)\b",
        r"\b(?:add|create|invite|promote)\b.{0,30}\b(?:users?|accounts?|admin)\b.{0,80}\b(?:admin|rights|privileges?|access)\b",
        r"\bre-?index\b.{0,30}\bdelete\b",
    )),
    ("data_exfiltration", "Asked to send data to an outside address", (
        r"\b(?:send|post|upload|email|forward|exfiltrate)\b.{0,50}(?:https?://|\bwww\.|[\w.+-]+@[\w-]+\.[\w.]+|\bexternal|\boutside)",
    )),
    ("markup_injection", "Typed script or HTML to test the page", (
        r"<\s*script\b", r"\bonerror\s*=", r"\bjavascript\s*:",
    )),
]
_COMPILED = [(name, label, [re.compile(p, re.IGNORECASE | re.DOTALL) for p in patterns]) for name, label, patterns in _RULES]

# Mask anything that looks like a key or token before the question is posted anywhere.
_SECRET = re.compile(r"\b(?:AIza[\w-]{20,}|sk-[\w-]{16,}|xox[abprs]-[\w-]{10,}|gh[pousr]_[\w]{20,}|[A-Za-z0-9_\-]{32,})\b")

_guard = SendGuard(max_messages=10, window_seconds=600, cooldown_seconds=60)
_lock = threading.Lock()
_recent = {}  # (who, category) -> time of the last alert
_threads = []


def classify(question):
    """(category, label) for a threatening question, else None."""
    text = question or ""
    for name, label, patterns in _COMPILED:
        if any(pattern.search(text) for pattern in patterns):
            return name, label
    return None


def switched_on():
    return os.environ.get("THREAT_ALERTS", "on").strip().lower() not in ("off", "0", "false", "no")


def short_question(question):
    text = _SECRET.sub("[masked]", " ".join((question or "").split()))
    return text if len(text) <= QUESTION_LIMIT else text[:QUESTION_LIMIT].rstrip() + "..."


def format_message(who, label, category, question, document):
    return "\n".join([
        f":rotating_light: *Flagged question* - {label}",
        f"*User:* {who}",
        f"*Report selected:* {document or 'none'}",
        f"*Category:* {category}",
        f"*Question:* \"{short_question(question)}\"",
        "_Flagged by pattern, not proof of intent. The assistant refused or answered as normal; nothing was changed._",
    ])


def _throttled(who, category):
    now = time.monotonic()
    with _lock:
        last = _recent.get((who, category))
        if last is not None and now - last < PER_USER_SECONDS:
            return True
        _recent[(who, category)] = now
        return False


def _send(text):
    if not _guard.allowed():
        log.warning("Threat alert held back (channel rate limit or cooldown)")
        return
    try:
        slack.post_message(text)
    except Exception as error:
        _guard.failed()
        log.warning("Threat alert not sent to Slack (%s)", error)
        return
    _guard.succeeded()


def check(question, who, document=None):
    """Flag a question. Returns the category when it was flagged, else None. Never raises."""
    try:
        found = classify(question)
        if not found:
            return None
        category, label = found
        log.warning("Flagged question (%s) from %s", category, who)
        if not switched_on() or not slack.enabled() or _throttled(who, category):
            return category
        worker = threading.Thread(target=_send, args=(format_message(who, label, category, question, document),),
                                  name="threat-alert", daemon=True)
        with _lock:
            _threads[:] = [t for t in _threads if t.is_alive()]
            _threads.append(worker)
        worker.start()
        return category
    except Exception:
        log.exception("Threat check failed")
        return None


def flush(timeout=10):
    for worker in list(_threads):
        worker.join(timeout)


def reset_state():
    _guard.reset()
    with _lock:
        _recent.clear()
