# finnctl

Tools for [finn.no](https://www.finn.no), Norway's largest classifieds marketplace: a Python library, a command-line tool (`finnctl`), and an MCP server (`finnctl-mcp`) that gives AI agents the same abilities.

Search Torget, homes for sale and homes for rent, read the full details of any ad, and manage your own ads.

Licensed under the [Apache License, Version 2.0](LICENSE.txt).

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install 'finnctl[cli,mcp] @ git+https://github.com/janhoy/finnctl'
```

This installs both commands. Use `finnctl[cli]` for the CLI alone or `finnctl[mcp]` for the MCP server alone.

## CLI

```sh
finnctl lettings search --type leilighet --bedrooms-min 2 --location Oslo --price-max 25000
```

Run `finnctl --help` for all commands. To manage your own ads, log in first with `finnctl login`. See [docs/cli.md](docs/cli.md) for more.

## MCP server

Add it to Claude Code:

```sh
claude mcp add finnctl -- uvx --from 'finnctl[mcp] @ git+https://github.com/janhoy/finnctl' finnctl-mcp
```

Then ask, for example: *"Find 3-bedroom flats for rent in Oslo under 25 000 kr a month and summarize the best two."*

The server is read-only unless you start it with `--allow-write`. See [docs/mcp.md](docs/mcp.md) for the tools, Claude Desktop setup, and login.

## Documentation

- [docs/cli.md](docs/cli.md): every CLI command, with examples
- [docs/mcp.md](docs/mcp.md): the MCP server, its tools, and example prompts
- [docs/core.md](docs/core.md): the Python API, and how finnctl talks to finn.no

## Development

```sh
git clone https://github.com/janhoy/finnctl && cd finnctl
uv sync --group dev --extra cli --extra mcp
uv run ruff check . && uv run pytest -q
```

The tests run offline.
