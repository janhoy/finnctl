"""Offline tests for creating a Torget draft ad (and reading edit pages)."""

import base64
import json

import httpx
import pytest

from finnctl import auth
from finnctl.marketplaces import ad_create
from finnctl.marketplaces.ad_get import fetch_ad_payload, fetch_edit_config

SESSION = auth.Session(cookie="c=1")

MODEL = [
    {"name": "title", "label": "Annonseoverskrift", "type": "string"},
    {"name": "category", "label": "Kategori", "type": "taxonomy", "values": [
        {"id": 93, "label": "Elektronikk og hvitevarer", "persistable": False},
        {"id": 3217, "parentId": 93, "label": "Telefoner og tilbehør", "persistable": True},
        {"id": 39, "parentId": 3217, "label": "Mobiltelefoner", "persistable": True},
        {"id": 500, "parentId": 93, "label": "Tilbehør", "persistable": True},
        {"id": 501, "parentId": 3217, "label": "Tilbehør", "persistable": True},
    ]},
    {"name": "condition", "label": "Tilstand", "type": "select", "dependencies": {"category": ["39", "500"]},
     "options": [{"value": str(v), "label": f"c{v}"} for v in range(1, 6)]},
    {"name": "mobile_brand", "label": "Merke", "type": "select", "dependencies": {"category": ["39"]},
     "options": [{"value": "631", "label": "Apple"}, {"value": "25", "label": "Samsung"}]},
    {"name": "mobile_memory_size", "label": "Lagringsplass", "type": "select", "dependencies": {"category": ["39"]},
     "options": [{"value": "4", "label": "128 GB"}, {"value": "5", "label": "256 GB"}]},
    {"name": "length", "label": "Lengde", "type": "number", "dependencies": {"category": ["500"]}},
]


def _page(item_data, state="draft", etag='W/"1"'):
    config = {"itemId": 7, "itemState": state, "model": MODEL,
              "item": {"data": item_data, "model": "recommerce", "etag": etag, "violations": []}}
    b64 = base64.b64encode(json.dumps(config).encode()).decode()
    return f"<html><body><div data-config='{b64}'></div></body></html>"


class FakeFinn:
    """Records requests; answers like finn.no's create flow."""

    def __init__(self, state="draft", base=None):
        self.requests: list[httpx.Request] = []
        self.state = state
        self.base = base if base is not None else {"address": {"postalcode": "3045"}, "trade_type": "SELL"}
        self.images = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == ad_create.CREATE_PATH:
            return httpx.Response(301, headers={"location": "/recommerce/create/7"})
        if path == "/recommerce/create/7":
            return httpx.Response(200, text=_page(self.base, self.state))
        if path == "/recommerce/create/api/image/7":
            self.images += 1
            return httpx.Response(200, json={"data": {"path": f"item/7/img{self.images}", "width": 4, "height": 3}})
        if path == "/recommerce/create/api/item/7" and request.method == "PUT":
            return httpx.Response(409, json={"etag": 'W/"2"', "violations": [{"field": "x", "message": "m"}]})
        return httpx.Response(404)

    def put_body(self) -> dict:
        put = [r for r in self.requests if r.method == "PUT"][-1]
        return json.loads(put.content)


@pytest.fixture
def images(tmp_path):
    paths = []
    for name in ("front.jpg", "back.PNG"):
        p = tmp_path / name
        p.write_bytes(b"\xff\xd8 not really an image")
        paths.append(p)
    return paths


def test_edit_page_payload_is_read_from_data_config(mock_finn):
    fake = FakeFinn(base={"title": "Ski"})
    finn = mock_finn(fake)
    assert fetch_ad_payload(finn, SESSION, "7")["data"]["title"] == "Ski"
    assert fetch_ad_payload(finn, SESSION, "7")["state"] == "draft"
    assert fetch_edit_config(finn, SESSION, "7")["model"] == MODEL


def test_create_draft_ad_full_flow(mock_finn, images):
    fake = FakeFinn()
    result = ad_create.create_draft_ad(
        mock_finn(fake), SESSION,
        title=" iPhone 15 Pro ", description="Pen telefon.", category="Mobiltelefoner",
        price=5300, condition="good",
        attributes={"mobile_brand": "apple", "mobile_memory_size": "128 GB"},
        image_paths=images,
    )
    assert (result.finn_id, result.images) == ("7", 2)
    assert result.category == "Elektronikk og hvitevarer > Telefoner og tilbehør > Mobiltelefoner"
    assert result.edit_url == "https://www.finn.no/recommerce/create/7"
    assert result.violations == [{"field": "x", "message": "m"}]

    body = fake.put_body()
    assert body["commit"] is False            # never publish
    assert body["itemState"] == "draft"
    data = body["data"]
    assert data["title"] == "iPhone 15 Pro"
    assert data["address"] == {"postalcode": "3045"}   # the draft's own fields are kept
    # numeric option values go out as numbers: finn.no answers 400 to "3"
    assert (data["category"], data["condition"], data["trade_type"]) == (39, 3, "SELL")
    assert data["price"] == {"price_amount": 5300}
    assert (data["mobile_brand"], data["mobile_memory_size"]) == (631, 4)
    assert [i["uri"] for i in data["image"]] == ["item/7/img1", "item/7/img2"]
    puts = [r for r in fake.requests if r.method == "PUT"]
    # text first (with the page's etag), then again with the images (with the etag finn.no returned)
    assert [p.headers["E-Tag"] for p in puts] == ['W/"1"', 'W/"2"']
    assert "image" not in json.loads(puts[0].content)["data"]
    assert fake.requests.index(puts[0]) < min(i for i, r in enumerate(fake.requests) if "/api/image/" in r.url.path)
    uploads = [r for r in fake.requests if "/api/image/" in r.url.path]
    assert [r.url.params["type"] for r in uploads] == ["image/jpeg", "image/png"]


def test_bad_attribute_fails_before_any_upload(mock_finn, images):
    fake = FakeFinn()
    with pytest.raises(ValueError, match="Lagringsplass.*Options: 128 GB, 256 GB"):
        ad_create.create_draft_ad(
            mock_finn(fake), SESSION, title="t", description="d", category="39", price=1,
            attributes={"mobile_memory_size": "64 GB"}, image_paths=images, finn_id="7",
        )
    assert not any("/api/image/" in r.url.path or r.method == "PUT" for r in fake.requests)


def test_missing_image_fails_before_contacting_finn(mock_finn, tmp_path):
    fake = FakeFinn()
    with pytest.raises(FileNotFoundError, match="image"):
        ad_create.create_draft_ad(
            mock_finn(fake), SESSION, title="t", description="d", category="39", price=1,
            image_paths=[tmp_path / "nope.jpg"],
        )
    assert fake.requests == []


def test_refuses_to_touch_a_published_ad(mock_finn):
    with pytest.raises(ValueError, match="not a draft"):
        ad_create.create_draft_ad(
            mock_finn(FakeFinn(state="active")), SESSION, title="t", description="d",
            category="39", price=1, finn_id="7",
        )


def test_category_lookup():
    assert ad_create.resolve_category(MODEL, "mobiltelefoner")[0] == 39
    assert ad_create.resolve_category(MODEL, "Telefoner og tilbehør > Tilbehør")[0] == 501
    with pytest.raises(ValueError, match="ambiguous"):
        ad_create.resolve_category(MODEL, "Tilbehør")
    with pytest.raises(ValueError, match="Close matches: .*Mobiltelefoner"):
        ad_create.resolve_category(MODEL, "Mobil")


def test_build_data_rules():
    base = {"mobile_brand": "25", "length": 10}
    data, _ = ad_create.build_data(MODEL, base, title="t", description="d", category=500,
                                   trade_type="free", attributes={"length": "130"})
    assert "mobile_brand" not in data           # another category's attribute is dropped
    assert data["length"] == 130 and "price" not in data and data["trade_type"] == "GIVEAWAY"
    with pytest.raises(ValueError, match="needs a price"):
        ad_create.build_data(MODEL, {}, title="t", description="d", category=39)
    with pytest.raises(ValueError, match="not a field of"):
        ad_create.build_data(MODEL, {}, title="t", description="d", category=39, price=1,
                             attributes={"length": "1"})


def test_refused_save_stops_before_uploading(mock_finn, images):
    fake = FakeFinn()
    original = fake.__call__

    def refuse(request):
        if request.method == "PUT":
            fake.requests.append(request)
            return httpx.Response(400, text="bad value")
        return original(request)

    with pytest.raises(ValueError, match="HTTP 400.*bad value"):
        ad_create.create_draft_ad(
            mock_finn(refuse), SESSION, title="t", description="d", category="39", price=1,
            image_paths=images, finn_id="7",
        )
    assert not any("/api/image/" in r.url.path for r in fake.requests)
