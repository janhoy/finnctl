"""Tests for republish_ad and AdCache finn_id resolution (offline, all I/O stubbed)."""

import json

import pytest

from finnctl.auth import Session
from finnctl.marketplaces import ad_cache, ad_republish
from finnctl.marketplaces.ad_cache import AdCache

SESSION = Session(cookie="c=1")


@pytest.fixture(autouse=True)
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_cache, "CACHE_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def finn_api(monkeypatch):
    """Stub every finn.no call republish_ad makes; record what happened."""
    calls = {"paused": [], "pushed": []}
    state = {"value": "ACTIVE"}

    monkeypatch.setattr(ad_republish, "fetch_ad_state", lambda finn, s, fid: state["value"])
    monkeypatch.setattr(ad_republish, "pause_ad", lambda finn, s, fid: calls["paused"].append(fid))
    monkeypatch.setattr(
        ad_republish, "fetch_ad_payload",
        lambda finn, s, fid: {"data": {"title": "Sofa", "description": "Pen sofa", "image": []},
                              "model": "recommerce", "etag": "e1"},
    )

    def push(finn, s, fid, payload, *, price=None):
        calls["pushed"].append((fid, payload, price))
        return f"https://www.finn.no/recommerce/create/{fid}"

    monkeypatch.setattr(ad_republish, "push_ad", push)
    return calls, state


def test_active_ad_is_paused_cached_and_pushed(finn_api, cache_dir):
    calls, _ = finn_api
    messages = []
    result = ad_republish.republish_ad(None, SESSION, "123", price=900, progress=messages.append)

    assert calls["paused"] == ["123"]
    (fid, payload, price), = calls["pushed"]
    assert (fid, price) == ("123", 900)
    assert payload["data"]["description"] == "Pen sofa."      # duplicate-detection tweak
    assert result.action == "reuploaded" and result.paused
    assert result.prior_state == "ACTIVE"
    assert result.edit_url == "https://www.finn.no/recommerce/create/123"
    assert result.cache_folder == str(cache_dir / "123")
    assert json.loads((cache_dir / "123" / "meta.json").read_text())["finn_id"] == "123"
    assert any("Pausing" in m for m in messages)


def test_expired_ad_without_price_only_opens(finn_api):
    calls, state = finn_api
    state["value"] = "EXPIRED"
    result = ad_republish.republish_ad(None, SESSION, "123")
    assert result.action == "opened" and not result.paused
    assert calls == {"paused": [], "pushed": []}
    assert result.edit_url.endswith("/recommerce/create/123")


def test_expired_ad_with_price_is_reuploaded_without_pause(finn_api):
    calls, state = finn_api
    state["value"] = "EXPIRED"
    result = ad_republish.republish_ad(None, SESSION, "123", price=500)
    assert calls["paused"] == []
    assert calls["pushed"][0][2] == 500
    assert result.action == "reuploaded" and not result.paused


def test_other_states_are_refused(finn_api):
    _, state = finn_api
    state["value"] = "REJECTED"
    with pytest.raises(ValueError, match="REJECTED"):
        ad_republish.republish_ad(None, SESSION, "123")


def test_cache_name_resolves_to_finn_id(finn_api, cache_dir):
    calls, _ = finn_api
    AdCache.save("456", {"data": {"title": "Stol"}}, [], name="stolen")
    ad_republish.republish_ad(None, SESSION, "stolen")
    assert calls["paused"] == ["456"]


def test_resolve_finn_id(cache_dir):
    AdCache.save("789", {"data": {"title": "Bord"}}, [], name="bordet")
    assert AdCache.resolve_finn_id("bordet") == "789"
    assert AdCache.resolve_finn_id("789") == "789"           # found via meta.json
    assert AdCache.resolve_finn_id("111") == "111"           # not cached: passthrough
    assert AdCache.finn_id_of("bordet") == "789"
    with pytest.raises(FileNotFoundError):
        AdCache.finn_id_of("nope")
    (cache_dir / "bordet" / "meta.json").write_text("{broken")
    with pytest.raises(ValueError):
        AdCache.finn_id_of("bordet")
