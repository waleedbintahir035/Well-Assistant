"""On/off choices for alert services, kept in one small file in the data folder.

The web app writes it and every process that sends alerts (the app, the MCP server, the CLI) reads it
each time, so flipping a switch in the UI takes effect everywhere without a restart. A stored choice
beats the .env setting; with no stored choice the .env setting (SLACK_ALERTS, GITHUB_ISSUES) applies.
"""

import json
import os
import tempfile
import threading
from pathlib import Path

from rag import settings

_lock = threading.Lock()


def _path():
    return Path(settings.EXTRACTED_DATA_DIR) / "integration_switches.json"


def _read():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get(service_id):
    """True / False when the user chose, None when they have not (fall back to the .env setting)."""
    value = _read().get(service_id)
    return value if isinstance(value, bool) else None


def set(service_id, on):  # noqa: A001 - mirrors get()
    """Remember the choice. Written atomically so a reader never sees half a file."""
    with _lock:
        data = _read()
        data[service_id] = bool(on)
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(temp, path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
