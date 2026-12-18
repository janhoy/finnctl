"""Offline tests for listing and editing an ad's images."""

import base64
import json

import httpx
import pytest

from finnctl import auth
from finnctl.marketplaces import ad_images

SESSION = auth.Session(cookie="c=1")


def _page(item_data, state):
    config = {"itemState": state, "model": [],
              "item": {"data": item_data, "model": "recommerce", "etag": "e1", "violations": []}}
    b64 = base64.b64encode(json.dumps(config).encode()).decode()
    return f"<div data-config='{b64}'></div>"


def _imgs(n):
    return [{"uri": f"item/7/old{i}", "description": "", "width": 4, "height": 3} for i in range(1, n + 1)]


class Fake:
    def __init__(self, state="draft", count=3, put_status=409):
        self.state, self.count, self.put_status = state, count, put_status
        self.requests: list[httpx.Request] = []
        self.uploads = 0

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/recommerce/create/7":
            return httpx.Response(200, text=_page({"title": "t", "image": _imgs(self.count)}, self.state))
        if path == "/recommerce/create/api/image/7":
            self.uploads += 1
            return httpx.Response(200, json={"data": {"path": f"item/7/new{self.uploads}", "width": 1, "height": 1}})
        if path == "/recommerce/create/api/item/7/validate":
            return httpx.Response(200, json={"violations": []})
        if path == "/recommerce/create/api/item/7":
            if self.put_status == 409:
                return httpx.Response(409, json={"etag": "e2", "violations": [{"field": "f", "message": "m"}]})
            return httpx.Response(self.put_status, json={"etag": "e2"})
        return httpx.Response(404)

    def saved(self):
        put = [r for r in self.requests if r.method == "PUT" and r.url.path.endswith("/item/7")][-1]
        return json.loads(put.content)


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "new.jpg"
    p.write_bytes(b"x")
    return p


def test_plan_images():
    assert ad_images.plan_images(4) == [1, 2, 3, 4]
    assert ad_images.plan_images(4, order=[3]) == [3, 1, 2, 4]
    assert ad_images.plan_images(5, remove=[2], order=[5, 1]) == [5, 1, 3, 4]
    with pytest.raises(ValueError, match="no image at position 6"):
        ad_images.plan_images(5, remove=[6])
    with pytest.raises(ValueError, match="twice"):
        ad_images.plan_images(5, order=[1, 1])
    with pytest.raises(ValueError, match="both removed and ordered"):
        ad_images.plan_images(5, remove=[2], order=[2])


def test_list_images(mock_finn):
    result = ad_images.list_ad_images(mock_finn(Fake(count=2)), SESSION, "7")
    assert [(i.position, i.uri) for i in result.images] == [(1, "item/7/old1"), (2, "item/7/old2")]
    assert result.images[0].url == "https://images.finncdn.no/dynamic/default/item/7/old1"
    assert result.state == "draft"


def test_draft_add_remove_reorder_without_publishing(mock_finn, photo):
    fake = Fake(count=3)
    result = ad_images.edit_ad_images(mock_finn(fake), SESSION, "7", add=[photo], remove=[2], order=[4])
    body = fake.saved()
    assert body["commit"] is False
    assert [i["uri"] for i in body["data"]["image"]] == ["item/7/new1", "item/7/old1", "item/7/old3"]
    assert body["data"]["title"] == "t"
    assert (result.changed, result.live, len(result.images)) == (True, False, 3)
    assert result.violations == [{"field": "f", "message": "m"}]


def test_published_ad_needs_live(mock_finn, photo):
    fake = Fake(state="edit")
    with pytest.raises(ValueError, match="published.*live=True"):
        ad_images.edit_ad_images(mock_finn(fake), SESSION, "7", add=[photo])
    assert fake.uploads == 0 and not any(r.method == "PUT" for r in fake.requests)


def test_published_ad_with_live_commits(mock_finn):
    fake = Fake(state="edit", put_status=200)
    result = ad_images.edit_ad_images(mock_finn(fake), SESSION, "7", remove=[1], live=True)
    body = fake.saved()
    assert body["commit"] is True and body["itemState"] == "edit"
    assert [i["uri"] for i in body["data"]["image"]] == ["item/7/old2", "item/7/old3"]
    assert any(r.url.path.endswith("/validate") for r in fake.requests)
    assert result.live is True


def test_refused_live_change_raises(mock_finn):
    fake = Fake(state="edit", put_status=409)
    with pytest.raises(ValueError, match="refused the change: f: m"):
        ad_images.edit_ad_images(mock_finn(fake), SESSION, "7", order=[2], live=True)


def test_nothing_to_do_does_not_save(mock_finn):
    fake = Fake()
    result = ad_images.edit_ad_images(mock_finn(fake), SESSION, "7", order=[1])
    assert result.changed is False
    assert not any(r.method == "PUT" for r in fake.requests)


def test_other_states_are_refused(mock_finn):
    with pytest.raises(ValueError, match="only drafts and published"):
        ad_images.edit_ad_images(mock_finn(Fake(state="disposed")), SESSION, "7", order=[2])


def test_cli_images_and_create(monkeypatch, tmp_path):
    from typer import testing as typer_testing

    from finnctl.commands import torget_ads
    from finnctl.main import app
    from finnctl.marketplaces.ad_create import DraftResult
    from finnctl.marketplaces.ad_images import AdImages

    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    seen = {}

    def fake_edit(finn, session, finn_id, **kw):
        seen.update(kw)
        return AdImages(finn_id=finn_id, state="draft", edit_url="u", images=[], changed=True)

    def fake_create(finn, session, **kw):
        seen.update(kw)
        return DraftResult(finn_id="7", edit_url="u", title=kw["title"], category="C", images=0)

    monkeypatch.setattr(torget_ads, "edit_ad_images", fake_edit)
    monkeypatch.setattr(torget_ads, "create_draft_ad", fake_create)
    runner = typer_testing.CliRunner()

    r = runner.invoke(app, ["torget", "ads", "images", "7", "--remove", "2,5", "--order", "3", "--live"])
    assert r.exit_code == 0, r.output
    assert (seen["remove"], seen["order"], seen["live"]) == ([2, 5], [3], True)

    text = tmp_path / "ad.txt"
    text.write_text("Pen telefon.", encoding="utf-8")
    r = runner.invoke(app, ["torget", "ads", "create", "-t", "iPhone", "-c", "Mobiltelefoner", "-p", "5000",
                            "--condition", "good", "-a", "mobile_brand=Apple", "-f", str(text), "--json"])
    assert r.exit_code == 0, r.output
    assert seen["description"] == "Pen telefon."
    assert seen["attributes"] == {"mobile_brand": "Apple"}
    assert json.loads(r.output)["finn_id"] == "7"

    r = runner.invoke(app, ["torget", "ads", "create", "-t", "x", "-c", "y", "-a", "novalue"])
    assert r.exit_code == 1
