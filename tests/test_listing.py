"""Tests for get_listing (offline; finn.no is replaced by an in-memory transport)."""

import json

import httpx
import pytest
from conftest import route_data_response

from finnctl.marketplaces.listing import (
    ListingNotFoundError,
    _html_to_text,
    _marketplace_from_path,
    get_listing,
)

HOMES_URL = "https://www.finn.no/realestate/homes/ad.html?finnkode=100"
LETTINGS_URL = "https://www.finn.no/realestate/lettings/ad.html?finnkode=200"
TORGET_URL = "https://www.finn.no/recommerce/forsale/item/300"
CAR_URL = "https://www.finn.no/mobility/item/400"

# Synthetic ad models with the same shape as finn.no's objectData.ad.
HOMES_MODEL = {
    "ad": {
        "title": "Lys 3-roms med balkong",
        "price": {"suggestion": 4_000_000, "total": 4_100_000, "collectiveDebt": 50_000,
                  "salesCostSum": 7_000, "currency": "NOK"},
        "sharedCost": {"amount": 4_500},
        "size": {"usable": 72, "usableAreaI": 70, "primary": 68},
        "plot": {"area": 1_000, "owned": True},
        "bedrooms": 2, "rooms": 3, "floor": 4, "constructionYear": 1999,
        "propertyType": "Leilighet", "ownershipType": "Selveier ",
        "energyLabel": {"class": "C"},
        "localAreaName": "Grünerløkka",
        "location": {"streetAddress": "Eksempelgata 1", "postalCode": "0550", "postalName": "Oslo",
                     "position": {"lat": 59.9, "lng": 10.7}},
        "facilities": ["Balkong/Terrasse", "Heis"],
        "propertyInfo": [{"title": "Om boligen", "isHtml": True,
                          "content": "Velkommen!<br /><br /><ul><li>Balkong</li><li>Heis</li></ul>"}],
        "generalText": [
            {"heading": "Kort om eiendommen", "textUnsafe": "Velkommen!<br /><br /><ul><li>Balkong</li><li>Heis</li></ul>"},
            {"heading": "Beliggenhet", "textUnsafe": "<p>Sentralt.</p>"},
        ],
        "viewings": [{"dateIso": "2026-12-20", "from": "12:00", "to": "13:00"}],
        "images": [{"uri": "https://images.finncdn.no/dynamic/default/a.jpg"}, {"uri": "https://images.finncdn.no/dynamic/default/b.jpg"}],
    },
    "meta": {"adId": 100, "edited": "2026-12-12T17:51+01:00",
             "disposed": {"label": "Solgt", "value": False}},
}

LETTINGS_MODEL = {
    "ad": {
        "title": "Hybel på Blindern",
        "price": {"monthly": 7_000, "deposit": "21000", "includes": "strøm"},
        "size": {"primary": 18},
        "bedrooms": 1,
        "propertyType": "Hybel",
        "furnishing": "Møblert",
        "animalsAllowed": False,
        "timespan": {"from": "2027-01-01", "to": "2027-06-30"},
        "location": {"streetAddress": "Studentveien 2", "postalCode": "0371", "postalName": "Oslo"},
        "propertyInfo": [{"title": "Beskrivelse", "content": "<p>Fin hybel.</p>"}],
        "viewings": [{"note": "etter avtale"}],
        "images": [],
    },
    "meta": {"edited": "2026-12-17T16:34:39+01:00", "disposed": {"label": "Utleid", "value": True}},
}

TORGET_ITEM = {
    "title": "Lite brukt sykkel",
    "description": "Selges billig.\nHenting på Majorstuen.",
    "price": 1500,
    "disposed": False,
    "adViewTypeLabel": "Til salgs",
    "category": {"value": "Sykler", "parent": {"value": "Sykkelsport", "parent": {"value": "Sport og friluftsliv"}}},
    "extras": [{"id": "condition", "label": "Tilstand", "value": "Pent brukt"}, {"id": "empty", "value": ""}],
    "images": [{"uri": "https://images.finncdn.no/dynamic/default/s.jpg"}],
    "location": {"streetAddress": None, "postalCode": "0367", "postalName": "Oslo",
                 "position": {"lat": 59.93, "lng": 10.71}},
    "meta": {"edited": "2026-10-02T13:15:36+02:00"},
}


def _torget_html(item) -> str:
    hydration = {"loaderData": {"root": {}, "item-recommerce": {"itemData": item}}}
    literal = json.dumps(json.dumps(hydration))   # a JS string literal, as on the real page
    return f"<html><script>window.__staticRouterHydrationData = JSON.parse({literal});</script></html>"


CAR_HTML = """<html><head>
<meta property="og:title" content="Elbil | FINN motor"/>
<script type="application/ld+json">{"@type":"BreadcrumbList","itemListElement":[]}</script>
<script type="application/ld+json">{"@type":"Product","name":"Elbil 2020","description":"Pen bil.",
 "brand":{"@type":"Brand","name":"Merke"},
 "image":[{"@type":"ImageObject","contentUrl":"https://images.finncdn.no/c1"},{"@type":"ImageObject","contentUrl":"https://images.finncdn.no/c2"}],
 "offers":{"@type":"Offer","price":"250000","priceCurrency":"NOK"}}</script>
</head></html>"""


def _handler(*, homes_data=True, torget_hydration=True):
    redirects = {"/100": HOMES_URL, "/200": LETTINGS_URL, "/300": TORGET_URL, "/400": CAR_URL}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in redirects:
            return httpx.Response(301, headers={"location": redirects[path]})
        if path == "/realestate/homes/ad.html.data" and homes_data:
            return route_data_response({"root": {}, "routes/realestate/item/homes-ad": {"objectData": HOMES_MODEL}})
        if path == "/realestate/lettings/ad.html.data":
            return route_data_response({"routes/realestate/item/lettings-ad": {"objectData": LETTINGS_MODEL}})
        if path == "/realestate/homes/ad.html":
            return httpx.Response(200, html='<meta property="og:title" content="Lys 3-roms | FINN eiendom"/>')
        if path == "/recommerce/forsale/item/300":
            return httpx.Response(200, html=_torget_html(TORGET_ITEM) if torget_hydration else "<html></html>")
        if path == "/mobility/item/400":
            return httpx.Response(200, html=CAR_HTML)
        return httpx.Response(404, html="<html>Usjda</html>")

    return handler


def test_homes_listing_from_route_data(mock_finn):
    listing = get_listing(mock_finn(_handler()), "100")
    assert listing.source == "structured"
    assert listing.marketplace == "realestate"
    assert listing.url == HOMES_URL
    assert (listing.price, listing.price_label) == (4_000_000, "Prisantydning")
    assert listing.address == "Eksempelgata 1, 0550 Oslo"
    assert listing.area_name == "Grünerløkka"
    assert (listing.latitude, listing.longitude) == (59.9, 10.7)
    assert listing.key_info["ownership"] == "Selveier"          # trimmed
    assert listing.key_info["total_price"] == 4_100_000
    assert listing.key_info["shared_cost_monthly"] == 4_500
    assert listing.key_info["internal_usable_area_m2"] == 70
    assert listing.key_info["plot_owned"] is True
    assert "deposit" not in listing.key_info                    # None values are dropped
    assert listing.description == "Velkommen!\n\n- Balkong\n- Heis"
    # The chapter repeating the description is dropped; others are kept.
    assert listing.sections == {"Beliggenhet": "Sentralt."}
    assert listing.viewings == ["2026-12-20 12:00–13:00"]
    assert len(listing.images) == 2
    assert listing.status is None                               # disposed.value is False


def test_lettings_listing(mock_finn):
    listing = get_listing(mock_finn(_handler()), 200)
    assert listing.marketplace == "lettings"
    assert (listing.price, listing.price_label) == (7_000, "Månedsleie")
    assert listing.key_info["deposit"] == 21_000                # numeric string -> int
    assert listing.key_info["rental_period_to"] == "2027-06-30"
    assert listing.key_info["animals_allowed"] is False
    assert listing.viewings == ["etter avtale"]
    assert listing.status == "Utleid"


def test_torget_listing_from_hydration_json(mock_finn):
    listing = get_listing(mock_finn(_handler()), "300")
    assert listing.source == "structured"
    assert listing.marketplace == "torget"
    assert listing.price == 1500
    assert listing.description.startswith("Selges billig.")
    assert listing.key_info == {
        "category": "Sport og friluftsliv > Sykkelsport > Sykler",
        "condition": "Pent brukt",
        "ad_type": "Til salgs",
    }
    assert listing.address == "0367 Oslo"
    assert listing.images == ["https://images.finncdn.no/dynamic/default/s.jpg"]


def test_other_vertical_uses_json_ld(mock_finn):
    listing = get_listing(mock_finn(_handler()), "400")
    assert listing.source == "html"
    assert listing.marketplace == "mobility"
    assert listing.title == "Elbil 2020"
    assert listing.price == 250_000
    assert listing.key_info == {"brand": "Merke"}
    assert listing.images == ["https://images.finncdn.no/c1", "https://images.finncdn.no/c2"]


def test_falls_back_to_html_when_structured_data_missing(mock_finn):
    finn = mock_finn(_handler(homes_data=False, torget_hydration=False))
    homes = get_listing(finn, "100")
    assert (homes.source, homes.title) == ("html", "Lys 3-roms")
    torget = get_listing(finn, "300")
    assert torget.source == "html"


def test_not_found(mock_finn):
    with pytest.raises(ListingNotFoundError):
        get_listing(mock_finn(_handler()), "999")


@pytest.mark.parametrize("bad", ["abc", "", "12-3"])
def test_non_numeric_finnkode(mock_finn, bad):
    with pytest.raises(ValueError, match="numeric"):
        get_listing(mock_finn(_handler()), bad)


@pytest.mark.parametrize("path,expected", [
    ("/recommerce/forsale/item/1", "torget"),
    ("/realestate/homes/ad.html", "realestate"),
    ("/realestate/lettings/ad.html", "lettings"),
    ("/realestate/planned/ad.html", "realestate-planned"),
    ("/mobility/item/1", "mobility"),
    ("/", "unknown"),
])
def test_marketplace_from_path(path, expected):
    assert _marketplace_from_path(path) == expected


def test_html_to_text():
    assert _html_to_text("<p>A<br/>B</p><p>C</p>") == "A\nB\n\nC"
    assert _html_to_text("") == ""


def test_project_listing_has_no_price_but_project_facts(mock_finn):
    project = {"ad": {
        "title": "Nytt prosjekt", "projectName": "Eksempeltunet", "ownershipType": "Selveier",
        "phases": {"current": "PHASE_MOVE_IN", "sale_start": "Våren 2026", "acquisition": "Desember 2026"},
        "location": {}, "facilities": ["Hage"],
    }, "meta": {}}

    def handler(request):
        if request.url.path == "/500":
            return httpx.Response(301, headers={"location": "https://www.finn.no/realestate/project/ad.html?finnkode=500"})
        return route_data_response({"routes/realestate/item/project-ad": {"objectData": project}})

    listing = get_listing(mock_finn(handler), "500")
    assert listing.marketplace == "realestate-project"
    assert (listing.price, listing.price_label) == (None, None)
    assert listing.key_info == {
        "ownership": "Selveier",
        "project_name": "Eksempeltunet",
        "project_phase": "PHASE_MOVE_IN",
        "project_sale_start": "Våren 2026",
        "project_completion": "Desember 2026",
    }
