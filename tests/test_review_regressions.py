"""Regression tests for bugs found in review: path traversal, expired sessions, CLI wiring."""

import httpx
import pytest

from finnctl import auth
from finnctl.auth import Session, SessionExpiredError, check_finn_id
from finnctl.marketplaces import ad_cache
from finnctl.marketplaces.ad_cache import AdCache, check_name
from finnctl.marketplaces.ad_get import fetch_ad_payload
from finnctl.marketplaces.ad_put import pause_ad, push_ad
from finnctl.marketplaces.listing import ListingNotFoundError, get_listing
from finnctl.marketplaces.my_items import MyItemsClient

SESSION = Session(cookie="c=1")


@pytest.fixture(autouse=True)
def cache_dir(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setattr(ad_cache, "CACHE_DIR", cache)
    return cache


# ── cache names can't escape the cache folder ─────────────────────────────────

@pytest.mark.parametrize("bad", ["..", ".", "../x", "a/b", "/etc", ".hidden", "", "x" * 101])
def test_check_name_rejects_paths(bad):
    with pytest.raises(ValueError, match="Invalid cache name"):
        check_name(bad)


@pytest.mark.parametrize("good", ["123456", "my-sofa", "staver_v2", "a.b"])
def test_check_name_accepts_folder_names(good):
    assert check_name(good) == good


def test_cache_operations_refuse_traversal(cache_dir):
    victim = cache_dir.parent / "victim"
    victim.mkdir()
    (victim / "meta.json").write_text('{"finn_id": "1"}')

    with pytest.raises(ValueError):
        AdCache.save("1", {"data": {}}, [], name="..")
    with pytest.raises(ValueError):
        AdCache.delete("../victim")
    with pytest.raises(ValueError):
        AdCache.find("../victim")
    assert AdCache.resolve_finn_id("../victim") == "../victim"   # not resolved via the victim
    assert victim.exists()


# ── finn IDs are validated before they go into URL paths ──────────────────────

@pytest.mark.parametrize("bad", ["../x", "12/../34", "abc", ""])
def test_check_finn_id(bad):
    with pytest.raises(ValueError, match="Not a finn ID"):
        check_finn_id(bad)


def test_write_calls_refuse_non_numeric_ids(mock_finn):
    requests = []
    finn = mock_finn(lambda r: requests.append(r) or httpx.Response(200))
    for call in (
        lambda: pause_ad(finn, SESSION, "../../api/x"),
        lambda: push_ad(finn, SESSION, "1/../2", {"data": {}}),
        lambda: fetch_ad_payload(finn, SESSION, "x"),
    ):
        with pytest.raises(ValueError):
            call()
    assert requests == []


# ── an expired session is reported as such ────────────────────────────────────

def _login_redirect(request: httpx.Request) -> httpx.Response:
    if request.url.path.startswith("/auth/login"):
        return httpx.Response(200, html="<html>Logg inn</html>")
    return httpx.Response(302, headers={"location": f"/auth/login?redirectUrl={request.url}"})


def test_expired_session_on_my_items(mock_finn):
    with pytest.raises(SessionExpiredError, match="finnctl login"):
        MyItemsClient(mock_finn(_login_redirect), SESSION).fetch_all()


def test_expired_session_on_ad_payload(mock_finn):
    with pytest.raises(SessionExpiredError):
        fetch_ad_payload(mock_finn(_login_redirect), SESSION, "123")


def test_401_is_session_expired(mock_finn):
    with pytest.raises(SessionExpiredError):
        pause_ad(mock_finn(lambda r: httpx.Response(401)), SESSION, "123")


# ── get_listing stays on finn.no ──────────────────────────────────────────────

@pytest.mark.parametrize("location", ["https://evil.example/x", "/auth/login?redirectUrl=/123"])
def test_get_listing_refuses_odd_redirects(mock_finn, location):
    finn = mock_finn(lambda r: httpx.Response(301, headers={"location": location}))
    with pytest.raises(ListingNotFoundError):
        get_listing(finn, "123")


# ── CLI wiring ────────────────────────────────────────────────────────────────

def test_torget_ads_list_runs(monkeypatch):
    typer_testing = pytest.importorskip("typer.testing")
    from finnctl.commands import ads as ads_cmd
    from finnctl.main import app

    def no_session():
        raise RuntimeError("Not logged in. Run: finnctl login")

    monkeypatch.setattr(ads_cmd, "require_session", no_session)
    result = typer_testing.CliRunner().invoke(app, ["torget", "ads", "list"])
    assert result.exit_code == 1, result.output
    assert not isinstance(result.exception, TypeError)


def test_ads_get_rejects_bad_name():
    typer_testing = pytest.importorskip("typer.testing")
    from finnctl.main import app

    result = typer_testing.CliRunner().invoke(app, ["ads", "get", "123", "--name", ".."])
    assert result.exit_code == 1
    assert "Invalid cache name" in result.output


def test_refresh_identity_without_save_does_not_write(monkeypatch):
    monkeypatch.setattr(auth, "fetch_identity", lambda c: {"loginId": 1, "email": "a@b"})
    monkeypatch.setattr(auth, "save_session", lambda s: pytest.fail("must not save"))
    s = auth.refresh_identity(Session(cookie="c=1"), save=False)
    assert (s.login_id, s.email) == (1, "a@b")


def test_torget_search_cli_passes_filters(monkeypatch):
    from typer import testing as typer_testing

    from finnctl.client import SearchAd, SearchResult
    from finnctl.main import app
    from finnctl.marketplaces import torget

    seen = {}

    def fake_search(self, query, **kw):
        seen.update(kw)
        return SearchResult(ads=[SearchAd(id="1", title="Stol", url="u", price=10, seller="private")], total=1)

    monkeypatch.setattr(torget.TorgetClient, "search", fake_search)
    result = typer_testing.CliRunner().invoke(
        app, ["torget", "search", "stol", "-c", "good", "--seller", "private", "--json"])
    assert result.exit_code == 0, result.output
    assert (seen["condition"], seen["condition_only"], seen["trade_type"]) == ("good", None, "offered")
    assert seen["seller"] == "private"
    assert '"seller": "private"' in result.output
    result = typer_testing.CliRunner().invoke(
        app, ["torget", "search", "stol", "--condition-only", "good", "--condition-only", "used",
              "--type", "wanted", "--json"])
    assert result.exit_code == 0, result.output
    assert (seen["condition"], seen["condition_only"], seen["trade_type"]) == (None, ["good", "used"], "wanted")
