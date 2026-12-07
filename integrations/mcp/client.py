"""Calling one tool on an MCP server over stdio (the app is the MCP client)."""

import asyncio

DEFAULT_TIMEOUT_SECONDS = 45


class McpError(RuntimeError):
    """The MCP server could not do what was asked."""


def _result_text(result):
    return " ".join(getattr(part, "text", "") for part in getattr(result, "content", []) or []).strip()


async def _call(spec, choose_tool, build_arguments):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    parameters = StdioServerParameters(command=spec.command, args=list(spec.args), env=dict(spec.env))
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            tool = choose_tool(listed.tools)
            result = await session.call_tool(tool.name, build_arguments(tool))
            # The attribute is is_error in mcp 2.x and isError in 1.x.
            if getattr(result, "is_error", False) or getattr(result, "isError", False):
                raise McpError(_result_text(result) or "The MCP server reported an error.")
            return _result_text(result)


def call_tool(spec, choose_tool, build_arguments, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Start the server, pick a tool from its list, call it, return its text. Blocking.

    choose_tool(tools) -> tool; build_arguments(tool) -> dict.
    Raises McpError / TimeoutError on failure.
    """
    return asyncio.run(asyncio.wait_for(_call(spec, choose_tool, build_arguments), timeout))


async def _list(spec):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    parameters = StdioServerParameters(command=spec.command, args=list(spec.args), env=dict(spec.env))
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.list_tools()).tools


def list_tools(spec, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Connect and return the server's tools without calling any of them. Blocking."""
    return asyncio.run(asyncio.wait_for(_list(spec), timeout))
