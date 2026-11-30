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
