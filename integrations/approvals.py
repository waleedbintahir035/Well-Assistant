""""Ask before sending": alerts wait in a small file until a person approves or dismisses them.

The setting and the waiting list live in the data folder, so the MCP server, the CLI and the web app
share them. The server or CLI can hold an alert; the web app (or `well-reports alerts send`) releases it.
A stored choice beats the ALERT_APPROVAL setting (ask | auto, default auto).
"""

import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

from rag import settings

from . import switches

_lock = threading.Lock()
_KEY = "ask_before_sending"


def _path():
    return Path(settings.EXTRACTED_DATA_DIR) / "pending_alerts.json"


def required():
    """True when alerts must be approved before they are sent."""
    chosen = switches.get(_KEY)
    if chosen is not None:
        return chosen
    return os.environ.get("ALERT_APPROVAL", "auto").strip().lower() in ("ask", "on", "yes", "true", "1")


def set_required(on):
    switches.set(_KEY, bool(on))
    return required()


def _read():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _write(items):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(items, handle)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def hold(service, report, findings, kind):
    """Keep these findings for approval. Findings already waiting for this service are not added twice."""
    with _lock:
        items = _read()
        waiting = {f["fingerprint"] for item in items if item.get("service") == service for f in item["findings"]}
        fresh = [f for f in findings if f["fingerprint"] not in waiting]
        if not fresh:
            return None
        entry = {"id": uuid.uuid4().hex[:12], "service": service, "report": report, "kind": kind,
                 "findings": fresh, "created": time.time()}
        _write(items + [entry])
        return entry


def pending():
    """Everything waiting, oldest first."""
    return sorted(_read(), key=lambda item: item.get("created", 0))


def _take(alert_id):
    with _lock:
        items = _read()
        found = next((item for item in items if item.get("id") == alert_id), None)
        if found:
            _write([item for item in items if item is not found])
        return found


def approve(alert_id):
    """Send one waiting alert now. Returns it, or None if it is no longer waiting."""
    from . import registry

    entry = _take(alert_id)
    if entry is None:
        return None
    registry.SERVICES[entry["service"]].send_now(entry["report"], entry["findings"], entry["kind"])
    return entry


def dismiss(alert_id):
    """Drop one waiting alert and never ask about the same rows again for that service."""
    from alerts import store

    entry = _take(alert_id)
    if entry is not None:
        store.mark_sent(entry["findings"], entry["service"])
    return entry
