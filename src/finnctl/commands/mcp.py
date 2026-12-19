"""CLI: `finnctl mcp`, the MCP server for AI agents."""

from typing import Annotated

import typer


def mcp(
    allow_write: Annotated[bool, typer.Option(
        "--allow-write", envvar="FINNCTL_MCP_ALLOW_WRITE",
        help="Also expose tools that change your ads on finn.no.",
    )] = False,
    log_level: Annotated[str, typer.Option(
        "--log-level", envvar="FINNCTL_MCP_LOG_LEVEL", case_sensitive=False,
        help="Log level for logging to stderr: DEBUG, INFO, WARNING or ERROR.",
    )] = "WARNING",
) -> None:
    """Run the MCP server for AI agents, over stdio.

    Your MCP client (Claude Code, Claude Desktop, …) starts this command itself;
    you don't run it by hand. Read-only unless --allow-write is given. Tools for
    your own ads use the session from `finnctl login`.

    \b
    Example:
      claude mcp add finnctl -- finnctl mcp
    """
    if log_level.upper() not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise typer.BadParameter("use DEBUG, INFO, WARNING or ERROR", param_hint="--log-level")
    try:
        from ..mcp_server.server import run
    except ImportError:
        typer.echo(
            "The MCP server needs the mcp extra. Reinstall with:\n"
            "  uv tool install 'finnctl[cli,mcp] @ git+https://github.com/janhoy/finnctl'",
            err=True,
        )
        raise typer.Exit(1) from None
    run(allow_write=allow_write, log_level=log_level.upper())
