"""CLI commands for finn.no Torget (general marketplace)."""

import json
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from ..client import FinnClient
from ..marketplaces.torget import (
    CONDITION_FILTER,
    SELLER_FILTER,
    SORT_MAP,
    TorgetClient,
)
from . import torget_ads

app = typer.Typer(help="finn.no Torget — second-hand general marketplace.")
console = Console()
err = Console(stderr=True)

# ── ads sub-group ─────────────────────────────────────────────────────────────
_ads_app = typer.Typer(help="Administrer egne Torget-annonser.")
app.add_typer(_ads_app, name="ads")


@_ads_app.command("list")
def torget_ads_list(
    state: Annotated[str, typer.Option("--state", "-s", help="active, all, rejected, expired, done")] = "active",
) -> None:
    """List egne annonser på Torget."""
    from .ads import ads_list
    ads_list(marketplace="torget", state=state)


_ads_app.command("create")(torget_ads.create)
_ads_app.command("edit")(torget_ads.edit)
_ads_app.command("images")(torget_ads.images)

SORT_HELP = (
    "Sort order. Options: newest (default), oldest, relevance, "
    "price-asc, price-desc, distance. "
    "'distance' sorts by proximity to --location or your current IP location."
)


def _price_str(ad) -> str:
    if ad.price is None:
        return "–"
    if ad.price == 0:
        return "Gratis"
    return f"{ad.price:,} kr".replace(",", "\u202f")


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="Search terms")],
    limit: Annotated[int, typer.Option("--limit", "-n", help="Number of results to show")] = 20,
    page: Annotated[int, typer.Option("--page", "-p", help="Page number")] = 1,
    sort: Annotated[str, typer.Option("--sort", "-s", help=SORT_HELP)] = "newest",
    price_min: Annotated[int | None, typer.Option("--price-min", help="Minimum price (NOK)")] = None,
    price_max: Annotated[int | None, typer.Option("--price-max", help="Maximum price (NOK)")] = None,
    location: Annotated[
        str | None,
        typer.Option(
            "--location", "-l",
            help=(
                "Filter by location. Norwegian county/city names are recognised directly "
                "(e.g. Oslo, Akershus, Rogaland, Trondheim). "
                "Unknown names are geocoded via Nominatim and fall back to distance sort."
            ),
        ),
    ] = None,
    condition: Annotated[
        str | None,
        typer.Option(
            "--condition", "-c",
            help=(
                "Minimum condition: this one or better, e.g. 'good' also finds like-new and new. "
                f"Best first: {', '.join(CONDITION_FILTER)}"
            ),
        ),
    ] = None,
    condition_only: Annotated[
        list[str] | None,
        typer.Option(
            "--condition-only",
            help="Exactly this condition, e.g. 'good' for Pent brukt only. Repeat for several.",
        ),
    ] = None,
    seller: Annotated[
        str | None, typer.Option("--seller", help=f"Only {' or '.join(SELLER_FILTER)} sellers")
    ] = None,
    trade_type: Annotated[
        str,
        typer.Option("--type", help=(
            "Ad type: offered (default: for sale or given away), sale, free, "
            "wanted (Ønskes kjøpt: people who want to buy) or all"
        )),
    ] = "offered",
    plain: Annotated[bool, typer.Option("--plain", help="Plain text output, one ad per line (pipe-friendly)")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output the result as JSON")] = False,
) -> None:
    """Search for ads on Torget.

    The query supports quoted phrases, parentheses and AND / OR / NOT, e.g.
    '("iphone 15 pro" OR "iphone 15pro") AND ("128 gb" OR 128gb)'.
    """
    if sort not in SORT_MAP:
        err.print(
            f"[red]Unknown sort value:[/red] {sort!r}. "
            f"Valid options: {', '.join(SORT_MAP)}"
        )
        raise typer.Exit(1)

    coords = None
    if sort == "distance" and not location:
        # Auto-detect location from IP
        with FinnClient() as finn:
            coords = finn.get_ip_location()
        if coords:
            if not plain:
                console.print(
                    f"[dim]Detecting location via IP: {coords.city or f'{coords.lat:.2f},{coords.lon:.2f}'}[/dim]"
                )
        else:
            err.print("[yellow]Warning:[/yellow] Could not determine location via IP. Distance sort may be inaccurate.")

    with FinnClient() as finn:
        client = TorgetClient(finn)
        try:
            result = client.search(
                query,
                page=page,
                sort=sort,
                price_min=price_min,
                price_max=price_max,
                location=location,
                coords=coords,
                condition=condition,
                condition_only=condition_only,
                seller=seller,
                trade_type=trade_type,
            )
        except Exception as e:
            err.print(f"[red]Error:[/red] {e}")
            raise typer.Exit(1)

    ads = result.ads[:limit]

    if as_json:
        print(json.dumps({**result.to_dict(), "ads": [a.to_dict() for a in ads]}, ensure_ascii=False, indent=2))
        return

    if not ads:
        console.print("No results found.")
        raise typer.Exit(0)

    if plain:
        for ad in ads:
            loc_str = ad.location or "–"
            print(f"{_price_str(ad):<14} {loc_str:<22} {ad.title}")
    else:
        # Build subtitle showing active filters
        filters: list[str] = []
        if location:
            filters.append(f"sted: {location}")
        if price_min is not None:
            filters.append(f"fra {price_min:,} kr".replace(",", "\u202f"))
        if price_max is not None:
            filters.append(f"til {price_max:,} kr".replace(",", "\u202f"))
        if condition:
            best = next(iter(CONDITION_FILTER))
            filters.append(f"tilstand: {condition}" + ("" if condition == best else " eller bedre"))
        if condition_only:
            filters.append("tilstand: " + "/".join(condition_only))
        if seller:
            filters.append(f"selger: {seller}")
        if trade_type != "offered":
            filters.append(f"type: {trade_type}")
        filter_str = escape(f"  [{', '.join(filters)}]") if filters else ""

        total_str = f"{result.total:,}".replace(",", "\u202f") if result.total else "?"
        console.print(
            f"\n[bold]Torget:[/bold] [cyan]{escape(query)}[/cyan]{filter_str} — "
            f"viser {len(ads)} av {total_str} treff (side {page})\n"
        )

        table = Table(
            box=box.SIMPLE,
            show_header=True,
            header_style="bold cyan",
            show_edge=False,
            padding=(0, 1),
        )
        table.add_column("#", style="dim", width=3, justify="right", no_wrap=True)
        table.add_column("Pris", justify="right", width=11, no_wrap=True)
        table.add_column("Sted", width=18, no_wrap=True, overflow="ellipsis")
        table.add_column("Tittel", overflow="ellipsis")

        for i, ad in enumerate(ads, start=1):
            title = Text(ad.title, no_wrap=True)
            title.stylize(f"link {ad.url}")
            table.add_row(str(i), _price_str(ad), ad.location or "–", title)

        console.print(table)
