"""
finnctl MCP server: finn.no tools for AI agents, over stdio.

Run with ``finnctl mcp`` (install the ``cli`` and ``mcp`` extras), or
``finnctl-mcp`` with the ``mcp`` extra alone. Read-only by default;
pass ``--allow-write`` (or set FINNCTL_MCP_ALLOW_WRITE=1) to also expose tools
that change your ads on finn.no.
"""

from .server import build_server, main, run

__all__ = ["build_server", "main", "run"]
