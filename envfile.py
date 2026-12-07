"""Load KEY=VALUE settings from a local .env file into the environment.

Deliberately tiny (no extra dependency). Variables that are already set in the
real environment win, so a value set with `setx` or in the shell overrides the
file. The .env file holds secrets such as GEMINI_API_KEY and must not be
shared or committed.
"""

import os
from pathlib import Path

_PACKAGE_ENV = Path(__file__).parent / ".env"
_loaded = False


def env_paths():
    """Files read for settings, first one wins: $WELL_ENV_FILE, the user data folder, then beside the code.

    The data folder is the repo in a source checkout and a per-user folder for an installed package
    (see rag.settings), so `well-reports config init` has one place to write to.
    """
    from rag.settings import DATA_HOME

    paths = []
    if os.environ.get("WELL_ENV_FILE"):
        paths.append(Path(os.environ["WELL_ENV_FILE"]))
    paths.extend([DATA_HOME / ".env", _PACKAGE_ENV])
    return paths


def load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    for path in env_paths():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
