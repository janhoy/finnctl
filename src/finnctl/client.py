"""Generic finn.no HTTP client — handles all low-level HTTP traffic."""

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import turbo_stream

log = logging.getLogger("finnctl")

BASE_URL = "https://www.finn.no"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "nb-NO,nb;q=0.9,no;q=0.8",
}

# Known finn.no location codes for Norwegian counties (gammel fylkesstruktur).
# These are area-filter codes, not coordinates.
LOCATION_CODES: dict[str, str] = {
    # Counties (fylker)
    "østfold": "0.20002",
    "akershus": "0.20003",
    "buskerud": "0.20007",
    "vestfold": "0.20008",
    "telemark": "0.20009",
    "rogaland": "0.20012",
    "møre og romsdal": "0.20015",
    "trøndelag": "0.20016",
    "nordland": "0.20018",
    "troms": "0.20019",
    "finnmark": "0.20020",
    "oslo": "0.20061",
    # Common aliases
    "stavanger": "0.20012",   # Rogaland
    "trondheim": "0.20016",   # Trøndelag
    "tromsø": "0.20019",      # Troms
    "bodø": "0.20018",        # Nordland
}


class StructuredDataError(RuntimeError):
    """
    A structured (JSON / route-data) endpoint did not give the expected data.

    finn.no's JSON sources are internal and undocumented. Callers that have an
    HTML fallback catch this and fall back to parsing the page.
    """


@dataclass
class Coordinates:
    lat: float
    lon: float
    city: str | None = None


@dataclass
class SearchAd:
    id: str
    title: str
    url: str
    price: int | None = None
    currency: str = "NOK"
    location: str | None = None
    condition: str | None = None     # only from the HTML fallback; the JSON API has none
    image_url: str | None = None
    trade_type: str | None = None    # "Til salgs", "Gis bort", "Ønskes kjøpt" (wanted!), …
    seller: str | None = None        # "private" or "dealer" (JSON API only)
    published: str | None = None     # ISO 8601, UTC (JSON API only)
    sold: bool = False               # sold ads stay in the results for a while

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SearchResult:
    ads: list[SearchAd] = field(default_factory=list)
    total: int = 0
    page: int = 1
    last_page: int | None = None   # known when results came from structured data

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "page": self.page,
            "last_page": self.last_page,
            "ads": [a.to_dict() for a in self.ads],
        }


class FinnClient:
    """
    Generic client for finn.no. Fetches pages and parses common structures.
    Specific marketplaces subclass or compose this to add their own logic.
    """

    def __init__(self, timeout: float = 15.0) -> None:
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers=HEADERS,
            follow_redirects=True,
            timeout=timeout,
        )

    def fetch(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        follow_redirects: bool = True,
    ) -> httpx.Response:
        """Raw GET. Does not raise on HTTP error status; callers decide."""
        return self._http.get(path, params=params, follow_redirects=follow_redirects)

    def get_page(self, path: str, params: dict[str, Any] | None = None) -> BeautifulSoup:
        response = self._http.get(path, params=params)
        response.raise_for_status()
        return BeautifulSoup(response.text, "html.parser")

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON endpoint. Raises StructuredDataError unless it returns JSON."""
        response = self._http.get(path, params=params)
        ctype = response.headers.get("content-type", "")
        if response.status_code != 200 or "json" not in ctype:
            raise StructuredDataError(
                f"{path}: expected JSON, got HTTP {response.status_code} ({ctype or 'no content-type'})"
            )
        try:
            return response.json()
        except ValueError as e:
            raise StructuredDataError(f"{path}: invalid JSON: {e}") from e

    def get_route_data(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """
        Fetch a React Router page's loader data via its ``<path>.data`` twin.

        Returns ``{route_id: loader_data}``, e.g.
        ``{"routes/realestate/item/homes-ad": {"adId": …, "objectData": …}, …}``.
        Raises StructuredDataError if the endpoint is missing or undecodable.
        """
        data_path = path + ".data"
        response = self._http.get(data_path, params=params)
        ctype = response.headers.get("content-type", "")
        if response.status_code != 200 or "x-script" not in ctype:
            raise StructuredDataError(
                f"{data_path}: expected route data, got HTTP {response.status_code} "
                f"({ctype or 'no content-type'})"
            )
        try:
            decoded = turbo_stream.decode(response.text)
        except turbo_stream.TurboStreamError as e:
            raise StructuredDataError(f"{data_path}: {e}") from e
        if not isinstance(decoded, dict):
            raise StructuredDataError(f"{data_path}: unexpected payload shape")
        return {
            route: entry.get("data")
            for route, entry in decoded.items()
            if isinstance(entry, dict) and "data" in entry
        }

    def extract_schema_items(self, soup: BeautifulSoup) -> list[dict]:
        """Extract itemListElement entries from schema.org CollectionPage JSON-LD."""
        for tag in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(tag.string)
                if data.get("@type") == "CollectionPage":
                    entity = data.get("mainEntity", {})
                    return entity.get("itemListElement", [])
            except (json.JSONDecodeError, AttributeError):
                continue
        return []

    def extract_total(self, soup: BeautifulSoup) -> int:
        """Try to extract total result count from schema.org description."""
        for tag in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(tag.string)
                if data.get("@type") == "CollectionPage":
                    desc = data.get("description", "")
                    m = re.search(r"(\d+)\s+annonse", desc)
                    if m:
                        return int(m.group(1))
            except (json.JSONDecodeError, AttributeError):
                continue
        return 0

    def extract_card_locations(self, soup: BeautifulSoup) -> list[str | None]:
        """
        Extract location strings from ad cards in the same order as the page.
        Location is in <span class="whitespace-nowrap truncate mr-8">.
        """
        locations: list[str | None] = []
        for card in soup.find_all("article", class_=re.compile(r"sf-search-ad")):
            span = card.find("span", class_=lambda c: c and "truncate" in c and "mr-8" in c)
            location = span.get_text(strip=True) if span else None
            locations.append(location or None)
        return locations

    def resolve_location(self, name: str) -> tuple[str | None, Coordinates | None]:
        """
        Resolve a location name to a finn.no location code and/or coordinates.

        Returns (finn_code, coordinates) where either may be None.
        - finn_code is used for area filtering (location=0.XXXXX)
        - coordinates are used for distance sorting (sort=CLOSEST&lat=X&lon=Y)
          and as fallback when no finn_code is known
        """
        key = name.strip().lower()
        finn_code = LOCATION_CODES.get(key)
        coords = self._geocode(name)
        return finn_code, coords

    def _geocode(self, place: str) -> Coordinates | None:
        """Geocode a place name using Nominatim (OpenStreetMap)."""
        try:
            resp = httpx.get(
                "https://nominatim.openstreetmap.org/search",
                params={"city": place, "country": "Norway", "format": "json", "limit": 1},
                headers={"User-Agent": "finnctl/0.1 (github.com/user/finn-tools)"},
                timeout=8.0,
            )
            data = resp.json()
            if data:
                return Coordinates(
                    lat=float(data[0]["lat"]),
                    lon=float(data[0]["lon"]),
                    city=data[0].get("display_name", "").split(",")[0].strip(),
                )
        except Exception:
            pass
        return None

    def get_ip_location(self) -> Coordinates | None:
        """Get approximate location of the current machine via IP geolocation."""
        try:
            resp = httpx.get(
                "https://ipapi.co/json/",
                headers={"User-Agent": "finnctl/0.1"},
                timeout=6.0,
            )
            data = resp.json()
            if data.get("latitude") and data.get("longitude"):
                return Coordinates(
                    lat=float(data["latitude"]),
                    lon=float(data["longitude"]),
                    city=data.get("city"),
                )
        except Exception:
            pass
        return None

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
