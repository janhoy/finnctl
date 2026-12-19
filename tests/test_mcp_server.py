"""
Tests for the MCP server, through a real MCP client session connected in memory.

finn.no is never contacted: core-library calls are monkeypatched.
"""

from typing import get_args

import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from finnctl import auth  # noqa: E402
from finnctl.marketplaces import (  # noqa: E402
    ad_cache,
    ad_put,
    lettings,
    my_items,
    realestate,
    torget,
)
from finnctl.marketplaces.listing import ListingNotFoundError  # noqa: E402
from finnctl.marketplaces.realestate import HomeAd, HomeSearchResult, RealestateClient  # noqa: E402
from finnctl.mcp_server import server  # noqa: E402
from finnctl.mcp_server.server import build_server  # noqa: E402

READ_TOOLS = {
    "search_torget", "search_homes_for_sale", "search_homes_for_rent", "get_listing",
    "session_status", "list_my_ads", "get_my_ad", "list_cached_ads", "cache_my_ad",
    "list_my_ad_images",
}
WRITE_TOOLS = {"pause_ad", "push_ad", "republish_ad", "delete_cached_ad", "create_draft_torget_ad",
               "edit_my_ad_images", "edit_my_ad"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real session or cache: tests opt in explicitly."""
    monkeypatch.setattr(ad_cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(auth, "load_session", lambda: None)


async def _tools(allow_write=False):
    async with create_connected_server_and_client_session(build_server(allow_write=allow_write)) as client:
        return {t.name: t for t in (await client.list_tools()).tools}


async def _call(name, args=None, *, allow_write=False):
    async with create_connected_server_and_client_session(build_server(allow_write=allow_write)) as client:
        return await client.call_tool(name, args or {})


# ── registration & schemas ────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_read_only_by_default():
    assert set(await _tools()) == READ_TOOLS


@pytest.mark.anyio
async def test_write_tools_only_with_flag():
    assert set(await _tools(allow_write=True)) == READ_TOOLS | WRITE_TOOLS


@pytest.mark.anyio
async def test_annotations_and_titles():
    tools = await _tools(allow_write=True)
    for name, tool in tools.items():
        assert tool.title, name
        assert tool.description, name
        a = tool.annotations
        if name == "create_draft_torget_ad":  # adds a draft, changes nothing that exists
            assert a.readOnlyHint is False and a.destructiveHint is False, name
        elif name in WRITE_TOOLS:
            assert a.destructiveHint is True and a.readOnlyHint is False, name
        elif name == "cache_my_ad":
            assert a.readOnlyHint is False and a.destructiveHint is False, name
        else:
            assert a.readOnlyHint is True, name


@pytest.mark.anyio
async def test_enum_and_output_schemas():
    tools = await _tools()
    homes = tools["search_homes_for_sale"]
    sort = homes.inputSchema["properties"]["sort"]
    assert set(sort["enum"]) == set(realestate.SORT_MAP)
    assert {"ads", "total", "page", "last_page"} <= set(homes.outputSchema["properties"])
    assert "key_info" in tools["get_listing"].outputSchema["properties"]


def test_literals_match_core_maps():
    """The tool enums are spelled out for readability; keep them in step with the core."""
    assert set(get_args(server.TorgetSort)) == set(torget.SORT_MAP)
    assert set(get_args(server.HomesSort)) == set(realestate.SORT_MAP)
    assert set(get_args(server.LettingsSort)) == set(lettings.SORT_MAP)
    assert set(get_args(server.HomesPropertyType)) == set(realestate.PROPERTY_TYPES)
    assert set(get_args(server.LettingsPropertyType)) == set(lettings.PROPERTY_TYPES)
    assert set(get_args(server.Ownership)) == set(realestate.OWNERSHIP_TYPES)
    assert set(get_args(server.AdState)) == set(my_items.STATE_MAP)
    assert set(get_args(server.TorgetCondition)) == set(torget.CONDITION_FILTER)
    assert set(get_args(server.TorgetSeller)) == set(torget.SELLER_FILTER)
    assert set(get_args(server.TorgetTradeType)) == set(torget.TRADE_TYPE_FILTER)
    assert set(get_args(server.TorgetSearchTradeType)) == set(torget.SEARCH_TRADE_TYPES)


@pytest.mark.anyio
async def test_search_torget_passes_filters_to_core(monkeypatch):
    seen = {}

    def fake_search(self, query, **kw):
        seen.update(kw, query=query)
        from finnctl.client import SearchAd, SearchResult
        return SearchResult(ads=[SearchAd(id="1", title="t", url="u", price=5000, seller="private")], total=1)

    monkeypatch.setattr(torget.TorgetClient, "search", fake_search)
    result = await _call("search_torget", {
        "query": '"iphone 15 pro" AND (128gb OR "128 gb")',
        "condition": "good", "seller": "private", "trade_type": "sale",
    })
    assert not result.isError
    assert seen["query"] == '"iphone 15 pro" AND (128gb OR "128 gb")'
    assert (seen["condition"], seen["condition_only"]) == ("good", None)
    assert (seen["seller"], seen["trade_type"]) == ("private", "sale")
    ad = result.structuredContent["ads"][0]
    assert (ad["seller"], ad["sold"]) == ("private", False)


@pytest.mark.anyio
async def test_limit_covers_a_whole_finn_page():
    """Torget pages hold 53 ads; a lower cap would hide some of them on every page."""
    schema = (await _tools())["search_torget"].inputSchema["properties"]["limit"]
    assert schema["maximum"] >= 53


@pytest.mark.anyio
async def test_search_torget_rejects_unknown_condition():
    result = await _call("search_torget", {"query": "x", "condition": ["mint"]})
    assert result.isError


@pytest.mark.anyio
async def test_search_torget_defaults_and_exact_condition(monkeypatch):
    seen = {}

    def fake_search(self, query, **kw):
        seen.update(kw)
        from finnctl.client import SearchResult
        return SearchResult(ads=[], total=0)

    monkeypatch.setattr(torget.TorgetClient, "search", fake_search)
    await _call("search_torget", {"query": "x"})
    assert (seen["trade_type"], seen["condition"], seen["condition_only"]) == ("offered", None, None)
    await _call("search_torget", {"query": "x", "condition_only": ["good"]})
    assert seen["condition_only"] == ["good"]
    schema = (await _tools())["search_torget"].inputSchema["properties"]
    assert schema["trade_type"]["default"] == "offered"
    assert "or better" in schema["condition"]["description"]


# ── tool calls ────────────────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_search_homes_returns_structured_content_and_applies_limit(monkeypatch):
    seen = {}

    def fake_search(self, query=None, **kw):
        seen.update(kw, query=query)
        ads = [HomeAd(id=str(i), title=f"Bolig {i}", url=f"https://www.finn.no/{i}", price=i * 1000)
               for i in range(1, 6)]
        return HomeSearchResult(ads=ads, total=99, page=kw["page"], last_page=4)

    monkeypatch.setattr(RealestateClient, "search", fake_search)
    result = await _call("search_homes_for_sale", {
        "property_types": ["leilighet"], "ownership": ["selveier"], "location": "Oslo",
        "sort": "price-asc", "page": 2, "limit": 3,
    })
    assert not result.isError
    data = result.structuredContent
    assert (data["total"], data["page"], data["last_page"]) == (99, 2, 4)
    assert [a["id"] for a in data["ads"]] == ["1", "2", "3"]
    assert seen["property_types"] == ["leilighet"]
    assert seen["ownership_types"] == ["selveier"]
    assert seen["sort"] == "price-asc"


@pytest.mark.anyio
async def test_invalid_enum_is_rejected():
    result = await _call("search_homes_for_sale", {"sort": "cheapest"})
    assert result.isError


@pytest.mark.anyio
async def test_get_listing_validates_and_maps_not_found(monkeypatch):
    def not_found(finn, code):
        raise ListingNotFoundError(f"No finn.no ad with finnkode {code}")

    monkeypatch.setattr(server, "get_listing", not_found)
    bad = await _call("get_listing", {"finnkode": "abc"})
    assert bad.isError
    missing = await _call("get_listing", {"finnkode": "123"})
    assert missing.isError
    assert "No finn.no ad with finnkode 123" in missing.content[0].text


@pytest.mark.anyio
async def test_auth_tools_explain_how_to_log_in():
    result = await _call("list_my_ads")
    assert result.isError
    assert "finnctl login" in result.content[0].text


@pytest.mark.anyio
async def test_session_status_when_logged_out():
    result = await _call("session_status")
    assert not result.isError
    assert result.structuredContent["logged_in"] is False


@pytest.mark.anyio
async def test_session_status_never_exposes_cookie(monkeypatch):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="secret=1", email="a@b", login_id=7))
    result = await _call("session_status")
    assert result.structuredContent == {"logged_in": True, "email": "a@b", "login_id": 7, "spid_id": None}
    assert "secret" not in result.content[0].text


@pytest.mark.anyio
async def test_pause_ad_resolves_cache_name(monkeypatch):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    ad_cache.AdCache.save("456", {"data": {"title": "Stol"}}, [], name="stolen")
    paused = []
    monkeypatch.setattr(ad_put, "pause_ad", lambda finn, s, fid: paused.append(fid))

    result = await _call("pause_ad", {"id_or_name": "stolen"}, allow_write=True)
    assert not result.isError
    assert result.structuredContent == {"finn_id": "456", "paused": True}
    assert paused == ["456"]


@pytest.mark.anyio
async def test_push_ad_requires_cached_ad(monkeypatch):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    result = await _call("push_ad", {"id_or_name": "nope"}, allow_write=True)
    assert result.isError
    assert "cache_my_ad" in result.content[0].text


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["..", "../x", ".hidden", "a/b"])
async def test_cache_name_traversal_is_rejected(monkeypatch, name):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    result = await _call("cache_my_ad", {"finn_id": "123", "name": name})
    assert result.isError
    deleted = await _call("delete_cached_ad", {"id_or_name": name}, allow_write=True)
    assert deleted.isError


@pytest.mark.anyio
async def test_expired_session_maps_to_login_hint(monkeypatch):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))

    def expired(self, **kw):
        raise auth.SessionExpiredError("expired")

    monkeypatch.setattr(my_items.MyItemsClient, "fetch_all", expired)
    result = await _call("list_my_ads")
    assert result.isError
    assert "finnctl login" in result.content[0].text


@pytest.mark.anyio
async def test_session_status_is_read_only(monkeypatch):
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    monkeypatch.setattr(auth, "fetch_identity", lambda c: {"loginId": 5, "email": "x@y"})
    monkeypatch.setattr(auth, "save_session", lambda s: pytest.fail("session_status must not write"))
    result = await _call("session_status")
    assert result.structuredContent["login_id"] == 5


@pytest.mark.anyio
async def test_edit_my_ad_images_passes_positions_and_live(monkeypatch):
    from finnctl.marketplaces.ad_images import AdImages
    monkeypatch.setattr(auth, "load_session", lambda: auth.Session(cookie="c=1"))
    seen = {}

    def fake_edit(finn, session, finn_id, **kw):
        seen.update(kw, finn_id=finn_id)
        return AdImages(finn_id=finn_id, state="edit", edit_url="u", images=[], changed=True, live=True)

    monkeypatch.setattr(server, "edit_ad_images", fake_edit)
    result = await _call("edit_my_ad_images", {"finn_id": "5", "remove": [2], "order": [3, 1], "live": True},
                         allow_write=True)
    assert not result.isError
    assert (seen["finn_id"], seen["remove"], seen["order"], seen["live"]) == ("5", [2], [3, 1], True)
    assert result.structuredContent["live"] is True


@pytest.mark.anyio
async def test_edit_my_ad_passes_fields_and_live(monkeypatch):
    from finnctl.marketplaces.ad_edit import AdEdit
    seen = {}

    def fake_edit(finn, session, finn_id, **kw):
        seen.update(kw, finn_id=finn_id)
        return AdEdit(finn_id=finn_id, state="edit", edit_url="u", title="t", price=100,
                      changes={"price": {"from": 150, "to": 100}}, changed=True, live=True)

    monkeypatch.setattr(server, "edit_ad", fake_edit)
    monkeypatch.setattr(server.auth, "load_session", lambda: auth.Session(cookie="c=1"))
    result = await _call("edit_my_ad", {"finn_id": "5", "price": 100, "live": True}, allow_write=True)
    assert not result.isError
    assert (seen["finn_id"], seen["price"], seen["title"], seen["live"]) == ("5", 100, None, True)
    assert result.structuredContent["changes"] == {"price": {"from": 150, "to": 100}}
    assert result.structuredContent["changed"] is True


def test_finnctl_mcp_subcommand_runs_the_server(monkeypatch):
    from typer import testing as typer_testing

    from finnctl.main import app

    calls = []
    monkeypatch.setattr(server, "run", lambda **kw: calls.append(kw))
    runner = typer_testing.CliRunner()

    r = runner.invoke(app, ["mcp"])
    assert r.exit_code == 0, r.output
    assert r.output == ""  # stdout belongs to the protocol
    r = runner.invoke(app, ["mcp", "--allow-write", "--log-level", "info"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["mcp"], env={"FINNCTL_MCP_ALLOW_WRITE": "1"})
    assert r.exit_code == 0, r.output
    assert calls == [{"allow_write": False, "log_level": "WARNING"},
                     {"allow_write": True, "log_level": "INFO"},
                     {"allow_write": True, "log_level": "WARNING"}]
    assert runner.invoke(app, ["mcp", "--log-level", "loud"]).exit_code != 0


def test_finnctl_mcp_alias_runs_the_server(monkeypatch):
    calls = []
    monkeypatch.setattr(server, "run", lambda **kw: calls.append(kw))
    server.main(["--allow-write"])
    assert calls == [{"allow_write": True, "log_level": "WARNING"}]
