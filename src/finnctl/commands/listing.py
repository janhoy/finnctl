"""CLI command: show the full details of any public finn.no ad."""

import json as jsonlib
from typing import Annotated

import httpx
import typer
from rich.console import Console

from ..client import FinnClient
from ..marketplaces.listing import Listing, ListingNotFoundError, get_listing

console = Console()
err = Console(stderr=True)

# Human labels for Listing.key_info keys, in display order. Unknown keys
# (e.g. torget category-specific extras) are shown as-is after these.
_LABELS = {
    "category": "Kategori",
    "condition": "Tilstand",
    "property_type": "Boligtype",
    "ownership": "Eieform",
    "bedrooms": "Soverom",
    "rooms": "Rom",
    "floor": "Etasje",
    "construction_year": "Byggeår",
    "primary_area_m2": "P-rom (m²)",
    "usable_area_m2": "BRA (m²)",
    "internal_usable_area_m2": "BRA-i (m²)",
    "external_usable_area_m2": "BRA-e (m²)",
    "open_area_m2": "TBA (m²)",
    "plot_area_m2": "Tomt (m²)",
    "energy_label": "Energimerking",
    "total_price": "Totalpris",
    "shared_cost_monthly": "Felleskost/mnd.",
    "collective_debt": "Fellesgjeld",
    "tax_value": "Formuesverdi",
    "sales_costs": "Omkostninger",
    "deposit": "Depositum",
    "rent_includes": "Inkluderer",
    "rental_period_from": "Leie fra",
    "rental_period_to": "Leie til",
    "furnishing": "Møblering",
    "animals_allowed": "Dyr tillatt",
    "housing_cooperative": "Borettslag",
    "project_name": "Prosjekt",
    "project_phase": "Fase",
    "project_development_start": "Byggestart",
    "project_sale_start": "Salgsstart",
    "project_completion": "Overtakelse",
}
_MONEY_KEYS = {"total_price", "shared_cost_monthly", "collective_debt", "tax_value", "sales_costs", "deposit"}


def _kr(value: int | None) -> str:
    return "–" if value is None else f"{value:,} kr".replace(",", " ")


def _fmt(key: str, value) -> str:
    if key in _MONEY_KEYS and isinstance(value, int):
        return _kr(value)
    if isinstance(value, bool):
        return "Ja" if value else "Nei"
    return str(value)


def ad(
    finnkode: Annotated[str, typer.Argument(help="The ad's finnkode (FINN-kode)")],
    json_out: Annotated[bool, typer.Option("--json", help="Output the full listing as JSON")] = False,
) -> None:
    """Show the full details of any public ad (torget, eiendom, leie, bil, …)."""
    with FinnClient() as finn:
        try:
            listing = get_listing(finn, finnkode)
        except ValueError as e:
            err.print(f"[red]{e}[/red]")
            raise typer.Exit(1)
        except ListingNotFoundError as e:
            err.print(f"[red]{e}[/red]")
            raise typer.Exit(1)
        except httpx.HTTPError as e:
            err.print(f"[red]Could not fetch ad {finnkode}:[/red] {e}")
            raise typer.Exit(1)

    if json_out:
        print(jsonlib.dumps(listing.to_dict(), ensure_ascii=False, indent=2))
        return
    _print_listing(listing)


def _print_listing(listing: Listing) -> None:
    console.print(f"\n[bold]{listing.title}[/bold]")
    if listing.status:
        console.print(f"[yellow]{listing.status}[/yellow]")
    if listing.address or listing.area_name:
        console.print(f"[dim]{listing.address or listing.area_name}[/dim]")
    console.print(f"[link={listing.url}]{listing.url}[/link]\n")

    if listing.price is not None:
        console.print(f"{listing.price_label or 'Pris'}: [bold]{_kr(listing.price)}[/bold]")

    keys = [k for k in _LABELS if k in listing.key_info] + [k for k in listing.key_info if k not in _LABELS]
    if keys:
        console.print()
        for k in keys:
            console.print(f"  {_LABELS.get(k, k)}: {_fmt(k, listing.key_info[k])}")

    if listing.facilities:
        console.print(f"\n[bold]Fasiliteter:[/bold] {', '.join(listing.facilities)}")
    if listing.viewings:
        console.print(f"[bold]Visning:[/bold] {'; '.join(listing.viewings)}")

    if listing.description:
        console.print("\n[bold]Beskrivelse[/bold]")
        console.print(listing.description, markup=False, highlight=False)
    for heading, text in listing.sections.items():
        console.print(f"\n[bold]{heading}[/bold]")
        console.print(text, markup=False, highlight=False)

    console.print(f"\n[dim]{len(listing.images)} bilder · oppdatert {listing.updated or '–'}[/dim]")
