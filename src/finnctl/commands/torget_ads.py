"""CLI: create Torget draft ads, and edit the text, price and images of your Torget ads."""

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from ..auth import SessionExpiredError
from ..client import FinnClient
from ..marketplaces.ad_create import CONDITIONS, TRADE_TYPES, create_draft_ad
from ..marketplaces.ad_edit import edit_ad
from ..marketplaces.ad_images import AdImages, edit_ad_images, list_ad_images

console = Console()
err = Console(stderr=True)


def _session():
    from .ads import _require_session
    return _require_session()


def _fail(e: Exception) -> None:
    if isinstance(e, SessionExpiredError):
        err.print(f"[red]{e}[/red]")
    else:
        err.print(f"[red]Error:[/red] {escape(str(e))}")
    raise typer.Exit(1)


def _attributes(pairs: list[str] | None) -> dict[str, str]:
    attrs = {}
    for pair in pairs or []:
        name, sep, value = pair.partition("=")
        if not sep or not name.strip():
            err.print(f"[red]--attr takes name=value, got:[/red] {escape(pair)}")
            raise typer.Exit(1)
        attrs[name.strip()] = value.strip()
    return attrs


def _positions(text: str | None) -> list[int]:
    if not text:
        return []
    try:
        return [int(p) for p in text.replace(" ", "").split(",") if p]
    except ValueError:
        err.print(f"[red]Positions are numbers separated by commas, got:[/red] {escape(text)}")
        raise typer.Exit(1)


def create(
    title: Annotated[str, typer.Option("--title", "-t", help="Ad headline")],
    category: Annotated[str, typer.Option(
        "--category", "-c",
        help="Category label ('Mobiltelefoner'), path ('Telefoner og tilbehør > Mobiltelefoner') or id",
    )],
    description: Annotated[str | None, typer.Option("--description", "-d", help="Ad text")] = None,
    description_file: Annotated[Path | None, typer.Option(
        "--description-file", "-f", help="Read the ad text from this file ('-' for stdin)", allow_dash=True,
    )] = None,
    price: Annotated[int | None, typer.Option("--price", "-p", help="Price in NOK (required for a sale)")] = None,
    condition: Annotated[str | None, typer.Option(
        "--condition", help=f"Condition: {', '.join(CONDITIONS)}",
    )] = None,
    trade_type: Annotated[str, typer.Option("--type", help=f"Ad type: {', '.join(TRADE_TYPES)}")] = "sale",
    attr: Annotated[list[str] | None, typer.Option(
        "--attr", "-a",
        help="The category's own field as name=value, e.g. mobile_brand=Apple. Repeat for several.",
    )] = None,
    image: Annotated[list[Path] | None, typer.Option(
        "--image", "-i", help="Image file. Repeat for several; the first is the main picture.",
    )] = None,
    draft: Annotated[str | None, typer.Option(
        "--draft", help="Fill in this existing draft (finn ID) instead of creating a new one",
    )] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Output the result as JSON")] = False,
) -> None:
    """Create a new Torget ad as an unpublished draft.

    Nothing is published: open the edit link that is printed to check the ad,
    choose shipping, and publish it on finn.no.

    \b
    Example:
      finnctl torget ads create -t "iPhone 15 Pro 128 GB" -c Mobiltelefoner -p 5300 \\
        --condition good -a mobile_brand=Apple -a "mobile_model=iPhone 15" \\
        -a "mobile_memory_size=128 GB" -f annonse.txt -i forside.jpg -i bakside.jpg
    """
    if (description is None) == (description_file is None):
        err.print("[red]Give the ad text with either --description or --description-file.[/red]")
        raise typer.Exit(1)
    if description_file is not None:
        description = (typer.get_text_stream("stdin").read() if str(description_file) == "-"
                       else description_file.read_text(encoding="utf-8"))
    attributes = _attributes(attr)
    session = _session()
    with FinnClient() as finn:
        try:
            result = create_draft_ad(
                finn, session, title=title, description=description, category=category,
                price=price, condition=condition, trade_type=trade_type, attributes=attributes,
                image_paths=image or [], finn_id=draft,
                progress=None if as_json else (lambda m: console.print(f"[dim]{escape(m)}[/dim]")),
            )
        except Exception as e:  # noqa: BLE001 - shown to the user
            _fail(e)
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return
    console.print(f"\n[green]Draft saved[/green] (not published): [bold]{escape(result.title)}[/bold]")
    console.print(f"  Category: {escape(result.category)}")
    console.print(f"  Images:   {result.images}")
    for v in result.violations:
        console.print(f"  [yellow]finn.no wants:[/yellow] {escape(str(v.get('field')))}: {escape(str(v.get('message')))}")
    console.print(f"\nOpen to check and publish: [link={result.edit_url}]{result.edit_url}[/link]")


def images(
    finn_id: Annotated[str, typer.Argument(help="The finn ID of one of your Torget ads")],
    add: Annotated[list[Path] | None, typer.Option(
        "--add", "-a", help="Image file to add at the end. Repeat for several.",
    )] = None,
    remove: Annotated[str | None, typer.Option(
        "--remove", "-r", help="Positions to remove, e.g. 3 or 2,5",
    )] = None,
    order: Annotated[str | None, typer.Option(
        "--order", "-o",
        help="Positions to put first, in this order, e.g. 4,1. The rest keep their order after them.",
    )] = None,
    live: Annotated[bool, typer.Option(
        "--live", help="Allow changing a published ad. The change is visible at once.",
    )] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output the result as JSON")] = False,
) -> None:
    """List, add, remove and reorder the images of one of your Torget ads.

    With no options, lists the images with their positions. Added images get the
    next positions after the current ones, so --remove and --order can refer to
    them too. A draft (new or expired ad) is saved without publishing; a
    published ad needs --live, and the change is visible at once.

    \b
    Examples:
      finnctl torget ads images 123456789                       # list
      finnctl torget ads images 123456789 --order 3             # image 3 first
      finnctl torget ads images 123456789 --remove 9,11
      finnctl torget ads images 123456789 --add ny.jpg --order 5 --live
    """
    session = _session()
    changing = bool(add or remove or order)
    with FinnClient() as finn:
        try:
            if changing:
                result = edit_ad_images(
                    finn, session, finn_id, add=add or [], remove=_positions(remove),
                    order=_positions(order), live=live,
                    progress=None if as_json else (lambda m: console.print(f"[dim]{escape(m)}[/dim]")),
                )
            else:
                result = list_ad_images(finn, session, finn_id)
        except Exception as e:  # noqa: BLE001 - shown to the user
            _fail(e)
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return
    _print_images(result, changing)


def _print_images(result: AdImages, changing: bool) -> None:
    state = "published" if result.state == "edit" else result.state
    if changing and result.changed:
        where = "on the published ad" if result.live else "in the draft (not published)"
        console.print(f"\n[green]Images saved {where}.[/green]")
    elif changing:
        console.print("\nNothing to change.")
    console.print(f"\n[bold]Images of {result.finn_id}[/bold] ({state}, {len(result.images)}):")
    for img in result.images:
        size = f"{img.width}×{img.height}" if img.width and img.height else ""
        console.print(f"  {img.position:>2}  {size:<11} [link={img.url}]{img.uri}[/link]")
    console.print(f"\nEdit page: [link={result.edit_url}]{result.edit_url}[/link]")


def edit(
    finn_id: Annotated[str, typer.Argument(help="The finn ID of one of your Torget ads")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="New title")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d", help="New description")] = None,
    description_file: Annotated[Path | None, typer.Option(
        "--description-file", "-f", help="Read the new description from a file ('-' for stdin)", allow_dash=True,
    )] = None,
    price: Annotated[int | None, typer.Option("--price", "-p", min=0, help="New price in NOK")] = None,
    live: Annotated[bool, typer.Option(
        "--live", help="Allow changing a published ad. The change is visible at once.",
    )] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Output the result as JSON")] = False,
) -> None:
    """Change the title, description or price of one of your Torget ads.

    Only the fields you give change. A draft (new or expired ad) is saved without
    publishing; a published ad needs --live, and the change is visible at once.

    \b
    Examples:
      finnctl torget ads edit 123456789 --price 100 --live
      finnctl torget ads edit 123456789 -t "Ny tittel" -f tekst.txt --live
    """
    if description is not None and description_file is not None:
        err.print("[red]Give --description or --description-file, not both[/red]")
        raise typer.Exit(1)
    if description_file is not None:
        import sys
        description = sys.stdin.read() if str(description_file) == "-" else description_file.read_text()
    if title is None and description is None and price is None:
        err.print("[red]Nothing to change: give --title, --description(-file) or --price[/red]")
        raise typer.Exit(1)
    session = _session()
    with FinnClient() as finn:
        try:
            result = edit_ad(
                finn, session, finn_id, title=title, description=description, price=price, live=live,
                progress=None if as_json else (lambda m: console.print(f"[dim]{escape(m)}[/dim]")),
            )
        except Exception as e:  # noqa: BLE001 - shown to the user
            _fail(e)
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return
    if not result.changed:
        console.print("Nothing to change: the ad already has these values.")
        return
    where = "on the published ad" if result.live else "in the draft (not published)"
    console.print(f"\n[green]Saved {where}:[/green]")
    for name, change in result.changes.items():
        if name == "description":
            console.print(f"  description: {len(change['from'] or '')} → {len(change['to'])} characters")
        else:
            console.print(f"  {name}: {escape(str(change['from']))} → {escape(str(change['to']))}")
    console.print(f"\nEdit page: [link={result.edit_url}]{result.edit_url}[/link]")
