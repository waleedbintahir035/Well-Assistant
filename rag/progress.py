"""Per-request progress events so the UI can show what a question is doing.

A contextvar (not a global) keeps concurrent requests from seeing each
other's events. When nothing is listening, emit() is a no-op, so the normal
non-streaming /api/chat path is unaffected.
"""

import contextvars

_listener = contextvars.ContextVar("progress_listener", default=None)


def set_listener(callback):
    """Route this request's progress events to callback(stage, detail)."""
    return _listener.set(callback)


def emit(stage, detail=None):
    """Report a pipeline stage; never lets a UI failure break the answer."""
    callback = _listener.get()
    if callback is None:
        return
    try:
        callback(stage, detail)
    except Exception:
        pass


def pages_text(items, limit=6):
    """"pages 3, 5, 9" for the page numbers found in a list of dicts (empty string if none)."""
    found = sorted({item.get("page_number") for item in items if isinstance(item, dict) and isinstance(item.get("page_number"), int)})
    if not found:
        return ""
    shown = ", ".join(str(number) for number in found[:limit]) + (" ..." if len(found) > limit else "")
    return f"page{'s' if len(found) > 1 else ''} {shown}"
