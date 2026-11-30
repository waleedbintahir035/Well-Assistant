"""A stand-in Slack MCP server for tests: records every post instead of sending it."""

import json
import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-slack")


@server.tool()
def slack_post_message(channel_id: str, text: str) -> str:
    """Post a message to a Slack channel."""
    with open(os.environ["SLACK_FAKE_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps({"channel_id": channel_id, "text": text}) + "\n")
    return json.dumps({"ok": True})


if __name__ == "__main__":
    server.run("stdio")
