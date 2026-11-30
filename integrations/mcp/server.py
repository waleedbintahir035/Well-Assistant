"""Describing the MCP server process to launch."""

import json
import shutil
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ServerSpec:
    command: str                       # full path of the executable
    args: list = field(default_factory=list)
    env: dict = field(default_factory=dict)   # only what this server needs


def parse_args(raw, default):
    """Arguments as a plain string ("-y pkg") or a JSON list (when one contains spaces)."""
    raw = (raw or "").strip() or default
    if raw.startswith("["):
        return [str(item) for item in json.loads(raw)]
    return raw.split()


def resolve_command(command):
    """Full path of the command, or None when it is not installed."""
    return shutil.which(command)
