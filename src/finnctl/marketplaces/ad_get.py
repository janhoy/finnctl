"""
Fetches full ad data from finn.no for caching.

Source: the edit page at /recommerce/create/<finn_id> embeds the complete
ad payload (in API-ready format): today as base64-encoded JSON in the
``data-config`` attribute of the form's root element, earlier as a JSON script
tag. The payload is the format accepted by PUT /recommerce/create/api/item/<id>.
"""

from __future__ import annotations

import base64
import binascii
import json
import re

from ..auth import Session, check_authenticated, check_finn_id
from ..client import FinnClient

EDIT_BASE = "/recommerce/create"


def fetch_edit_config(finn: FinnClient, session: Session, finn_id: str) -> dict:
    """
    The edit page's full config: ``item`` (data, model name, etag, violations),
    ``itemState`` (e.g. "draft"), and ``model``, the form: every field with its
    label, the categories it applies to and its options.

    Raises ValueError if the page has no config (not your ad, or not editable).
    """
    finn_id = check_finn_id(finn_id)
    resp = finn._http.get(f"{EDIT_BASE}/{finn_id}", headers=session.auth_header())
    check_authenticated(resp)
    resp.raise_for_status()
    config = _data_config(resp.text)
    if config is None or not isinstance(config.get("item"), dict):
        raise ValueError(
            f"Could not read the edit page of {finn_id}. "
            "The ad may not belong to you, or may not be editable."
        )
    return config


def _data_config(html: str) -> dict | None:
    m = re.search(r"""data-config=(['"])([A-Za-z0-9+/=]+)\1""", html)
    if not m:
        return None
    try:
        config = json.loads(base64.b64decode(m.group(2)))
    except (binascii.Error, ValueError):
        return None
    return config if isinstance(config, dict) else None


def fetch_ad_payload(finn: FinnClient, session: Session, finn_id: str) -> dict:
    """
    Fetch the full ad edit payload from finn.no's recommerce create page.

    Returns a dict with keys: data (title, address, image, description,
    trade_type, price, category, condition), model, etag, state, violations.

    Raises ValueError if the ad cannot be fetched or parsed.
    """
    finn_id = check_finn_id(finn_id)
    resp = finn._http.get(
        f"{EDIT_BASE}/{finn_id}",
        headers=session.auth_header(),
    )
    check_authenticated(resp)
    resp.raise_for_status()
    return _extract_payload(resp.text, finn_id)


def _extract_payload(html: str, finn_id: str) -> dict:
    """Find and parse the embedded JSON ad payload in the edit page HTML."""
    config = _data_config(html)
    if config and isinstance(config.get("item"), dict) and "data" in config["item"]:
        return {**config["item"], "state": config.get("itemState")}
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL)
    for script in scripts:
        s = script.strip()
        if not s.startswith("{"):
            continue
        try:
            data = json.loads(s)
        except json.JSONDecodeError:
            continue
        if "data" in data and "model" in data and "etag" in data:
            return data
    raise ValueError(
        f"Could not extract ad payload for {finn_id}. "
        "The ad may not belong to you, or may not be editable."
    )


def image_uris(payload: dict) -> list[str]:
    """Return the list of image URIs from an ad payload."""
    return [img["uri"] for img in payload.get("data", {}).get("image", [])]


def marketplace_from_payload(payload: dict) -> str:
    model = payload.get("model", "recommerce")
    return {"recommerce": "torget", "car": "bil", "realestate": "eiendom"}.get(model, model)
