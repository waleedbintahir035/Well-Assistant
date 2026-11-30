"""Finding a server's tool and filling its parameters.

Servers differ in names (channel_id vs channel, create_issue vs issue_create),
so tools are discovered from list_tools rather than hard-coded.
"""

from .client import McpError


def pick_tool(tools, wanted, patterns):
    """The configured tool, else the first tool matching a pattern.

    patterns: [(words that must all appear, words that must not appear), ...]
    tried in order, matched on the lower-cased tool name.
    """
    by_name = {tool.name: tool for tool in tools}
    if wanted:
        if wanted not in by_name:
            raise McpError(f"The MCP server has no tool named '{wanted}'.")
        return by_name[wanted]
    for required, forbidden in patterns:
        for tool in tools:
            name = tool.name.lower()
            if all(word in name for word in required) and not any(word in name for word in forbidden):
                return tool
    raise McpError("The MCP server offers no suitable tool for this action.")


def find_parameter(tool, matches, default):
    """The tool's own parameter name for a concept: first schema property where matches(key) holds."""
    properties = (getattr(tool, "inputSchema", None) or {}).get("properties", {})
    return next((key for key in properties if matches(key.lower())), default)
