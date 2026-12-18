"""Unit tests for the Torget search client (offline, stubbed HTTP)."""

import json

from bs4 import BeautifulSoup

from finnctl.client import FinnClient, SearchAd, StructuredDataError
from finnctl.marketplaces.torget import SEARCH_API_PATH, SEARCH_PATH, TorgetClient


class _StubFinn:
    """FinnClient stand-in: JSON API answers with `api`, or fails if None."""

    def __init__(self, api=None, html=""):
        self._api = api
        self._soup = BeautifulSoup(html, "html.parser")
        self.calls: list[tuple[str, dict]] = []

    def get_json(self, path, params=None):
        self.calls.append((path, params))
        if self._api is None:
            raise StructuredDataError("stub: no API")
        return self._api

    def get_page(self, path, params=None):
        self.calls.append((path, params))
        return self._soup

    # Location helpers are reused from the real client.
    extract_schema_items = FinnClient.extract_schema_items
    extract_card_locations = FinnClient.extract_card_locations
    extract_total = FinnClient.extract_total


def _api(docs, match_count=2, last=1):
    return {
        "docs": docs,
        "metadata": {"result_size": {"match_count": match_count}, "paging": {"last": last}},
    }


def _doc(ad_id, amount, **kw):
    d = {
        "type": "bap",
        "ad_id": ad_id,
        "heading": f"Ting {ad_id}",
        "location": "Oslo",
        "canonical_url": f"https://www.finn.no/recommerce/forsale/item/{ad_id}",
        "image": {"url": f"https://images.finncdn.no/dynamic/default/item/{ad_id}/z"},
        "price": {"amount": amount, "currency_code": "NOK"},
        "trade_type": "Til salgs",
    }
    d.update(kw)
    return d


def test_search_uses_json_api_and_maps_docs():
    stub = _StubFinn(api=_api([_doc(1, 250), _doc(2, 0, trade_type="Gis bort")], match_count=40, last=2))
    result = TorgetClient(stub).search("stol", sort="price-asc", price_max=500)
    path, params = stub.calls[0]
    assert path == SEARCH_API_PATH
    # default trade_type "offered": for sale or given away, not "Ønskes kjøpt"
    assert params == {"q": "stol", "sort": "PRICE_ASC", "price_to": 500, "trade_type": ["1", "2"]}
    assert (result.total, result.last_page) == (40, 2)
    assert result.ads[0] == SearchAd(
        id="1",
        title="Ting 1",
        url="https://www.finn.no/recommerce/forsale/item/1",
        price=250,
        location="Oslo",
        image_url="https://images.finncdn.no/dynamic/default/item/1/z",
        trade_type="Til salgs",
    )
    assert result.ads[1].price == 0          # "Gis bort" stays 0 (free), not None
    assert result.ads[1].trade_type == "Gis bort"


def test_search_falls_back_to_json_ld_page():
    ld = {
        "@type": "CollectionPage",
        "description": "7 annonser",
        "mainEntity": {"itemListElement": [{"item": {
            "name": "Gammel stol",
            "url": "https://www.finn.no/recommerce/forsale/item/77",
            "offers": {"price": "100", "priceCurrency": "NOK"},
        }}]},
    }
    html = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    stub = _StubFinn(api=None, html=html)
    result = TorgetClient(stub).search("stol")
    assert [c[0] for c in stub.calls] == [SEARCH_API_PATH, SEARCH_PATH]
    assert result.total == 7
    assert [(a.id, a.price) for a in result.ads] == [("77", 100)]


def test_search_filters_map_to_finn_values():
    stub = _StubFinn(api=_api([]))
    TorgetClient(stub).search("x", condition_only=["good", "like-new"], seller="private", trade_type="wanted")
    params = stub.calls[0][1]
    assert params["condition"] == ["3", "2"]
    assert params["dealer_segment"] == "1"
    assert params["trade_type"] == ["3"]


def test_condition_means_this_or_better():
    stub = _StubFinn(api=_api([]))
    client = TorgetClient(stub)
    client.search("x", condition="good")
    client.search("x", condition="new")
    client.search("x", condition="needs-repair")
    assert [c[1]["condition"] for c in stub.calls] == [["1", "2", "3"], ["1"], ["1", "2", "3", "4", "5"]]


def test_trade_type_default_leaves_out_wanted_ads():
    stub = _StubFinn(api=_api([]))
    client = TorgetClient(stub)
    client.search("x")
    client.search("x", trade_type="sale")
    client.search("x", trade_type="all")
    assert stub.calls[0][1]["trade_type"] == ["1", "2"]
    assert stub.calls[1][1]["trade_type"] == ["1"]
    assert "trade_type" not in stub.calls[2][1]


def test_search_rejects_unknown_filter_values():
    import pytest
    stub = _StubFinn(api=_api([]))
    with pytest.raises(ValueError, match="condition"):
        TorgetClient(stub).search("x", condition="mint")
    with pytest.raises(ValueError, match="condition"):
        TorgetClient(stub).search("x", condition_only=["mint"])
    with pytest.raises(ValueError, match="not both"):
        TorgetClient(stub).search("x", condition="good", condition_only=["used"])
    with pytest.raises(ValueError, match="use condition_only for a list"):
        TorgetClient(stub).search("x", condition=["good"])
    with pytest.raises(ValueError, match="seller"):
        TorgetClient(stub).search("x", seller="shop")
    with pytest.raises(ValueError, match="trade_type"):
        TorgetClient(stub).search("x", trade_type="swap")
    assert stub.calls == []


def test_doc_seller_published_and_sold():
    docs = [
        _doc(1, 100, flags=["private", "sold"], timestamp=1797619039000),
        _doc(2, 200, flags=["retailer"]),
        _doc(3, 300),
    ]
    ads = TorgetClient(_StubFinn(api=_api(docs))).search("x").ads
    assert (ads[0].seller, ads[0].sold) == ("private", True)
    assert ads[0].published.startswith("2026-12-")
    assert ads[0].published.endswith("+00:00")
    assert (ads[1].seller, ads[1].sold, ads[1].published) == ("dealer", False, None)
    assert ads[2].seller is None
