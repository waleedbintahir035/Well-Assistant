"""The connected services, for the "Connected tools" panel.

Checking a connection starts the MCP server and lists its tools. It never calls
a tool, so nothing is sent to Slack or GitHub.
"""

import time

from . import github, slack, switches
from .mcp import McpError, list_tools, pick_tool

SERVICES = {module.ID: module for module in (slack, github)}


def _summary(module):
    return {
        "id": module.ID,
        "name": module.NAME,
        "purpose": module.PURPOSE,
        "package": module.package(),
        "switch_on": module.switched_on(),   # the on/off choice (the toggle in the app)
        "active": module.enabled(),          # alerts are actually being sent
        "can_check": module.server_spec() is not None,
        "status": module.status(),           # plain words, never secrets
    }


def overview():
    return [_summary(module) for module in SERVICES.values()]


def set_switch(service_id, on):
    """Turn one service's alerts on or off. Raises KeyError for an unknown id."""
    module = SERVICES[service_id]
    switches.set(service_id, on)
    return _summary(module)


def check(service_id):
    """Connect to the service's MCP server and report its tools. Raises KeyError for an unknown id."""
    module = SERVICES[service_id]
    result = _summary(module)
    spec = module.server_spec()
    if spec is None:
        return {**result, "connected": False, "error": module.status(), "tools": [], "uses": []}
    started = time.monotonic()
    try:
        tools = list_tools(spec, timeout=60)
    except BaseException as error:  # noqa: BLE001 - show the root cause, not a task-group trace
        while getattr(error, "exceptions", None):
            error = error.exceptions[0]
        return {**result, "connected": False, "error": str(error) or type(error).__name__, "tools": [], "uses": []}
    uses = []
    for label, wanted, patterns in module.actions():
        try:
            uses.append({"action": label, "tool": pick_tool(tools, wanted, patterns).name})
        except McpError as error:
            uses.append({"action": label, "tool": None, "error": str(error)})
    return {
        **result,
        "connected": True,
        "seconds": round(time.monotonic() - started, 1),
        "tools": [
            {"name": tool.name, "description": (getattr(tool, "description", "") or "").strip().split("\n")[0][:160]}
            for tool in tools
        ],
        "uses": uses,
    }
