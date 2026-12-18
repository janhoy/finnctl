"""Shared offline test helpers: a FinnClient wired to an in-memory transport."""

import json

import httpx
import pytest

from finnctl.client import BASE_URL, HEADERS, FinnClient


def encode_turbo_stream(value) -> str:
    """
    Minimal turbo-stream encoder (no value sharing), the inverse of
    finnctl.turbo_stream.decode for plain JSON-like data. Lets tests build
    realistic `.data` responses from ordinary dicts.
    """
    values: list = []

    def add(v) -> int:
        if v is None:
            return -5
        idx = len(values)
        values.append(None)
        if isinstance(v, dict):
            values[idx] = {f"_{add(str(k))}": add(val) for k, val in v.items()}
        elif isinstance(v, list):
            values[idx] = [add(x) for x in v]
        else:
            values[idx] = v
        return idx

    add(value)
    return json.dumps(values, ensure_ascii=False)


def route_data_response(routes: dict) -> httpx.Response:
    """A `.data` response wrapping {route_id: loader_data}."""
    body = encode_turbo_stream({route: {"data": data} for route, data in routes.items()})
    return httpx.Response(200, text=body, headers={"content-type": "text/x-script; charset=utf-8"})


@pytest.fixture
def mock_finn():
    """
    Factory: mock_finn(handler) -> FinnClient whose HTTP goes to `handler`
    (a function httpx.Request -> httpx.Response). No network is touched.
    """
    clients = []

    def make(handler) -> FinnClient:
        finn = FinnClient()
        finn._http.close()
        finn._http = httpx.Client(
            base_url=BASE_URL, headers=HEADERS, follow_redirects=True,
            transport=httpx.MockTransport(handler),
        )
        clients.append(finn)
        return finn

    yield make
    for c in clients:
        c.close()
