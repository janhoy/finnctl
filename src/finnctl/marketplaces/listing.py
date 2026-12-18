"""
Full details of any public finn.no ad, by finnkode.

Sources, in order of preference:

1. ``https://www.finn.no/<finnkode>`` answers with a redirect to the ad's page in
   its own vertical, which tells us where to look without downloading anything.
2. Realestate ads (homes for sale, lettings, …): the page's React Router route
   data at ``ad.html.data?finnkode=…`` holds finn.no's own ad model
   (``objectData.ad``, schema ``realestate-home`` / ``realestate-letting``).
3. Torget ads: the item page embeds the ad model (``itemData``, schema
   ``recommerce-sell``) as JSON in ``window.__staticRouterHydrationData``.
4. Anything else, or if the structured data is missing: schema.org JSON-LD and
   OpenGraph tags from the HTML page (title, description, price, image).

``Listing.source`` says which path produced the result.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..client import BASE_URL, FinnClient, StructuredDataError

log = logging.getLogger("finnctl")


@dataclass
class Listing:
    """A single ad with everything finn.no shows on its page."""

    id: str
    url: str
    marketplace: str                 # torget | realestate | lettings | mobility | …
    title: str
    price: int | None = None         # asking price; monthly rent for lettings
    price_label: str | None = None   # what `price` means, e.g. "Prisantydning", "Månedsleie"
    currency: str = "NOK"
    description: str | None = None   # plain text
    address: str | None = None
    area_name: str | None = None     # neighbourhood / postal place
    latitude: float | None = None
    longitude: float | None = None
    key_info: dict[str, Any] = field(default_factory=dict)  # stable snake_case keys
    facilities: list[str] = field(default_factory=list)
    sections: dict[str, str] = field(default_factory=dict)  # extra text chapters by heading
    viewings: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    status: str | None = None        # e.g. "Solgt", "Utleid" once disposed
    updated: str | None = None       # ISO-8601
    source: str = "structured"       # "structured" or "html"

    def to_dict(self) -> dict:
        return asdict(self)


class ListingNotFoundError(LookupError):
    """No ad exists with that finnkode (or it has been removed)."""


def get_listing(finn: FinnClient, finnkode: str | int) -> Listing:
    """
    Fetch the full details of a public ad.

    Raises:
        ValueError: finnkode is not numeric.
        ListingNotFoundError: finn.no has no such ad.
        httpx.HTTPError: on network or unexpected HTTP failures.
    """
    code = str(finnkode).strip()
    if not code.isdigit():
        raise ValueError(f"finnkode must be numeric, got {finnkode!r}")

    page_url = _resolve_ad_url(finn, code)
    path = urlparse(page_url).path
    marketplace = _marketplace_from_path(path)

    if path.startswith("/realestate/"):
        try:
            route_data = finn.get_route_data(path, params={"finnkode": code})
            return _from_realestate_model(code, page_url, marketplace, route_data)
        except StructuredDataError as e:
            log.warning("listing %s: realestate route data unavailable (%s); parsing HTML", code, e)

    response = finn.fetch(page_url)
    if response.status_code == 404:
        raise ListingNotFoundError(f"No finn.no ad with finnkode {code}")
    response.raise_for_status()
    html = response.text

    if path.startswith("/recommerce/"):
        try:
            return _from_recommerce_model(code, page_url, marketplace, html)
        except StructuredDataError as e:
            log.warning("listing %s: torget hydration data unavailable (%s); parsing HTML", code, e)

    return _from_html(code, page_url, marketplace, html)


# ── locating the ad ───────────────────────────────────────────────────────────

def _resolve_ad_url(finn: FinnClient, code: str) -> str:
    """Follow finn.no's /<finnkode> short link one hop to the vertical's ad page."""
    response = finn.fetch(f"/{code}", follow_redirects=False)
    if response.status_code == 404:
        raise ListingNotFoundError(f"No finn.no ad with finnkode {code}")
    location = response.headers.get("location")
    if response.is_redirect and location:
        url = urljoin(BASE_URL + "/", location)
        if urlparse(url).netloc != urlparse(BASE_URL).netloc:
            raise ListingNotFoundError(f"finnkode {code} redirects away from finn.no ({url})")
        if urlparse(url).path.startswith("/auth/"):
            raise ListingNotFoundError(f"finnkode {code} is not a public ad")
        return url
    response.raise_for_status()
    return f"{BASE_URL}/{code}"


def _marketplace_from_path(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "unknown"
    if parts[0] == "recommerce":
        return "torget"
    if parts[0] == "realestate" and len(parts) > 1:
        sub = parts[1]
        return {"homes": "realestate", "lettings": "lettings"}.get(sub, f"realestate-{sub}")
    return parts[0]


# ── realestate (route data) ───────────────────────────────────────────────────

def _from_realestate_model(
    code: str, url: str, marketplace: str, route_data: dict[str, Any]
) -> Listing:
    model = _find_object_data(route_data)
    ad = model.get("ad") or {}
    meta = model.get("meta") or {}
    if not isinstance(ad, dict) or not ad.get("title"):
        raise StructuredDataError("objectData.ad has no title")

    price_info = ad.get("price") or {}
    size = ad.get("size") or {}
    location = ad.get("location") or {}
    position = location.get("position") or {}

    is_letting = "monthly" in price_info or marketplace == "lettings"
    if is_letting:
        price, label = _int(price_info.get("monthly")), "Månedsleie"
    else:
        price, label = _int(price_info.get("suggestion")), "Prisantydning"
    if price is None:
        label = None   # e.g. development projects: prices live on the unit ads

    phases = ad.get("phases") if isinstance(ad.get("phases"), dict) else {}
    timespan = ad.get("timespan") or {}
    key_info = _compact({
        "property_type": _strip(ad.get("propertyType")),
        "ownership": _strip(ad.get("ownershipType")),
        "bedrooms": _int(ad.get("bedrooms")),
        "rooms": _int(ad.get("rooms")),
        "floor": _int(ad.get("floor")),
        "construction_year": _int(ad.get("constructionYear")),
        "primary_area_m2": _int(size.get("primary")),
        "usable_area_m2": _int(size.get("usable")),
        "internal_usable_area_m2": _int(size.get("usableAreaI")),
        "external_usable_area_m2": _int(size.get("usableAreaE")),
        "open_area_m2": _int(size.get("openArea")),
        "plot_area_m2": _int((ad.get("plot") or {}).get("area")),
        "plot_owned": (ad.get("plot") or {}).get("owned"),
        "energy_label": (ad.get("energyLabel") or {}).get("class"),
        "total_price": _int(price_info.get("total")),
        "shared_cost_monthly": _int((ad.get("sharedCost") or {}).get("amount")),
        "collective_debt": _int(price_info.get("collectiveDebt")),
        "tax_value": _int(price_info.get("taxValue")),
        "sales_costs": _int(price_info.get("salesCostSum")),
        "deposit": _int(price_info.get("deposit")),
        "rent_includes": _strip(price_info.get("includes")),
        "rental_period_from": timespan.get("from"),
        "rental_period_to": timespan.get("to"),
        "furnishing": _strip(ad.get("furnishing")),
        "animals_allowed": ad.get("animalsAllowed"),
        "housing_cooperative": (ad.get("housingCooperative") or {}).get("name"),
        # Development projects ("realestate-project")
        "project_name": _strip(ad.get("projectName")),
        "project_phase": phases.get("current"),
        "project_development_start": phases.get("development_start"),
        "project_sale_start": phases.get("sale_start"),
        "project_completion": phases.get("acquisition"),
    })

    description = "\n\n".join(
        _html_to_text(p.get("content") or "")
        for p in ad.get("propertyInfo") or []
        if p.get("content")
    ) or _html_to_text(ad.get("summaryUnsafe") or "") or None

    sections = {
        s["heading"]: _html_to_text(s.get("textUnsafe") or "")
        for s in ad.get("generalText") or []
        if s.get("heading") and s.get("textUnsafe")
    }
    # The first chapter often repeats the description verbatim.
    sections = {h: t for h, t in sections.items() if t and t != description}

    disposed = meta.get("disposed") or {}
    return Listing(
        id=code,
        url=url,
        marketplace=marketplace,
        title=ad["title"],
        price=price,
        price_label=label,
        currency=price_info.get("currency") or "NOK",
        description=description,
        address=_address(location),
        area_name=_strip(ad.get("localAreaName")) or location.get("postalName"),
        latitude=position.get("lat"),
        longitude=position.get("lng"),
        key_info=key_info,
        facilities=[f for f in ad.get("facilities") or [] if isinstance(f, str)],
        sections=sections,
        viewings=[_viewing(v) for v in ad.get("viewings") or [] if _viewing(v)],
        images=[i["uri"] for i in ad.get("images") or [] if isinstance(i, dict) and i.get("uri")],
        status=disposed.get("label") if disposed.get("value") else None,
        updated=meta.get("edited"),
    )


def _find_object_data(route_data: dict[str, Any]) -> dict:
    for data in route_data.values():
        if isinstance(data, dict) and isinstance(data.get("objectData"), dict):
            return data["objectData"]
    raise StructuredDataError("route data contains no objectData")


def _viewing(v: dict) -> str | None:
    if not isinstance(v, dict):
        return None
    if v.get("dateIso") or v.get("date"):
        when = v.get("dateIso") or v.get("date")
        times = "–".join(t for t in (v.get("from"), v.get("to")) if t)
        text = f"{when} {times}".strip()
        return f"{text} ({v['note']})" if v.get("note") else text
    return _strip(v.get("note"))


# ── torget (hydration JSON) ───────────────────────────────────────────────────

_HYDRATION_RE = re.compile(
    r"window\.__staticRouterHydrationData\s*=\s*JSON\.parse\((\"(?:[^\"\\]|\\.)*\")\)"
)


def _from_recommerce_model(code: str, url: str, marketplace: str, html: str) -> Listing:
    item = _find_item_data(html)
    if not item.get("title"):
        raise StructuredDataError("itemData has no title")

    location = item.get("location") or {}
    position = location.get("position") or {}
    meta = item.get("meta") or {}

    key_info: dict[str, Any] = {}
    category = _category_path(item.get("category"))
    if category:
        key_info["category"] = category
    for extra in item.get("extras") or []:
        if isinstance(extra, dict) and extra.get("id") and extra.get("value") not in (None, ""):
            key_info[extra["id"]] = extra["value"]
    if item.get("adViewTypeLabel"):
        key_info["ad_type"] = item["adViewTypeLabel"]

    return Listing(
        id=code,
        url=url,
        marketplace=marketplace,
        title=item["title"],
        price=_int(item.get("price")),
        price_label="Pris",
        description=item.get("description") or None,
        address=_address(location),
        area_name=location.get("postalName"),
        latitude=position.get("lat"),
        longitude=position.get("lng"),
        key_info=key_info,
        images=[i["uri"] for i in item.get("images") or [] if isinstance(i, dict) and i.get("uri")],
        status="Solgt" if item.get("disposed") else None,
        updated=meta.get("edited"),
    )


def _find_item_data(html: str) -> dict:
    m = _HYDRATION_RE.search(html)
    if not m:
        raise StructuredDataError("no __staticRouterHydrationData in page")
    try:
        data = json.loads(json.loads(m.group(1)))  # JS string literal -> JSON text -> object
    except (json.JSONDecodeError, TypeError) as e:
        raise StructuredDataError(f"hydration data is not JSON: {e}") from e
    for route in (data.get("loaderData") or {}).values():
        if isinstance(route, dict) and isinstance(route.get("itemData"), dict):
            return route["itemData"]
    raise StructuredDataError("hydration data contains no itemData")


def _category_path(cat: Any) -> str | None:
    names: list[str] = []
    while isinstance(cat, dict) and cat.get("value"):
        names.append(cat["value"])
        cat = cat.get("parent")
    return " > ".join(reversed(names)) or None


# ── generic HTML fallback ─────────────────────────────────────────────────────

def _from_html(code: str, url: str, marketplace: str, html: str) -> Listing:
    """Best-effort details from JSON-LD and OpenGraph tags (any vertical)."""
    soup = BeautifulSoup(html, "html.parser")
    ld = _json_ld(soup)
    offers = ld.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}

    def og(prop: str) -> str | None:
        tag = soup.find("meta", property=f"og:{prop}")
        return (tag.get("content") or "").strip() or None if tag else None

    title = ld.get("name") or og("title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    title = re.sub(r"\s*\|\s*FINN[^|]*$", "", title or "")

    images = ld.get("image") or og("image") or []
    if not isinstance(images, list):
        images = [images]
    # JSON-LD images may be plain URLs or ImageObject dicts.
    images = [i.get("contentUrl") or i.get("url") if isinstance(i, dict) else i for i in images]

    key_info = {}
    for prop in ld.get("additionalProperty") or []:
        if isinstance(prop, dict) and prop.get("name") and prop.get("value") not in (None, ""):
            key_info[str(prop["name"])] = prop["value"]
    for k in ("brand", "model", "vehicleModelDate", "mileageFromOdometer", "fuelType", "color"):
        v = ld.get(k)
        if isinstance(v, dict):
            v = v.get("name") or v.get("value")
        if v not in (None, ""):
            key_info[k] = v

    return Listing(
        id=code,
        url=url,
        marketplace=marketplace,
        title=title,
        price=_int(offers.get("price")),
        price_label="Pris" if offers.get("price") is not None else None,
        currency=offers.get("priceCurrency") or "NOK",
        description=ld.get("description") or og("description"),
        key_info=key_info,
        images=[i for i in images if isinstance(i, str)],
        source="html",
    )


def _json_ld(soup: BeautifulSoup) -> dict:
    """The first JSON-LD object describing the ad itself (not a breadcrumb list)."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except json.JSONDecodeError:
            continue
        for obj in data if isinstance(data, list) else [data]:
            if isinstance(obj, dict) and obj.get("@type") not in (None, "BreadcrumbList", "Organization", "WebSite"):
                return obj
    return {}


# ── small helpers ─────────────────────────────────────────────────────────────

def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(str(value).replace(" ", "").replace(" ", "")))
    except ValueError:
        return None


def _strip(value: Any) -> Any:
    return value.strip() or None if isinstance(value, str) else value


def _compact(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None and v != ""}


def _address(location: dict) -> str | None:
    street = _strip(location.get("streetAddress"))
    place = " ".join(p for p in (location.get("postalCode"), location.get("postalName")) if p)
    return ", ".join(p for p in (street, place) if p) or None


def _html_to_text(html: str) -> str:
    """finn.no's '…Unsafe' rich-text fields -> readable plain text."""
    if not html:
        return ""
    html = re.sub(r"(?i)<br\s*/?>", "\n", html)
    html = re.sub(r"(?i)</li>", "\n", html)
    html = re.sub(r"(?i)</(p|div|h[1-6]|ul|ol)>", "\n\n", html)
    html = re.sub(r"(?i)<li[^>]*>", "- ", html)
    text = BeautifulSoup(html, "html.parser").get_text()
    text = re.sub(r"[ \t ]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
