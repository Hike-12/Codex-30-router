"""The stdio server and the client check used by init."""

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings
from mcp.shared.exceptions import McpError
from mcp.types import ToolAnnotations

from . import RouterError
from .dashboard import dashboard_html
from .instructions import GUIDE, render
from .links import link_status
from .router import Router

ROUTER_TOOLS = (
    "get_quota_status",
    "pick_best_route",
    "record_dispatch",
    "report_rate_limit",
    "check_run_health",
    "save_handoff",
    "read_handoff",
    "clear_handoff",
    "get_rules",
    "update_rules",
)
TOOLS = (*ROUTER_TOOLS, "get_dashboard_html")


def build_server(router: Router) -> FastMCP:
    # FastMCP v1 otherwise opens the current project's .env at startup.
    Settings.model_config["env_file"] = None
    instructions = None
    if os.environ.get("T3_ROUTER_VERIFY_ONLY") != "1" and (router.paths.router / GUIDE).is_file():
        try:
            links = link_status(router.paths.router)
            if links.current and "linked" in links.files.values():
                # Never inject arbitrary text from global files or an edited guide into MCP.
                instructions = render(router.get_rules()).decode()
        except RouterError:
            pass  # Keep diagnostics and the remaining tools available.
    server = FastMCP("t3-router", instructions=instructions, log_level="WARNING")

    def get_dashboard_html() -> str:
        """Return a read-only HTML snapshot. Render it inline with html_preview and html_render."""
        return dashboard_html(router.get_quota_status())

    uri = "ui://t3-router/dashboard"
    server.resource(uri, mime_type="text/html;profile=mcp-app")(get_dashboard_html)
    server.add_tool(
        get_dashboard_html,
        structured_output=True,
        meta={"ui": {"resourceUri": uri}},
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    for name in ROUTER_TOOLS:
        server.add_tool(
            getattr(router, name),
            name=name,
            structured_output=True,
            annotations=ToolAnnotations(
                readOnlyHint=name
                in {"get_rules", "get_quota_status", "check_run_health", "read_handoff"},
                destructiveHint=name in {"clear_handoff", "save_handoff", "update_rules"},
                openWorldHint=False,
            ),
        )
    return server


def mcp_config(router: Router) -> dict[str, dict[str, object]]:
    params = launch_parameters(router)
    config = params.model_dump(include={"command", "args", "env"}, exclude_none=True)
    return {"mcpServers": {"t3-router": config}}


def launch_parameters(router: Router) -> StdioServerParameters:
    # Preserve the virtual environment's interpreter path, including symlinks on macOS.
    python = Path(sys.executable).absolute()
    launcher = python.with_name("t3-router.exe" if os.name == "nt" else "t3-router")
    env = {"T3_HOME": str(router.paths.t3)}
    if os.environ.get("T3_ROUTER_HOME"):
        env["T3_ROUTER_HOME"] = str(router.paths.router)
    if launcher.is_file():
        return StdioServerParameters(command=str(launcher), args=["serve"], env=env)
    return StdioServerParameters(
        command=str(python),
        args=["-P", "-m", "t3_router", "serve"],
        env=env,
    )


async def verify_server(params: StdioServerParameters) -> None:
    # Verification must never regenerate a stale guide, including during a dry run.
    params = params.model_copy(update={"env": {**(params.env or {}), "T3_ROUTER_VERIFY_ONLY": "1"}})
    try:
        async with (
            asyncio.timeout(30),
            stdio_client(params) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            result = await client.list_tools()
    except (OSError, McpError, ExceptionGroup):
        raise RouterError(
            "Could not start the stdio server. Check the t3-router installation and try again."
        ) from None
    if {tool.name for tool in result.tools} != set(TOOLS):
        raise RouterError("The installed MCP server exposes an unexpected set of tools.")
