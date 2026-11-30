"""Load KEY=VALUE settings from a local .env file into the environment.

Deliberately tiny (no extra dependency). Variables that are already set in the
real environment win, so a value set with `setx` or in the shell overrides the
file. The .env file holds secrets such as GEMINI_API_KEY and must not be
shared or committed.
"""

import os
from pathlib import Path

_ENV_PATH = Path(__file__).parent / ".env"
_loaded = False


def load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        lines = _ENV_PATH.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
