"""Post data-anomaly alerts to Slack through an MCP server.

This app is the MCP *client*: it launches a Slack MCP server (by default the
reference `@modelcontextprotocol/server-slack`, run with npx), asks it which
tools it offers, and calls its "post message" tool. All Slack-specific
formatting and error handling lives in that server, not here.

Alerts are sent from one background thread so an answer is never delayed or
broken by Slack, and a finding is only marked as alerted after Slack has
accepted it (so a failed send is retried later, never silently lost).

Settings (in .env, never in code):
  SLACK_BOT_TOKEN, SLACK_TEAM_ID, SLACK_CHANNEL_ID   required
  SLACK_ALERTS       on (default) or off: turn Slack alerts off without removing the settings
  SLACK_MCP_COMMAND  default "npx"
  SLACK_MCP_ARGS     default "-y @modelcontextprotocol/server-slack"
                     (or a JSON list if an argument contains spaces)
  SLACK_POST_TOOL    default: auto-detected from the server's tool list
"""

import logging
import os

import envfile
from alerts import store

from . import approvals, switches
from .mcp import (
    BackgroundWorker, McpError, SendGuard, ServerSpec, call_tool, find_parameter,
    parse_args, pick_tool, resolve_command,
)

envfile.load()

log = logging.getLogger("llama_chat.alerts")

MAX_LINES_PER_MESSAGE = 10
# At most 6 messages per 10 minutes; findings beyond that stay un-alerted and
# are sent the next time they come up. After a failed send, wait 60s.
_guard = SendGuard(max_messages=6, window_seconds=600, cooldown_seconds=60)

# How to recognise the post-message tool: ("post" and "message", not a thread
# reply), else a tool that adds a message.
_TOOL_PATTERNS = [(("post", "message"), ("thread",)), (("message", "add"), ())]


# --- configuration ----------------------------------------------------------

def _switch():
    """The user's choice in the app wins; otherwise SLACK_ALERTS (on unless set to off)."""
    chosen = switches.get("slack")
    if chosen is not None:
        return chosen
    return os.environ.get("SLACK_ALERTS", "on").strip().lower() not in ("off", "0", "false", "no")


def switched_on():
    return _config()["switch"]


def _config():
    command = os.environ.get("SLACK_MCP_COMMAND", "").strip() or "npx"
    return {
        # On by default once the token and channel are set; SLACK_ALERTS=off turns it off without removing them.
        "switch": _switch(),
        "token": os.environ.get("SLACK_BOT_TOKEN", "").strip(),
        "team": os.environ.get("SLACK_TEAM_ID", "").strip(),
        "channel": os.environ.get("SLACK_CHANNEL_ID", "").strip(),
        "command": command,
        "resolved": resolve_command(command),
        "args": parse_args(os.environ.get("SLACK_MCP_ARGS"), "-y @modelcontextprotocol/server-slack"),
        "tool": os.environ.get("SLACK_POST_TOOL", "").strip(),
    }


def enabled():
    """True when the bot token, channel and the MCP server command are all available."""
    config = _config()
    if not (config["switch"] and config["token"] and config["channel"] and config["resolved"]):
        return False
    try:
        import mcp  # noqa: F401
    except ImportError:
        return False
    return True


def status():
    """Plain-language state for the UI / logs (never includes secrets)."""
    config = _config()
    if not config["switch"]:
        return "Slack alerts are switched off (in the app, or SLACK_ALERTS=off)."
    if not (config["token"] and config["channel"]):
        return "Slack alerts are off: SLACK_BOT_TOKEN and SLACK_CHANNEL_ID are not set."
    if not config["resolved"]:
        return f"Slack alerts are off: '{config['command']}' is not installed (install Node.js)."
    try:
        import mcp  # noqa: F401
    except ImportError:
        return "Slack alerts are off: the 'mcp' Python package is not installed."
    return "Slack alerts are on."


# --- description (used by the "Connected tools" panel) ------------------------

ID = "slack"
NAME = "Slack"
PURPOSE = "Posts data-quality alerts to a channel."


def server_spec():
    """How to launch the server, or None when it can't be launched (no token or command)."""
    config = _config()
    if not (config["token"] and config["resolved"]):
        return None
    env = {key: value for key, value in os.environ.items() if key.startswith("SLACK_")}
    return ServerSpec(command=config["resolved"], args=config["args"], env=env)


def package():
    return next((arg for arg in _config()["args"] if arg.startswith("@")), _config()["command"])


def actions():
    """[(what we use it for, configured tool name, name patterns)]"""
    return [("Post an alert", _config()["tool"], _TOOL_PATTERNS)]


# --- sending ----------------------------------------------------------------

def post_message(text):
    """Send one message now (blocking). Raises McpError / TimeoutError on failure."""
    config = _config()
    # Only Slack-related variables reach the server process (PATH etc. come
    # from the SDK's safe defaults), so unrelated secrets are not passed along.
    env = {key: value for key, value in os.environ.items() if key.startswith("SLACK_")}
    spec = ServerSpec(command=config["resolved"], args=config["args"], env=env)

    def arguments(tool):
        # Servers differ in parameter names (channel_id, channel...).
        channel_key = find_parameter(tool, lambda key: "channel" in key, "channel_id")
        text_key = find_parameter(tool, lambda key: key in ("text", "message", "content"), "text")
        return {channel_key: config["channel"], text_key: text}

    call_tool(spec, lambda tools: pick_tool(tools, config["tool"], _TOOL_PATTERNS), arguments)


def format_message(report, findings, kind):
    """Slack text. Never includes the user's question, only the data problem."""
    count = len(findings)
    noun = "issue" if count == 1 else "issues"
    if kind == "upload":
        header = f":mag: *Upload check: {report}* - {count} data {noun} found"
    else:
        header = f":warning: *Data anomaly sent to a user from {report}* - {count} {noun}"
    lines = [header]
    for item in findings[:MAX_LINES_PER_MESSAGE]:
        where = f"{item.get('section') or 'Table'}"
        if item.get("page_number"):
            where += f", p. {item['page_number']}"
        name = f" ({item['record_name']})" if item.get("record_name") else ""
        lines.append(f"- {where}{name}: {item['message']}")
    if count > MAX_LINES_PER_MESSAGE:
        lines.append(f"...and {count - MAX_LINES_PER_MESSAGE} more")
    lines.append("_Check the source page. It may be an error in the report or a misread of the table._")
    return "\n".join(lines)


def _handle(report, findings, kind):
    fresh = store.unsent(findings, "slack")
    if not fresh:
        return
    if not _guard.allowed():
        log.warning("Slack alert held back (rate limit or cooldown); %d finding(s) pending", len(fresh))
        return
    try:
        post_message(format_message(report, fresh, kind))
    except Exception as error:
        _guard.failed()
        log.warning("Slack alert not sent (%s); will retry later", error)
        return
    store.mark_sent(fresh, "slack")
    _guard.succeeded()
    log.info("Slack alert sent: %d finding(s) for %s", len(fresh), report)


_worker = BackgroundWorker(_handle, name="slack-alerts")


def submit(report, findings, kind="answer"):
    """Queue an alert if Slack is configured. Returns an Event, or None when off."""
    if not findings or not enabled():
        return None
    if approvals.required():
        # Ask first: keep only rows Slack has not seen, and wait for a person to approve.
        approvals.hold(ID, report, store.unsent(findings, ID), kind)
        return None
    return _worker.submit(report, findings, kind)


def send_now(report, findings, kind="answer"):
    """Queue an alert that a person has approved (skips the ask-first check)."""
    return _worker.submit(report, findings, kind)


def flush(timeout=30):
    """Wait for queued alerts to be sent."""
    return _worker.drain(timeout)


def reset_state():
    _guard.reset()


if __name__ == "__main__":
    # python -m integrations.slack --test   -> posts one test message to verify setup
    import sys

    print(status())
    if "--test" in sys.argv:
        if not enabled():
            raise SystemExit(1)
        post_message(":white_check_mark: Test alert from the report assistant - Slack over MCP works.")
        print("Test message sent.")
