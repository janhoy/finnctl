# finnctl MCP server

`finnctl mcp` is a local [Model Context Protocol](https://modelcontextprotocol.io) server. It lets AI agents search finn.no, read ads, and manage your own ads. It uses the same [Python library](core.md) as the [CLI](cli.md).

It runs over stdio only: your MCP client starts it as a subprocess on your machine. There is no network listener.

## Setup

Install finnctl as in the [README](../README.md#install) (you only need [uv](https://docs.astral.sh/uv/)); the server is the `finnctl mcp` command. Pick one way to run it:

| Source | Command |
|--------|---------|
| Installed tool | `uv tool install 'finnctl[cli,mcp] @ git+https://github.com/janhoy/finnctl'`, then `finnctl mcp` |
| GitHub (no install) | `uvx --from 'finnctl[cli,mcp] @ git+https://github.com/janhoy/finnctl' finnctl mcp` |
| Local checkout | `uv run --directory /path/to/finnctl --extra cli --extra mcp finnctl mcp` |

`finnctl-mcp` is the same server as a command of its own. It needs only the `mcp` extra, without the CLI's dependencies, but then you can't run `finnctl login`.

### Claude Code

```sh
claude mcp add finnctl -- finnctl mcp

# with write tools enabled:
claude mcp add finnctl -- finnctl mcp --allow-write

# from a checkout:
claude mcp add finnctl -- uv run --directory /path/to/finnctl --extra cli --extra mcp finnctl mcp --allow-write
```

Add `--scope user` to make it available in every project. Check with `claude mcp list`, or `/mcp` inside a session.

### Claude Desktop

Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "finnctl": {
      "command": "finnctl",
      "args": ["mcp"]
    }
  }
}
```

Claude Desktop doesn't see your terminal's `PATH`, so it may not find `finnctl`. Then use its full path: run `which finnctl` (macOS/Linux) or `where finnctl` (Windows); with uv it is usually `~/.local/bin/finnctl`.

### Other clients

Any MCP client that can launch a stdio server works. Give it the command and arguments from the table above.

### Trying it out

The [MCP Inspector](https://github.com/modelcontextprotocol/inspector) lets you browse the tools, see their schemas, and call them by hand:

```sh
npx @modelcontextprotocol/inspector finnctl mcp
```

## Options

| Flag | Env var | Default | Description |
|------|---------|---------|-------------|
| `--allow-write` | `FINNCTL_MCP_ALLOW_WRITE=1` | off | Register the tools that change your ads on finn.no |
| `--log-level` | `FINNCTL_MCP_LOG_LEVEL` | `WARNING` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. Logs go to stderr. |

## Tools

### Always available

| Tool | What it does | Needs login |
|------|--------------|:-----------:|
| `search_torget` | Search Torget (second-hand goods) by keywords (with phrases and AND / OR / NOT), price, location, condition, private or dealer seller, ad type and sort order | |

The search filters default to what people usually mean. `condition="good"` finds good condition *or better*; `condition_only` gives exactly the listed conditions. `bedrooms_min=3` finds 3 or more bedrooms, as finn.no's own "3+" filter does; finn.no has no exact count. Torget searches leave out "Ønskes kjøpt" ads (people who want to buy) unless `trade_type` is `wanted` or `all`. Other filters, such as `price_max`, narrow the rest.
| `search_homes_for_sale` | Search homes for sale by type, ownership form, bedrooms, area, price and location | |
| `search_homes_for_rent` | Search homes for rent. The price is the monthly rent. | |
| `get_listing` | Full details of any public ad by finnkode: description, key facts, facilities, viewings, address, coordinates and images | |
| `session_status` | Whether a finn.no session is available, and for which user | |
| `list_my_ads` | Your own ads, filtered by state and marketplace | ✓ |
| `get_my_ad` | The editable content of one of your ads, as finn.no's ad editor sees it | ✓ |
| `list_cached_ads` | Ads saved in the local cache (`~/.finnctl/cache`) | |
| `cache_my_ad` | Download one of your ads and its images to the local cache | ✓ |
| `list_my_ad_images` | The images of one of your Torget ads, with positions and URLs | ✓ |

All of these are marked read-only except `cache_my_ad`, which writes to the local cache but never touches finn.no.

### Write tools (`--allow-write` only)

| Tool | What it does |
|------|--------------|
| `pause_ad` | Hide one of your active ads from search results. The ad is not deleted. |
| `push_ad` | Upload a cached ad's content back to finn.no, with an optional new price |
| `republish_ad` | Re-list an ad so it shows up as new (see [CLI: pause and republish](cli.md#pause-and-republish)) |
| `delete_cached_ad` | Delete an ad from the local cache |
| `edit_my_ad` | Change the title, description and/or price of one of your Torget ads. A published ad needs `live=true`, and the change is visible at once. |
| `edit_my_ad_images` | Add (from local files), remove and reorder the images of one of your Torget ads. A published ad needs `live=true`, and the change is visible at once. |
| `create_draft_torget_ad` | Create a new Torget ad as an unpublished draft: title, description, category, price, condition, the category's own fields (brand, model, size, …) and images from local files |

These tools, except `create_draft_torget_ad`, are marked *destructive*, so MCP clients ask you before running them. `create_draft_torget_ad` only adds a draft, but it still needs `--allow-write`. The server's instructions also tell the agent to confirm first.

`push_ad`, `republish_ad` and `create_draft_torget_ad` never publish anything. `edit_my_ad` and `edit_my_ad_images` save a draft without publishing it, but on a published ad they change the live ad, and only when the agent passes `live=true`. They leave the ad as a draft and return an `edit_url` that you open in a browser to review and publish.

Without `--allow-write`, these tools are not registered at all, so an agent cannot call them by mistake.

### Inputs and results

- Filters such as sort order, property types, ownership forms and ad states are fixed choices in each tool's input schema. Agents see the valid values without guessing.
- Locations work as in the CLI: a county name or a finn.no location code. See [CLI: locations](cli.md#locations).
- Search tools take `page` and `limit` (up to 100 per call; a finn.no page holds 50-53 ads). Results include `total` and `last_page`, so an agent can page through.
- Every tool returns structured content with an output schema: the library's dataclasses (`HomeSearchResult`, `Listing`, `MyAdsResult`, …) as JSON.
- Errors come back as tool errors with a message the agent can act on. Examples: "No finn.no ad with finnkode 123", "Not logged in … ask the user to run `finnctl login`", "finn.no returned HTTP 503".

## Login

There is no login tool, because logging in is interactive. The server reads the session that the CLI saves (`~/.finnctl/session.json`):

```sh
finnctl login
```

The session is read on every call, so you can log in while the server is running. When a tool needs a session and there is none, or it has expired, the agent is told to ask you to run `finnctl login`.

No tool ever returns the session cookie. `session_status` returns only your email and finn.no user IDs.

## Example prompts

Searching and comparing:

> Find 3-bedroom flats for rent in Oslo under 25 000 kr a month that allow pets. Show the five with the most space per krone.

The agent calls `search_homes_for_rent` with `property_types=["leilighet"]`, `bedrooms_min=3`, `price_max=25000` and `location="Oslo"`. It then calls `get_listing` on each candidate to read `key_info.animals_allowed`, the deposit and the area.

> I have 5 million. Compare freehold terraced houses in Akershus with flats in Oslo: what do I get for the money?

> Is anyone giving away a children's bike in Bergen? Size 20".

> I'm selling an iPhone 15 Pro 128 GB in good condition. What do private sellers ask for one in "Pent brukt" condition?

The agent calls `search_torget` with `query='("iphone 15 pro" OR "iphone 15pro") AND ("128 gb" OR 128gb)'`, `condition_only=["good"]` (Pent brukt only: `condition="good"` would also count like-new and new phones), `seller="private"` and `limit=100` (a whole page), and reads every page up to `last_page`. It drops Max and Plus models by title, and sold ads, then works out the price spread.

> Summarize ad 482706095: total monthly cost (shared costs plus loan on the collective debt), what's included, and red flags in the description.

Your own ads:

> Which of my ads have been up longest? Suggest a lower price for each, based on similar ads on Torget right now.

> Rewrite the description of my ad 123456789 to be more appealing, and show me the new text.

With `--allow-write`:

> Republish my expired ads with prices 10 % lower, and give me the edit links.

> Pause all my active ski ads.

> Make the photo of the box the main picture in my iPhone ad, and remove the screenshot of the home screen.

The agent calls `list_my_ad_images`, looks at the images, and calls `edit_my_ad_images` with `order` and `remove`. The ad is published, so it asks you before passing `live=true`.

> Make a draft ad for my iPhone 15 Pro 128 GB, natural titanium, no marks, 83 % battery. Price it at about the average for private sellers in "Pent brukt" condition. Use all the photos in ~/Pictures/iphone15/.

The agent checks prices with `search_torget`, looks at the photos, writes the text, and calls `create_draft_torget_ad` with `category="Mobiltelefoner"`, `condition="good"`, `attributes={"mobile_brand": "Apple", "mobile_model": "iPhone 15", "mobile_memory_size": "128 GB"}` and the image paths. You open the returned `edit_url`, choose shipping, and publish.

The agent uses `list_my_ads` to find the ads, `search_torget` to check comparable prices, and then `republish_ad` or `pause_ad`. Your client asks you to approve each write call.

**"Which of my ads have been out for over a week? Suggest a lower price for each, one at a time."**

The agent calls `list_my_ads`, finds each ad's `published` date with `search_torget`, compares prices of similar ads, and suggests a change. When you agree, it calls `edit_my_ad` with the new `price` (and `title`, if agreed) and `live=true`, then reads the ad back with `get_listing` to check.

## Troubleshooting

- **The server doesn't start.** Run the command from your config in a terminal. It should sit silently, waiting for input on stdin; press Ctrl-C to exit. Errors show up on stderr.
- **More detail.** Add `--log-level DEBUG` to see every HTTP request the server makes, on stderr.
- **Odd or missing data.** finn.no's internal endpoints change from time to time. When a structured source fails, finnctl logs a warning and falls back to parsing HTML (see [core.md](core.md#how-finnctl-talks-to-finnno)). Please report persistent problems.
