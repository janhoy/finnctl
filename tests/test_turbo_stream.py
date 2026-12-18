"""Tests for the React Router turbo-stream decoder and FinnClient's structured fetchers."""

import httpx
import pytest
from conftest import encode_turbo_stream, route_data_response

from finnctl.client import StructuredDataError
from finnctl.turbo_stream import TurboStreamError, decode


def test_decode_hand_written_payload():
    # Index:   0          1           2          3       4
    payload = ('[{"_1":2},"routes/x",{"_3":4},"data",{"_5":6,"_7":-5,"_8":9,"_10":11,"_13":-7},'
               # 5        6      7          8       9        10      11        12  13
               '"title","Hei","nothing","list",[6,12],"when",["D",0],42,"undef"]')
    assert decode(payload) == {
        "routes/x": {
            "data": {
                "title": "Hei",
                "nothing": None,
                "list": ["Hei", 42],          # index 6 is shared, not duplicated
                "when": "1970-01-01T00:00:00+00:00",
                "undef": None,
            }
        }
    }


def test_decode_ignores_trailing_promise_lines():
    assert decode('[{"_1":2},"a",1]\nP3:[4]\n') == {"a": 1}


@pytest.mark.parametrize("value", [
    {"a": [1, 2, {"b": None}], "c": "x", "d": True, "e": 1.5},
    [],
    "just a string",
])
def test_round_trip_with_test_encoder(value):
    assert decode(encode_turbo_stream(value)) == value


@pytest.mark.parametrize("bad", ["", "<!doctype html>", "{}", "[]", '[{"_1":9}]'])
def test_decode_rejects_garbage(bad):
    with pytest.raises(TurboStreamError):
        decode(bad)


# ── FinnClient.get_route_data / get_json ──────────────────────────────────────

def test_get_route_data_requests_data_twin(mock_finn):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.url)
        return route_data_response({"root": {"x": 1}, "routes/page": {"hello": "verden"}})

    finn = mock_finn(handler)
    data = finn.get_route_data("/realestate/homes/search.html", params={"location": "0.20061"})
    assert data == {"root": {"x": 1}, "routes/page": {"hello": "verden"}}
    assert seen[0].path == "/realestate/homes/search.html.data"
    assert seen[0].params["location"] == "0.20061"


@pytest.mark.parametrize("response", [
    httpx.Response(404, text="<html>Usjda</html>", headers={"content-type": "text/html"}),
    httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"}),
    httpx.Response(200, text="not a stream", headers={"content-type": "text/x-script"}),
])
def test_get_route_data_raises_structured_error(mock_finn, response):
    finn = mock_finn(lambda request: response)
    with pytest.raises(StructuredDataError):
        finn.get_route_data("/x")


def test_get_json(mock_finn):
    finn = mock_finn(lambda r: httpx.Response(200, json={"docs": []}))
    assert finn.get_json("/api") == {"docs": []}

    finn = mock_finn(lambda r: httpx.Response(400, text="bad", headers={"content-type": "text/plain"}))
    with pytest.raises(StructuredDataError):
        finn.get_json("/api")
