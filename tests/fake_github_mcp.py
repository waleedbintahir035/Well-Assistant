"""A stand-in GitHub MCP server for tests: records every call instead of sending it."""

import json
import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-github")


def _log(entry):
    path = os.environ["GITHUB_FAKE_LOG"]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


@server.tool()
def create_issue(owner: str, repo: str, title: str, body: str = "", labels: list[str] | None = None) -> str:
    """Create an issue."""
    with open(os.environ["GITHUB_FAKE_LOG"], "a+", encoding="utf-8") as handle:
        handle.seek(0)
        number = 100 + sum(1 for line in handle if '"create"' in line)
    _log({"action": "create", "owner": owner, "repo": repo, "title": title, "body": body, "labels": labels or []})
    return json.dumps({"number": number})


@server.tool()
def add_issue_comment(owner: str, repo: str, issue_number: int, body: str) -> str:
    """Comment on an issue."""
    _log({"action": "comment", "issue_number": issue_number, "body": body})
    return json.dumps({"id": 1})


if __name__ == "__main__":
    server.run("stdio")
