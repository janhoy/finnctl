"""
The finnctl MCP server (stdio).

A thin adapter: every tool validates its input, runs a finnctl core-library call
in a worker thread (the core uses synchronous httpx), and returns the core's own
result dataclasses, from which FastMCP derives each tool's output schema.

stdout carries the MCP protocol, so nothing here may print; logs go to stderr.
"""

from __future__ import annotations

import argparse
import functools
import logging
import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypeVar

import anyio
import httpx
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .. import auth
from ..client import FinnClient, SearchResult
from ..marketplaces import ad_put
from ..marketplaces.ad_cache import AdCache
from ..marketplaces.ad_create import DraftResult, create_draft_ad
from ..marketplaces.ad_edit import AdEdit, edit_ad
from ..marketplaces.ad_get import fetch_ad_payload, image_uris, marketplace_from_payload
from ..marketplaces.ad_images import AdImages, edit_ad_images, list_ad_images
from ..marketplaces.ad_republish import RepublishResult, republish_ad
from ..marketplaces.lettings import LettingsClient, RentalSearchResult
from ..marketplaces.listing import Listing, ListingNotFoundError, get_listing
from ..marketplaces.my_items import MyAdsResult, MyItemsClient
from ..marketplaces.realestate import HomeSearchResult, RealestateClient
from ..marketplaces.torget import TorgetClient

log = logging.getLogger("finnctl.mcp")

T = TypeVar("T")

# ── enums (kept in step with the core maps; see tests/test_mcp_server.py) ─────

TorgetSort = Literal["newest", "oldest", "relevance", "price-asc", "price-desc", "distance"]
TorgetCondition = Literal["new", "like-new", "good", "used", "needs-repair"]
TorgetSeller = Literal["private", "dealer"]
TorgetTradeType = Literal["sale", "free", "wanted"]
TorgetSearchTradeType = Literal["offered", "sale", "free", "wanted", "all"]
HomesSort = Literal["newest", "oldest", "price-asc", "price-desc", "area-asc", "area-desc"]
LettingsSort = Literal["newest", "price-asc", "price-desc", "area-asc", "area-desc", "relevance"]
HomesPropertyType = Literal["enebolig", "hus", "tomannsbolig", "leilighet", "rekkehus", "garasje"]
LettingsPropertyType = Literal[
    "enebolig", "hus", "tomannsbolig", "leilighet", "rekkehus", "garasje",
    "hytte", "hybel", "bofellesskap", "andre",
]
Ownership = Literal["selveier", "eier", "borettslag", "andel", "aksje", "obligasjon"]
AdState = Literal["active", "aktiv", "all", "alle", "rejected", "avvist", "expired", "utløpt", "done", "ferdig"]

# ── shared parameter types ────────────────────────────────────────────────────

Location = Annotated[
    str | None,
    Field(description=(
        "Area filter. A Norwegian county name (e.g. 'Oslo', 'Akershus', 'Rogaland') "
        "or a hierarchical finn.no location code: '0.<county>' / '1.<county>.<municipality>' / "
        "'2.<county>.<municipality>.<district>', e.g. '2.20007.20110.23007'."
    )),
]
Page = Annotated[int, Field(ge=1, le=50, description="Result page (1-based). See last_page in the result.")]
Limit = Annotated[int, Field(ge=1, le=100, description=(
    "Maximum ads to return from the page. A finn.no page holds 50-53 ads; "
    "use 100 to get the whole page when reading every page."
))]
PriceMin = Annotated[int | None, Field(ge=0, description="Minimum price in NOK.")]
PriceMax = Annotated[int | None, Field(ge=0, description="Maximum price in NOK.")]
IdOrName = Annotated[
    str,
    Field(pattern=r"^[\w-][\w.-]{0,99}$", description="The ad's finn ID, or the name of a locally cached ad."),
]
CacheName = Annotated[
    str | None,
    Field(pattern=r"^[\w-][\w.-]{0,99}$", description="Cache folder name to use instead of the finn ID."),
]

INSTRUCTIONS = """\
Tools for finn.no, Norway's largest classifieds marketplace.

- Search Torget (second-hand goods), homes for sale, and homes for rent, then use
  get_listing with an ad's id (its finnkode) for full details.
- All prices are NOK. For homes for rent, the price is the monthly rent.
- Search results come in pages: use `page`, and `total` / `last_page` in the result.
- Tools about the user's own ads need a finn.no session. If one fails with "not logged
  in", ask the user to run `finnctl login` in a terminal; there is no login tool.
"""

WRITE_NOTE = """
- Write tools are enabled: pause_ad, push_ad and republish_ad change the user's live
  ads on finn.no. Confirm with the user before using them. push_ad and republish_ad
  leave the ad as a draft and return an edit URL the user must open to publish.
- create_draft_torget_ad makes a new Torget ad as an unpublished draft, with images
  from local files. Only the user can publish it, from the returned edit URL.
- edit_my_ad changes an ad's title, description or price, and edit_my_ad_images adds,
  removes and reorders its images. On a published ad both need live=true and change
  the live ad at once. Use these, not push_ad, to change a published Torget ad.
"""

READ_ONLY_NOTE = """
- This server is read-only: it cannot change ads on finn.no. If the user wants that,
  tell them to restart the server with --allow-write.
"""


# ── lifespan & helpers ────────────────────────────────────────────────────────

@dataclass
class AppState:
    finn: FinnClient


@asynccontextmanager
async def _lifespan(_server: FastMCP) -> AsyncIterator[AppState]:
    finn = FinnClient()
    try:
        yield AppState(finn=finn)
    finally:
        finn.close()


def _finn(ctx: Context) -> FinnClient:
    return ctx.request_context.lifespan_context.finn


NOT_LOGGED_IN = (
    "Not logged in to finn.no (or the session has expired). Ask the user to run "
    "`finnctl login` in a terminal, then try again."
)


def _session() -> auth.Session:
    session = auth.load_session()
    if session is None:
        raise ToolError(NOT_LOGGED_IN)
    return session


async def _call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """
    Run a blocking core call in a worker thread, and turn the core's exceptions
    into ToolErrors with messages an agent can act on.
    """
    try:
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
    except ToolError:
        raise
    except auth.SessionExpiredError as e:
        raise ToolError(NOT_LOGGED_IN) from e
    except ListingNotFoundError as e:
        raise ToolError(str(e)) from e
    except FileNotFoundError as e:
        if "image" in str(e).lower():
            raise ToolError(str(e)) from e
        raise ToolError(
            f"{e}. Use list_cached_ads to see what is cached, or cache_my_ad to cache it."
        ) from e
    except ValueError as e:
        raise ToolError(str(e)) from e
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        if status in (401, 403):
            raise ToolError(NOT_LOGGED_IN) from e
        if status == 404:
            raise ToolError(f"finn.no has no such page ({e.request.url.path}).") from e
        raise ToolError(f"finn.no returned HTTP {status} for {e.request.url.path}.") from e
    except httpx.HTTPError as e:
        raise ToolError(f"Could not reach finn.no: {e}") from e


def _limited(result: T, limit: int) -> T:
    result.ads = result.ads[:limit]  # type: ignore[attr-defined]
    return result


READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


# ── server ────────────────────────────────────────────────────────────────────

def build_server(*, allow_write: bool = False) -> FastMCP:
    """Create the server. Write tools are registered only when allow_write is true."""
    mcp = FastMCP(
        "finnctl",
        instructions=INSTRUCTIONS + (WRITE_NOTE if allow_write else READ_ONLY_NOTE),
        lifespan=_lifespan,
    )
    _register_search_tools(mcp)
    _register_my_ads_tools(mcp)
    if allow_write:
        _register_write_tools(mcp)
    return mcp


def _register_search_tools(mcp: FastMCP) -> None:

    @mcp.tool(title="Search Torget", annotations=READ)
    async def search_torget(
        ctx: Context,
        query: Annotated[str, Field(min_length=1, description=(
            "Search words, e.g. 'barnesykkel 20 tommer'. Supports Solr-style syntax: "
            "\"quoted phrases\", (parentheses), AND / OR / NOT in upper case. "
            "Sellers write the same thing in different ways, so cover the variants: "
            "'(\"iphone 15 pro\" OR \"iphone 15pro\") AND (\"128 gb\" OR 128gb)'."
        ))],
        sort: TorgetSort = "newest",
        price_min: PriceMin = None,
        price_max: PriceMax = None,
        location: Annotated[str | None, Field(description=(
            "County or city name (e.g. 'Oslo', 'Trondheim'), or a finn.no location code. "
            "Unknown place names are geocoded and results sorted by distance from them."
        ))] = None,
        condition: Annotated[TorgetCondition | None, Field(description=(
            "Minimum condition: this one or better. Best first: new (Helt ny, unopened), "
            "like-new (Som ny), good (Pent brukt - i god stand), used (Godt brukt - visibly "
            "used), needs-repair (Må fikses). 'good' finds good, like-new and new, which is "
            "what 'in good condition' usually means; use price_max to keep new items out "
            "of reach, or condition_only."
        ))] = None,
        condition_only: Annotated[list[TorgetCondition] | None, Field(description=(
            "Exactly these conditions, e.g. ['good'] for 'Pent brukt' only, as when comparing "
            "prices with an item in that condition. Instead of condition, not with it."
        ))] = None,
        seller: Annotated[TorgetSeller | None, Field(description="Only private sellers or only dealers.")] = None,
        trade_type: Annotated[TorgetSearchTradeType, Field(description=(
            "offered (default): ads selling or giving away, which is what someone looking for "
            "a thing wants. sale (Til salgs) or free (Gis bort) narrow that. wanted (Ønskes "
            "kjøpt) finds people who want to buy, e.g. to gauge demand when selling; all "
            "finds every type."
        ))] = "offered",
        page: Page = 1,
        limit: Limit = 20,
    ) -> SearchResult:
        """Search finn.no Torget, the second-hand marketplace for general goods.

        Price 0 means the item is given away for free. sort='distance' without a
        location sorts by distance from this machine's approximate (IP) location.

        NOT also matches an ad's structured fields: an ad whose model field is
        "iPhone 15/Plus/Pro/Max" is dropped by 'NOT max', so filter titles
        afterwards instead of excluding broad words. Each ad has seller
        ('private'/'dealer'), published (ISO time) and sold; sold ads stay listed
        for a while. For price analysis, fetch every page (see last_page) with
        limit=100.
        """
        finn = _finn(ctx)
        coords = None
        if sort == "distance" and not location:
            coords = await _call(finn.get_ip_location)
        result = await _call(
            TorgetClient(finn).search, query, sort=sort, page=page,
            price_min=price_min, price_max=price_max, location=location, coords=coords,
            condition=condition, condition_only=condition_only, seller=seller, trade_type=trade_type,
        )
        return _limited(result, limit)

    @mcp.tool(title="Search homes for sale", annotations=READ)
    async def search_homes_for_sale(
        ctx: Context,
        query: Annotated[str | None, Field(description="Optional keywords, e.g. 'peis hage'.")] = None,
        property_types: Annotated[list[HomesPropertyType] | None, Field(description="Any of these types.")] = None,
        ownership: Annotated[list[Ownership] | None, Field(description=(
            "Ownership forms: selveier (freehold), borettslag/andel (housing cooperative), aksje, obligasjon."
        ))] = None,
        bedrooms_min: Annotated[int | None, Field(ge=0, description=(
            "At least this many bedrooms, like finn.no's own '3+' filter: '3 bedrooms' finds 3 or "
            "more. finn.no has no maximum or exact count, and caps the filter at 5+."
        ))] = None,
        area_min: Annotated[int | None, Field(ge=0, description="Minimum living area in m².")] = None,
        price_min: PriceMin = None,
        price_max: PriceMax = None,
        location: Location = None,
        sort: HomesSort = "newest",
        page: Page = 1,
        limit: Limit = 20,
    ) -> HomeSearchResult:
        """Search homes for sale on finn.no (Bolig til salgs).

        price is the asking price (prisantydning); total_price includes fees and
        collective debt. Results include new-development projects, whose price and
        area are the lowest ("from") values.
        """
        result = await _call(
            RealestateClient(_finn(ctx)).search, query, page=page, sort=sort,
            price_min=price_min, price_max=price_max, property_types=property_types,
            bedrooms_min=bedrooms_min, ownership_types=ownership, area_min=area_min,
            location=location,
        )
        return _limited(result, limit)

    @mcp.tool(title="Search homes for rent", annotations=READ)
    async def search_homes_for_rent(
        ctx: Context,
        query: Annotated[str | None, Field(description="Optional keywords, e.g. 'møblert balkong'.")] = None,
        property_types: Annotated[list[LettingsPropertyType] | None, Field(description=(
            "Any of these types. hybel = bedsit/studio, bofellesskap = room in a shared flat."
        ))] = None,
        bedrooms_min: Annotated[int | None, Field(ge=0, description=(
            "At least this many bedrooms, like finn.no's own '3+' filter: '3 bedrooms' finds 3 or "
            "more. finn.no has no maximum or exact count, and caps the filter at 5+."
        ))] = None,
        area_min: Annotated[int | None, Field(ge=0, description="Minimum living area in m².")] = None,
        price_min: Annotated[int | None, Field(ge=0, description="Minimum monthly rent in NOK.")] = None,
        price_max: Annotated[int | None, Field(ge=0, description="Maximum monthly rent in NOK.")] = None,
        location: Location = None,
        sort: LettingsSort = "newest",
        page: Page = 1,
        limit: Limit = 20,
    ) -> RentalSearchResult:
        """Search homes for rent on finn.no (Bolig til leie). rent is per month in NOK."""
        result = await _call(
            LettingsClient(_finn(ctx)).search, query, page=page, sort=sort,
            price_min=price_min, price_max=price_max, property_types=property_types,
            bedrooms_min=bedrooms_min, area_min=area_min, location=location,
        )
        return _limited(result, limit)

    @mcp.tool(name="get_listing", title="Get ad details", annotations=READ)
    async def get_listing_details(
        ctx: Context,
        finnkode: Annotated[str, Field(pattern=r"^\d+$", description="The ad's finnkode (the id in search results).")],
    ) -> Listing:
        """Full details of any public finn.no ad: description, price, key facts, facilities,
        viewings, address and coordinates, and image URLs.

        Works for every marketplace. Torget and realestate ads have the richest
        data (source='structured'); other verticals are best-effort (source='html').
        key_info uses stable snake_case keys, e.g. total_price, shared_cost_monthly,
        bedrooms, usable_area_m2, construction_year, deposit, condition, category.
        """
        return await _call(get_listing, _finn(ctx), finnkode)


def _register_my_ads_tools(mcp: FastMCP) -> None:

    @mcp.tool(title="List my ad's images", annotations=READ)
    async def list_my_ad_images(
        ctx: Context,
        finn_id: Annotated[str, Field(pattern=r"^\d+$", description="The finn ID of one of the user's own Torget ads.")],
    ) -> AdImages:
        """The images of one of the user's Torget ads, with their positions (1 = main picture)
        and URLs. state is 'draft' (not published) or 'edit' (published)."""
        session = _session()
        return await _call(list_ad_images, _finn(ctx), session, finn_id)

    @mcp.tool(title="finn.no session status", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def session_status() -> dict[str, Any]:
        """Whether a finn.no login session is available, and for which user.

        The session is shared with the finnctl CLI; `finnctl login` creates it.
        """
        session = auth.load_session()
        if session is None:
            return {"logged_in": False, "hint": "Ask the user to run `finnctl login` in a terminal."}
        # Read-only: look up a missing identity, but don't write the session file.
        session = await _call(auth.refresh_identity, session, save=False)
        return {"logged_in": True, **session.to_dict()}

    @mcp.tool(title="List my ads", annotations=READ)
    async def list_my_ads(
        ctx: Context,
        state: AdState = "active",
        marketplace: Annotated[str | None, Field(description=(
            "Only this marketplace: torget, bil, eiendom, bolig-leie, båt, mc, jobb."
        ))] = None,
    ) -> MyAdsResult:
        """The logged-in user's own ads, with status, price and last update. Requires login."""
        session = _session()
        return await _call(MyItemsClient(_finn(ctx), session).fetch_all, marketplace=marketplace, state=state)

    @mcp.tool(title="Get my ad (editable data)", annotations=READ)
    async def get_my_ad(
        ctx: Context,
        finn_id: Annotated[str, Field(pattern=r"^\d+$", description="The finn ID of one of the user's own ads.")],
    ) -> dict[str, Any]:
        """The full editable content of one of the user's own ads (title, description,
        price, category, images…), as finn.no's ad editor sees it. Requires login."""
        session = _session()
        payload = await _call(fetch_ad_payload, _finn(ctx), session, finn_id)
        return {
            "finn_id": finn_id,
            "marketplace": marketplace_from_payload(payload),
            "state": payload.get("state"),
            "data": payload.get("data", {}),
        }

    @mcp.tool(title="List locally cached ads", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    async def list_cached_ads() -> list[dict[str, Any]]:
        """Ads saved locally (in ~/.finnctl/cache) by cache_my_ad or the finnctl CLI.
        A cached ad can be pushed back to finn.no or republished."""
        return [ad.to_dict() for ad in await _call(AdCache.list)]

    @mcp.tool(
        title="Cache my ad locally",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def cache_my_ad(
        ctx: Context,
        finn_id: Annotated[str, Field(pattern=r"^\d+$", description="The finn ID of one of the user's own ads.")],
        name: CacheName = None,
    ) -> dict[str, Any]:
        """Download one of the user's own ads, with its images, to the local cache
        (~/.finnctl/cache), overwriting any earlier copy. Does not change anything on
        finn.no. Requires login."""
        session = _session()
        finn = _finn(ctx)
        payload = await _call(fetch_ad_payload, finn, session, finn_id)
        uris = image_uris(payload)
        folder = await _call(
            AdCache.save, finn_id, payload, uris, name=name, marketplace=marketplace_from_payload(payload)
        )
        return {
            "finn_id": finn_id,
            "name": folder.name,
            "folder": str(folder),
            "title": payload.get("data", {}).get("title", ""),
            "image_count": len(uris),
        }


def _register_write_tools(mcp: FastMCP) -> None:

    @mcp.tool(
        title="Pause my ad",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    )
    async def pause_ad(ctx: Context, id_or_name: IdOrName) -> dict[str, Any]:
        """Hide (pause) one of the user's active ads from finn.no search results.
        The ad is not deleted. Changes a live ad: confirm with the user first."""
        session = _session()
        finn_id = AdCache.resolve_finn_id(id_or_name)
        await _call(ad_put.pause_ad, _finn(ctx), session, finn_id)
        return {"finn_id": finn_id, "paused": True}

    @mcp.tool(
        title="Push cached ad to finn.no",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    )
    async def push_ad(
        ctx: Context,
        id_or_name: IdOrName,
        price: Annotated[int | None, Field(ge=0, description="New price in NOK (optional).")] = None,
    ) -> dict[str, Any]:
        """Upload a locally cached ad back to finn.no, replacing the live ad's title,
        description, images and price. The ad is left as a draft: the user must open
        the returned edit_url to review and publish. Confirm with the user first."""
        session = _session()
        payload = await _call(AdCache.load_ad, id_or_name)
        finn_id = await _call(AdCache.finn_id_of, id_or_name)
        edit_url = await _call(ad_put.push_ad, _finn(ctx), session, finn_id, payload, price=price)
        return {"finn_id": finn_id, "edit_url": edit_url, "price": price}

    @mcp.tool(
        name="republish_ad",
        title="Republish my ad",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    )
    async def republish_my_ad(
        ctx: Context,
        id_or_name: IdOrName,
        price: Annotated[int | None, Field(ge=0, description="New price in NOK (optional).")] = None,
        name: CacheName = None,
    ) -> RepublishResult:
        """Re-list one of the user's ads so it shows up as new.

        Expired ad: nothing is uploaded unless a new price is given; the user just
        opens edit_url to publish. Active ad: it is paused, re-cached and re-uploaded.
        Either way the user must open edit_url to publish. Confirm with the user first.
        """
        session = _session()
        return await _call(republish_ad, _finn(ctx), session, id_or_name, name=name, price=price)

    @mcp.tool(
        title="Edit my ad",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    )
    async def edit_my_ad(
        ctx: Context,
        finn_id: Annotated[str, Field(pattern=r"^\d+$", description="The finn ID of one of the user's own Torget ads.")],
        title: Annotated[str | None, Field(min_length=1, max_length=120, description="New title.")] = None,
        description: Annotated[str | None, Field(min_length=1, description=(
            "New ad text, replacing the whole description. Plain text; blank lines separate paragraphs."
        ))] = None,
        price: Annotated[int | None, Field(ge=0, description="New price in NOK (ads for sale only).")] = None,
        live: Annotated[bool, Field(description=(
            "Required for a published ad (state 'edit'): the change is then visible at once. "
            "Drafts are saved without publishing either way."
        ))] = False,
    ) -> AdEdit:
        """Change the title, description and/or price of one of the user's Torget ads, in one save.

        Fields left out are kept, as are images, category and condition. The result lists
        each change as from/to. finn.no validates a published ad's change before it is
        saved. On a published ad this changes the live ad at once, so get the user's
        go-ahead and pass live=true. Confirm with the user first.
        """
        session = _session()
        return await _call(
            edit_ad, _finn(ctx), session, finn_id, title=title, description=description,
            price=price, live=live, progress=lambda msg: log.info(msg),
        )

    @mcp.tool(
        title="Edit my ad's images",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    )
    async def edit_my_ad_images(
        ctx: Context,
        finn_id: Annotated[str, Field(pattern=r"^\d+$", description="The finn ID of one of the user's own Torget ads.")],
        add: Annotated[list[str] | None, Field(description=(
            "Absolute paths of image files on this machine to add after the current images. "
            "They get the next positions, so remove and order can refer to them."
        ))] = None,
        remove: Annotated[list[int] | None, Field(description="Positions (1-based) to remove.")] = None,
        order: Annotated[list[int] | None, Field(description=(
            "Positions to put first, in this order; the rest keep their order after them. "
            "[3] makes image 3 the main picture."
        ))] = None,
        live: Annotated[bool, Field(description=(
            "Required for a published ad (state 'edit'): the change is then visible at once. "
            "Drafts are saved without publishing either way."
        ))] = False,
    ) -> AdImages:
        """Add, remove and reorder the images of one of the user's Torget ads, in one save.

        Call list_my_ad_images first to see the positions. Everything is checked before
        anything is uploaded. On a published ad this changes the live ad at once, so get
        the user's go-ahead and pass live=true. Confirm with the user first.
        """
        session = _session()
        return await _call(
            edit_ad_images, _finn(ctx), session, finn_id, add=add or [], remove=remove or [],
            order=order or [], live=live, progress=lambda msg: log.info(msg),
        )

    @mcp.tool(
        title="Create Torget draft ad",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    async def create_draft_torget_ad(
        ctx: Context,
        title: Annotated[str, Field(min_length=1, max_length=120, description="Ad headline.")],
        description: Annotated[str, Field(min_length=1, description="Ad text. Plain text; blank lines separate paragraphs.")],
        category: Annotated[str, Field(min_length=1, description=(
            "finn.no category: its label ('Mobiltelefoner'), its path "
            "('Telefoner og tilbehør > Mobiltelefoner') or its numeric id. "
            "An unknown or ambiguous name fails with the close matches."
        ))],
        price: Annotated[int | None, Field(ge=0, description="Price in NOK. Required for trade_type 'sale'.")] = None,
        condition: Annotated[TorgetCondition | None, Field(description=(
            "new (Helt ny), like-new (Som ny), good (Pent brukt - i god stand), "
            "used (Godt brukt), needs-repair (Må fikses)."
        ))] = None,
        trade_type: TorgetTradeType = "sale",
        attributes: Annotated[dict[str, str] | None, Field(description=(
            "The category's own fields by name, with an option's label or value, e.g. "
            "{'mobile_brand': 'Apple', 'mobile_model': 'iPhone 15', 'mobile_memory_size': '128 GB'}. "
            "A wrong field or option fails with the valid ones, before anything is uploaded."
        ))] = None,
        image_paths: Annotated[list[str] | None, Field(description=(
            "Absolute paths of image files on this machine (jpg, png, heic, webp), in display "
            "order: the first is the main picture."
        ))] = None,
        finn_id: Annotated[str | None, Field(pattern=r"^\d+$", description=(
            "Fill in an existing draft instead of creating a new one, e.g. to retry after an error."
        ))] = None,
    ) -> DraftResult:
        """Create a new Torget ad as an unpublished draft, with images.

        Nothing is published: the draft is invisible to others until the user opens
        edit_url, checks it, and publishes it there (shipping and payment options
        are chosen in that step). `violations` lists anything finn.no still wants.
        Confirm the text, price and images with the user first.
        """
        session = _session()
        return await _call(
            create_draft_ad, _finn(ctx), session, title=title, description=description,
            category=category, price=price, condition=condition, trade_type=trade_type,
            attributes=attributes, image_paths=image_paths or [], finn_id=finn_id,
            progress=lambda msg: log.info(msg),
        )

    @mcp.tool(
        title="Delete cached ad",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False),
    )
    async def delete_cached_ad(id_or_name: IdOrName) -> dict[str, Any]:
        """Delete a locally cached ad from ~/.finnctl/cache. Does not touch finn.no."""
        folder = await _call(AdCache.delete, id_or_name)
        return {"deleted": str(folder)}


# ── entry point ───────────────────────────────────────────────────────────────

def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def run(*, allow_write: bool = False, log_level: str = "WARNING") -> None:
    """Serve over stdio until the client disconnects. Used by `finnctl mcp`."""
    # stdout is the protocol channel: all logging must go to stderr.
    logging.basicConfig(
        stream=sys.stderr,
        level=log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("starting finnctl MCP server (allow_write=%s)", allow_write)
    build_server(allow_write=allow_write).run("stdio")


def main(argv: list[str] | None = None) -> None:
    """The `finnctl-mcp` command: the same as `finnctl mcp`, without the CLI's dependencies."""
    parser = argparse.ArgumentParser(
        prog="finnctl-mcp",
        description="finn.no MCP server (stdio transport). The same as `finnctl mcp`.",
    )
    parser.add_argument(
        "--allow-write",
        action="store_true",
        default=_env_flag("FINNCTL_MCP_ALLOW_WRITE"),
        help="Expose tools that change your ads on finn.no. Also enabled by FINNCTL_MCP_ALLOW_WRITE=1.",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("FINNCTL_MCP_LOG_LEVEL", "WARNING").upper(),
        choices=LOG_LEVELS,
        help="Log level for stderr logging (default WARNING, or FINNCTL_MCP_LOG_LEVEL).",
    )
    args = parser.parse_args(argv)
    run(allow_write=args.allow_write, log_level=args.log_level)

if __name__ == "__main__":
    main()
