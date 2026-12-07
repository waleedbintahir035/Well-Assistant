"""Track data-quality findings as GitHub issues through an MCP server.

Same pattern as Slack: this app is the MCP client, GitHub's MCP server does the
API work. To keep a bad report from flooding the repository:
  * one issue per report, listing the findings (first 25 in full);
  * later findings for the same report are added to that issue as a comment;
  * at most 2 issues/comments per 10 minutes and 10 per day;
  * a finding is marked as sent only after GitHub accepted it.

Settings (in .env):
  GITHUB_ISSUES=on                     off by default: nothing is created until set to "on"
  GITHUB_PERSONAL_ACCESS_TOKEN, GITHUB_REPO=owner/repo      required
  GITHUB_MCP_COMMAND  default "npx"
  GITHUB_MCP_ARGS     default "-y @modelcontextprotocol/server-github"
  GITHUB_CREATE_TOOL / GITHUB_COMMENT_TOOL   default: auto-detected
"""

import json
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

LABEL = "data-check"
MAX_ROWS_IN_ISSUE = 25
# This many findings in one report usually means a table was misread, not 200 real errors.
FLOOD_THRESHOLD = 200

_guards = (
    SendGuard(max_messages=2, window_seconds=600, cooldown_seconds=60),
    SendGuard(max_messages=10, window_seconds=86400, cooldown_seconds=0),
)

_CREATE_PATTERNS = [(("create", "issue"), ())]
_COMMENT_PATTERNS = [(("comment",), ("list", "get", "update", "delete")), (("issue", "comment"), ())]


# --- configuration ----------------------------------------------------------

def _switch():
    """The user's choice in the app wins; otherwise GITHUB_ISSUES must be on."""
    chosen = switches.get("github")
    if chosen is not None:
        return chosen
    return os.environ.get("GITHUB_ISSUES", "").strip().lower() == "on"


def switched_on():
    return _config()["switch"]


def _config():
    command = os.environ.get("GITHUB_MCP_COMMAND", "").strip() or "npx"
    owner, _, repo = os.environ.get("GITHUB_REPO", "").strip().partition("/")
    return {
        "switch": _switch(),
        "token": os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "").strip(),
        "owner": owner, "repo": repo,
        "command": command,
        "resolved": resolve_command(command),
        "args": parse_args(os.environ.get("GITHUB_MCP_ARGS"), "-y @modelcontextprotocol/server-github"),
        "create_tool": os.environ.get("GITHUB_CREATE_TOOL", "").strip(),
        "comment_tool": os.environ.get("GITHUB_COMMENT_TOOL", "").strip(),
    }


def enabled():
    config = _config()
    if not (config["switch"] and config["token"] and config["owner"] and config["repo"] and config["resolved"]):
        return False
    try:
        import mcp  # noqa: F401
    except ImportError:
        return False
    return True


def status():
    config = _config()
    if not config["switch"]:
        return "GitHub issues are switched off. Turn them on in the app, or set GITHUB_ISSUES=on."
    if not (config["token"] and config["owner"] and config["repo"]):
        return "GitHub issues are off: GITHUB_PERSONAL_ACCESS_TOKEN and GITHUB_REPO (owner/repo) are not set."
    if not config["resolved"]:
        return f"GitHub issues are off: '{config['command']}' is not installed (install Node.js)."
    return "GitHub issues are on."


# --- description (used by the "Connected tools" panel) ------------------------

ID = "github"
NAME = "GitHub"
PURPOSE = "Opens one tracking issue per report and adds later findings as comments."


def server_spec():
    """How to launch the server, or None when it can't be launched (no token or command)."""
    config = _config()
    if not (config["token"] and config["resolved"]):
        return None
    return _spec(config)


def package():
    return next((arg for arg in _config()["args"] if arg.startswith("@")), _config()["command"])


def actions():
    """[(what we use it for, configured tool name, name patterns)]"""
    config = _config()
    return [
        ("Open an issue", config["create_tool"], _CREATE_PATTERNS),
        ("Comment on an issue", config["comment_tool"], _COMMENT_PATTERNS),
    ]


# --- text -------------------------------------------------------------------

def _rows(findings):
    lines = ["| Section | Page | Row | Problem |", "|---|---|---|---|"]
    for item in findings[:MAX_ROWS_IN_ISSUE]:
        cells = [item.get("section") or "Table", item.get("page_number") or "", item.get("record_name") or "", item["message"]]
        lines.append("| " + " | ".join(str(cell).replace("|", "/") for cell in cells) + " |")
    if len(findings) > MAX_ROWS_IN_ISSUE:
        lines.append(f"\n...and {len(findings) - MAX_ROWS_IN_ISSUE} more.")
    return "\n".join(lines)


def format_issue(report, findings):
    count = len(findings)
    title = f"Data check: {report} - {count} issue{'' if count == 1 else 's'}"
    body = [f"Values that cannot be right were found in **{report}**.", "", _rows(findings), ""]
    if count >= FLOOD_THRESHOLD:
        body.append(
            f"**{count} findings is unusually many.** The tables in this report may have been "
            "misread; check the table extraction before fixing rows one by one."
        )
    body.append("_Check each source page. It may be an error in the report or a misread of the table._")
    return title, "\n".join(body)


def format_comment(findings, kind):
    where = "found by a new upload scan" if kind == "upload" else "served to a user in an answer"
    return f"{len(findings)} more finding(s), {where}:\n\n{_rows(findings)}"


# --- sending ----------------------------------------------------------------

def _spec(config):
    env = {key: value for key, value in os.environ.items() if key.startswith("GITHUB_")}
    return ServerSpec(command=config["resolved"], args=config["args"], env=env)


def _call(config, tool_name, patterns, values):
    """Call a tool; values: {concept: value} mapped onto the tool's own parameter names."""
    def arguments(tool):
        keys = {
            "owner": find_parameter(tool, lambda key: key == "owner", "owner"),
            "repo": find_parameter(tool, lambda key: key == "repo", "repo"),
            "title": find_parameter(tool, lambda key: key == "title", "title"),
            "body": find_parameter(tool, lambda key: key in ("body", "text", "comment"), "body"),
            "labels": find_parameter(tool, lambda key: key == "labels", "labels"),
            "issue_number": find_parameter(tool, lambda key: "number" in key, "issue_number"),
        }
        return {keys[name]: value for name, value in values.items()}

    return call_tool(_spec(config), lambda tools: pick_tool(tools, tool_name, patterns), arguments)


def _issue_number(text):
    """The issue number in the create-issue result (JSON text, or a URL as fallback)."""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("number"), int):
            return data["number"]
    except ValueError:
        pass
    tail = text.rstrip("/ ").rsplit("/", 1)[-1]
    if tail.isdigit():
        return int(tail)
    raise McpError("GitHub did not return an issue number.")


def send(report, findings, kind):
    """Create the report's issue, or comment on it if it exists. Blocking."""
    config = _config()
    base = {"owner": config["owner"], "repo": config["repo"]}
    number = store.issue_for(report)
    if number:
        _call(config, config["comment_tool"], _COMMENT_PATTERNS,
              {**base, "issue_number": number, "body": format_comment(findings, kind)})
        return number
    title, body = format_issue(report, findings)
    result = _call(config, config["create_tool"], _CREATE_PATTERNS,
                   {**base, "title": title, "body": body, "labels": [LABEL]})
    number = _issue_number(result)
    store.remember_issue(report, number)
    return number


def _handle(report, findings, kind):
    fresh = store.unsent(findings, "github")
    if not fresh:
        return
    if not all(guard.allowed() for guard in _guards):
        log.warning("GitHub issue held back (rate limit or cooldown); %d finding(s) pending", len(fresh))
        return
    try:
        number = send(report, fresh, kind)
    except Exception as error:
        _guards[0].failed()
        log.warning("GitHub issue not sent (%s); will retry later", error)
        return
    store.mark_sent(fresh, "github")
    for guard in _guards:
        guard.succeeded()
    log.info("GitHub issue #%s updated: %d finding(s) for %s", number, len(fresh), report)


_worker = BackgroundWorker(_handle, name="github-issues")


def submit(report, findings, kind="answer"):
    """Queue the findings if GitHub is on. Returns an Event, or None when off."""
    if not findings or not enabled():
        return None
    if approvals.required():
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
    for guard in _guards:
        guard.reset()


if __name__ == "__main__":
    # python -m integrations.github --test   -> opens one clearly labelled test issue
    import sys

    print(status())
    if "--test" in sys.argv:
        if not enabled():
            raise SystemExit(1)
        fake = [{"message": "Test finding (safe to close)", "section": "Test", "page_number": 1, "record_name": "test",
                 "fingerprint": "test", "rule": "test"}]
        title, body = format_issue("Test report", fake)
        config = _config()
        try:
            result = _call(config, config["create_tool"], _CREATE_PATTERNS,
                           {"owner": config["owner"], "repo": config["repo"], "title": "TEST - " + title, "body": body})
        except BaseException as error:  # noqa: BLE001 - show the root cause, not a task-group trace
            while getattr(error, "exceptions", None):
                error = error.exceptions[0]
            print(f"Test failed for {config['owner']}/{config['repo']}: {error}")
            raise SystemExit(1)
        print("Test issue created: #%s" % _issue_number(result))
