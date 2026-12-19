"""Offline tests for changing an ad's title, description and price."""

import base64
import json

import httpx
import pytest

from finnctl import auth
from finnctl.marketplaces import ad_edit

SESSION = auth.Session(cookie="c=1")
IMAGES = [{"uri": "item/7/a", "description": "", "width": 4, "height": 3}]


def _page(state, trade_type="SELL"):
    data = {"title": "Gammel tittel", "description": "Tekst.", "price": {"price_amount": 150},
            "trade_type": trade_type, "category": 3213, "condition": 2, "image": IMAGES}
    config = {"itemState": state, "model": [],
              "item": {"data": data, "model": "recommerce", "etag": "e1", "violations": []}}
    return f"<div data-config='{base64.b64encode(json.dumps(config).encode()).decode()}'></div>"


class Fake:
    def __init__(self, state="edit", trade_type="SELL", violations=(), put_status=200):
        self.state, self.trade_type = state, trade_type
        self.violations, self.put_status = list(violations), put_status
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/recommerce/create/7":
            return httpx.Response(200, text=_page(self.state, self.trade_type))
        if path == "/recommerce/create/api/item/7/validate":
            return httpx.Response(200, json={"violations": self.violations})
        if path == "/recommerce/create/api/item/7":
            if self.put_status == 409:
                return httpx.Response(409, json={"violations": [{"field": "price", "message": "for lav"}]})
            return httpx.Response(self.put_status, json={"etag": "e2"})
        return httpx.Response(404)

    def puts(self):
        return [json.loads(r.content) for r in self.requests
                if r.method == "PUT" and r.url.path.endswith("/item/7")]


def test_published_price_change_needs_live_and_saves_nothing_without(mock_finn):
    fake = Fake()
    with pytest.raises(ValueError, match="live=True"):
        ad_edit.edit_ad(mock_finn(fake), SESSION, "7", price=100)
    assert fake.puts() == []


def test_published_change_commits_only_given_fields(mock_finn):
    fake = Fake()
    result = ad_edit.edit_ad(mock_finn(fake), SESSION, "7", price=100, title="Ny tittel ", live=True)
    (body,) = fake.puts()
    assert body["commit"] is True and body["itemState"] == "edit"
    assert body["data"]["price"] == {"price_amount": 100}
    assert body["data"]["title"] == "Ny tittel"
    # everything else goes back untouched
    assert body["data"]["description"] == "Tekst."
    assert body["data"]["image"] == IMAGES
    assert (body["data"]["category"], body["data"]["condition"]) == (3213, 2)
    assert result.changes == {"price": {"from": 150, "to": 100},
                              "title": {"from": "Gammel tittel", "to": "Ny tittel"}}
    assert result.live and result.changed and (result.title, result.price) == ("Ny tittel", 100)
    # finn.no's validation ran first, with the new values
    validate = next(r for r in fake.requests if r.url.path.endswith("/validate"))
    assert json.loads(validate.content)["price"] == {"price_amount": 100}


def test_draft_is_saved_without_publishing(mock_finn):
    fake = Fake(state="draft")
    result = ad_edit.edit_ad(mock_finn(fake), SESSION, "7", description="Ny tekst.")
    (body,) = fake.puts()
    assert body["commit"] is False and body["itemState"] == "draft"
    assert body["data"]["description"] == "Ny tekst."
    assert not result.live
    assert not any(r.url.path.endswith("/validate") for r in fake.requests)


def test_no_change_saves_nothing(mock_finn):
    fake = Fake()
    result = ad_edit.edit_ad(mock_finn(fake), SESSION, "7", price=150, title="Gammel tittel")
    assert not result.changed and fake.puts() == []


def test_refusals(mock_finn):
    with pytest.raises(ValueError, match="would refuse"):
        ad_edit.edit_ad(mock_finn(Fake(violations=[{"field": "title", "message": "m"}])), SESSION, "7",
                        title="x", live=True)
    with pytest.raises(ValueError, match="refused the change"):
        ad_edit.edit_ad(mock_finn(Fake(put_status=409)), SESSION, "7", price=1, live=True)
    with pytest.raises(ValueError, match="not for sale"):
        ad_edit.edit_ad(mock_finn(Fake(trade_type="GIVEAWAY")), SESSION, "7", price=1, live=True)
    with pytest.raises(ValueError, match="only drafts and published"):
        ad_edit.edit_ad(mock_finn(Fake(state="other")), SESSION, "7", price=1, live=True)
    with pytest.raises(ValueError, match="empty"):
        ad_edit.edit_ad(mock_finn(Fake()), SESSION, "7", title="  ")


def test_cli_edit(monkeypatch, tmp_path):
    from typer import testing as typer_testing

    from finnctl.commands import torget_ads
    from finnctl.main import app

    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    seen = {}

    def fake_edit(finn, session, finn_id, **kw):
        seen.update(kw, finn_id=finn_id)
        return ad_edit.AdEdit(finn_id=finn_id, state="edit", edit_url="u", title="t", price=kw["price"],
                              changes={"price": {"from": 150, "to": kw["price"]}}, changed=True, live=True)

    monkeypatch.setattr(torget_ads, "edit_ad", fake_edit)
    runner = typer_testing.CliRunner()

    r = runner.invoke(app, ["torget", "ads", "edit", "7", "--price", "100", "--live"])
    assert r.exit_code == 0, r.output
    assert (seen["finn_id"], seen["price"], seen["title"], seen["live"]) == ("7", 100, None, True)
    assert "150 → 100" in r.output

    text = tmp_path / "t.txt"
    text.write_text("Ny tekst.", encoding="utf-8")
    r = runner.invoke(app, ["torget", "ads", "edit", "7", "-f", str(text), "-p", "90", "--json"])
    assert r.exit_code == 0, r.output
    assert seen["description"] == "Ny tekst." and json.loads(r.output)["changed"] is True

    assert runner.invoke(app, ["torget", "ads", "edit", "7"]).exit_code == 1
