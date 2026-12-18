"""
Helpers for finn.no's search-backend result documents.

Every finn.no search page is backed by the same search service. Its response is
``{"docs": [...], "filters": [...], "metadata": {...}}``, where each doc is one
result with typed fields (``ad_id``, ``heading``, ``canonical_url``,
``price_suggestion.amount``, …). Torget serves it as plain JSON. The realestate
verticals embed it in their React Router route data (see FinnClient.get_route_data).

Project listings (new developments) use range fields such as
``price_range_suggestion.amount_from``. The helpers return the lower ("from")
value, which matches what the result cards show first.
"""

from __future__ import annotations

from typing import Any

from ..client import StructuredDataError


def amount(doc: dict, key: str) -> int | None:
    """``doc[key].amount`` as an int, or None if missing or zero (zero means "not set")."""
    val = (doc.get(key) or {}).get("amount")
    return int(val) if val else None


def range_from(doc: dict, key: str, field: str = "amount_from") -> int | None:
    val = (doc.get(key) or {}).get(field)
    return int(val) if val else None


def price(doc: dict) -> int | None:
    return amount(doc, "price_suggestion") or range_from(doc, "price_range_suggestion")


def total_price(doc: dict) -> int | None:
    return amount(doc, "price_total") or range_from(doc, "price_range_total")


def area_m2(doc: dict) -> int | None:
    rng = (doc.get("area_range") or {}).get("size_from")
    if rng:
        return int(rng)
    size = (doc.get("area") or {}).get("size")
    return int(size) if size else None


def bedrooms(doc: dict) -> int | None:
    n = doc.get("number_of_bedrooms")
    if n is not None:
        return int(n)
    start = (doc.get("bedrooms_range") or {}).get("start")
    return int(start) if start is not None else None


def text(doc: dict, key: str) -> str | None:
    """A trimmed string field, or None if empty (finn pads some values, e.g. 'Andel ')."""
    val = doc.get(key)
    if isinstance(val, str):
        val = val.strip()
    return val or None


def image_url(doc: dict) -> str | None:
    return (doc.get("image") or {}).get("url")


def ad_id(doc: dict) -> str | None:
    val = doc.get("ad_id") or doc.get("id")
    return str(val) if val else None


def match_count(results: dict) -> int:
    size = (results.get("metadata") or {}).get("result_size") or {}
    return int(size.get("match_count") or 0)


def last_page(results: dict) -> int | None:
    paging = (results.get("metadata") or {}).get("paging") or {}
    last = paging.get("last")
    return int(last) if last else None


def results_from_route_data(route_data: dict[str, Any]) -> dict:
    """Find the search-service response inside a search page's route data."""
    for data in route_data.values():
        if isinstance(data, dict):
            results = data.get("results")
            if isinstance(results, dict) and isinstance(results.get("docs"), list):
                return results
    raise StructuredDataError("route data contains no search results")


def check_results(results: Any) -> dict:
    """Validate a plain-JSON search-service response."""
    if not isinstance(results, dict) or not isinstance(results.get("docs"), list):
        raise StructuredDataError("search response has no 'docs' list")
    return results
