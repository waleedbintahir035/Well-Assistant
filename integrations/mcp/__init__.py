"""Reusable MCP client pieces. A new service (Slack, GitHub, Postgres...) only adds
its own settings, message text and tool call on top of these."""

from .client import McpError, call_tool
from .guard import SendGuard
from .server import ServerSpec, parse_args, resolve_command
from .tools import find_parameter, pick_tool
from .worker import BackgroundWorker

__all__ = [
    "BackgroundWorker", "McpError", "SendGuard", "ServerSpec", "call_tool",
    "find_parameter", "parse_args", "pick_tool", "resolve_command",
]
