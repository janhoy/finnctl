"""Torget (general marketplace) client for finn.no.

Results come from finn.no's JSON search API (the one the search page itself
calls). If that internal endpoint fails, the client falls back to the
schema.org JSON-LD embedded in the HTML search page.
"""

import logging
from collections.abc import Iterable
from datetime import UTC, datetime

from ..client import Coordinates, FinnClient, SearchAd, SearchResult, StructuredDataError
from . import search_docs

log = logging.getLogger("finnctl")

SEARCH_PATH = "/recommerce/forsale/search"
SEARCH_API_PATH = "/recommerce/forsale/search/api/search/SEARCH_ID_BAP_COMMON"

# Map user-friendly sort names to finn.no API values.
# finn.no supports: PUBLISHED_DESC, PUBLISHED_ASC, RELEVANCE, CLOSEST, PRICE_DESC, PRICE_ASC
SORT_MAP: dict[str, str] = {
    "newest":     "PUBLISHED_DESC",
    "oldest":     "PUBLISHED_ASC",
    "relevance":  "RELEVANCE",
    "price-asc":  "PRICE_ASC",
    "price-desc": "PRICE_DESC",
    "distance":   "CLOSEST",
}

# Search filters: user-friendly names → finn.no filter values (from the API's
# own filter list, "Tilstand", "Privat/forhandler" and "Type annonse").
# CONDITION_FILTER is ordered best first: "good or better" is a prefix of it.
CONDITION_FILTER: dict[str, str] = {
    "new":          "1",  # Helt ny - Uåpnet/med lapp
    "like-new":     "2",  # Som ny - Ikke synlig brukt
    "good":         "3",  # Pent brukt - I god stand
    "used":         "4",  # Godt brukt - Synlig brukt
    "needs-repair": "5",  # Må fikses - Noen mangler/ødelagte deler
}
SELLER_FILTER: dict[str, str] = {
    "private": "1",
    "dealer":  "3",
}
TRADE_TYPE_FILTER: dict[str, str] = {
    "sale":   "1",  # Til salgs
    "free":   "2",  # Gis bort
    "wanted": "3",  # Ønskes kjøpt
}
# What a search's trade_type means. The default, "offered", is what someone
# looking for a thing wants: ads selling it or giving it away, not people
# wanting to buy one ("Ønskes kjøpt"), which only come with "wanted" or "all".
SEARCH_TRADE_TYPES: dict[str, list[str]] = {
    "offered": ["sale", "free"],
    "sale":    ["sale"],
    "free":    ["free"],
    "wanted":  ["wanted"],
    "all":     [],
}

CONDITION_MAP = {
    "https://schema.org/NewCondition":        "Ny",
    "https://schema.org/UsedCondition":       "Brukt",
    "https://schema.org/RefurbishedCondition": "Renovert",
    "https://schema.org/DamagedCondition":    "Skadet",
}


class TorgetClient:
    """
    Client for finn.no Torget (second-hand general marketplace).
    Uses FinnClient for HTTP and HTML parsing.
    """

    def __init__(self, finn: FinnClient) -> None:
        self._finn = finn

    def search(
        self,
        query: str,
        *,
        page: int = 1,
        sort: str = "newest",
        price_min: int | None = None,
        price_max: int | None = None,
        location: str | None = None,
        coords: Coordinates | None = None,
        condition: str | None = None,
        condition_only: Iterable[str] | None = None,
        seller: str | None = None,
        trade_type: str = "offered",
    ) -> SearchResult:
        """Search Torget.

        `query` goes to finn.no's search engine as is, so it accepts quoted phrases,
        parentheses and AND / OR / NOT.

        `condition` is a minimum: "good" finds good, like-new and new items, which is
        what "a phone in good condition" usually means. `condition_only` takes a list
        of CONDITION_FILTER keys and finds exactly those, e.g. ["good"] for "Pent
        brukt" only. Give one or the other. `seller` takes one of SELLER_FILTER's keys.

        `trade_type` takes a SEARCH_TRADE_TYPES key. The default, "offered", finds ads
        selling or giving things away; "wanted" ads (people who want to buy) only come
        with trade_type="wanted" or "all". Raises ValueError for unknown values.
        """
        finn_sort = SORT_MAP.get(sort, sort)  # allow raw finn.no values as fallback

        params: dict = {"q": query, "sort": finn_sort}
        if page > 1:
            params["page"] = page
        if price_min is not None:
            params["price_from"] = price_min
        if price_max is not None:
            params["price_to"] = price_max
        if condition is not None and not isinstance(condition, str):
            raise ValueError("condition takes one value (this or better); use condition_only for a list")
        if condition and condition_only:
            raise ValueError("Give condition (this or better) or condition_only (exactly these), not both")
        wanted = conditions_at_least(condition) if condition else list(condition_only or [])
        if wanted:
            params["condition"] = [_filter_value(CONDITION_FILTER, c, "condition") for c in wanted]
        if seller:
            params["dealer_segment"] = _filter_value(SELLER_FILTER, seller, "seller")
        types = SEARCH_TRADE_TYPES.get(trade_type or "offered")
        if types is None:
            raise ValueError(f"Unknown trade_type {trade_type!r}. Valid: {', '.join(SEARCH_TRADE_TYPES)}")
        if types:
            params["trade_type"] = [TRADE_TYPE_FILTER[t] for t in types]

        # Location: area code for geographic filtering; coordinates for CLOSEST sort
        if location:
            finn_code, geocoded = self._finn.resolve_location(location)
            if finn_code:
                params["location"] = finn_code
            if geocoded:
                if finn_code:
                    # Area code found — use geocoded coords to anchor the CLOSEST sort
                    # (only meaningful when sort=CLOSEST; otherwise ignored by finn.no)
                    if finn_sort == "CLOSEST":
                        coords = geocoded
                else:
                    # No area code — fall back to distance sort from that city's coordinates
                    coords = geocoded
                    if finn_sort != "CLOSEST":
                        params["sort"] = "CLOSEST"

        if coords:
            params["lat"] = round(coords.lat, 6)
            params["lon"] = round(coords.lon, 6)

        try:
            results = search_docs.check_results(self._finn.get_json(SEARCH_API_PATH, params=params))
        except StructuredDataError as e:
            log.warning("torget search: JSON API unavailable (%s); parsing HTML", e)
            return self._search_html(params, page)

        ads = [ad for ad in (_ad_from_doc(d) for d in results["docs"]) if ad is not None]
        return SearchResult(
            ads=ads,
            total=search_docs.match_count(results),
            page=page,
            last_page=search_docs.last_page(results),
        )

    def _search_html(self, params: dict, page: int) -> SearchResult:
        """Fallback: read results from the JSON-LD in the HTML search page."""
        soup = self._finn.get_page(SEARCH_PATH, params=params)

        schema_items = self._finn.extract_schema_items(soup)
        locations = self._finn.extract_card_locations(soup)
        total = self._finn.extract_total(soup)

        ads: list[SearchAd] = []
        for i, entry in enumerate(schema_items):
            product = entry.get("item", {})
            offer = product.get("offers", {})

            url = product.get("url", "")
            ad_id = url.rstrip("/").split("/")[-1] if url else str(i)

            price_str = offer.get("price")
            price = int(float(price_str)) if price_str else None

            condition_uri = product.get("itemCondition")
            condition = CONDITION_MAP.get(condition_uri) if condition_uri else None

            loc = locations[i] if i < len(locations) else None

            ads.append(
                SearchAd(
                    id=ad_id,
                    title=product.get("name", ""),
                    url=url,
                    price=price,
                    currency=offer.get("priceCurrency", "NOK"),
                    location=loc,
                    condition=condition,
                    image_url=product.get("image"),
                )
            )

        return SearchResult(ads=ads, total=total, page=page)


def conditions_at_least(condition: str) -> list[str]:
    """`condition` and every better one, e.g. "good" → ["new", "like-new", "good"]."""
    names = list(CONDITION_FILTER)
    if condition not in CONDITION_FILTER:
        raise ValueError(f"Unknown condition {condition!r}. Valid: {', '.join(names)}")
    return names[: names.index(condition) + 1]


def _filter_value(mapping: dict[str, str], key: str, name: str) -> str:
    try:
        return mapping[key]
    except KeyError:
        raise ValueError(f"Unknown {name} {key!r}. Valid: {', '.join(mapping)}") from None


def _seller(flags: list) -> str | None:
    if "private" in flags:
        return "private"
    if "retailer" in flags:
        return "dealer"
    return None


def _published(doc: dict) -> str | None:
    ts = doc.get("timestamp")
    if not isinstance(ts, int | float):
        return None
    return datetime.fromtimestamp(ts / 1000, tz=UTC).isoformat()


def _ad_from_doc(doc: dict) -> SearchAd | None:
    finnkode = search_docs.ad_id(doc)
    if not finnkode:
        return None
    price = (doc.get("price") or {}).get("amount")
    flags = doc.get("flags") or []
    return SearchAd(
        id=finnkode,
        title=search_docs.text(doc, "heading") or "",
        url=doc.get("canonical_url") or f"https://www.finn.no/recommerce/forsale/item/{finnkode}",
        # Unlike the realestate docs, 0 here is a real price: "Gis bort" (free).
        price=int(price) if price is not None else None,
        currency=(doc.get("price") or {}).get("currency_code") or "NOK",
        location=search_docs.text(doc, "location"),
        image_url=search_docs.image_url(doc),
        trade_type=search_docs.text(doc, "trade_type"),
        seller=_seller(flags),
        published=_published(doc),
        sold="sold" in flags,
    )
