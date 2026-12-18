"""
finnctl MCP server: finn.no tools for AI agents, over stdio.

Run with ``finnctl-mcp`` (install the ``mcp`` extra). Read-only by default;
pass ``--allow-write`` (or set FINNCTL_MCP_ALLOW_WRITE=1) to also expose tools
that change your ads on finn.no.
"""

from .server import build_server, main

__all__ = ["build_server", "main"]
