"""
Change the title, description or price of one of your Torget ads.

Saves the way finn.no's own editor does, as ``ad_images`` does:

- A **draft** (new, expired or sold ad; edit page state ``draft``) is saved
  with ``commit: false``: nothing is published.
- A **published** ad (state ``edit``) is saved with ``commit: true``, the
  editor's "Lagre endringer" button: the change is live at once. Callers must
  pass ``live=True`` to allow it, and finn.no's validation runs first.

Only the fields given change; everything else (images, category, condition,
address…) is sent back as it was.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from ..auth import Session, check_finn_id
from ..client import FinnClient
from .ad_create import EDIT_BASE, save_draft
from .ad_get import fetch_edit_config
from .ad_images import EDITABLE_STATES, validate_ad


@dataclass
class AdEdit:
    finn_id: str
    state: str                       # "draft" (not published) or "edit" (published)
    edit_url: str
    title: str
    price: int | None
    changes: dict[str, dict[str, Any]] = field(default_factory=dict)  # field → {"from": …, "to": …}
    changed: bool = False
    live: bool = False               # True if the change went straight to the published ad
    violations: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _price(data: dict) -> int | None:
    return (data.get("price") or {}).get("price_amount")


def edit_ad(
    finn: FinnClient,
    session: Session,
    finn_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    price: int | None = None,
    live: bool = False,
    progress: Callable[[str], None] | None = None,
) -> AdEdit:
    """
    Change an ad's title, description and/or price in one save.

    Fields left as None are kept. A field given with its current value is not a
    change; if nothing changes, nothing is saved. Raises ValueError for a
    published ad without ``live=True``, for a price on an ad that is not for
    sale, for an empty title or description, or when finn.no refuses.
    """
    say = progress or (lambda _msg: None)
    finn_id = check_finn_id(finn_id)
    if title is not None and not title.strip():
        raise ValueError("The title cannot be empty")
    if description is not None and not description.strip():
        raise ValueError("The description cannot be empty")
    if price is not None and price < 0:
        raise ValueError("The price cannot be negative")

    config = fetch_edit_config(finn, session, finn_id)
    state = str(config.get("itemState"))
    item = config["item"]
    data = dict(item.get("data") or {})
    edit_url = f"https://www.finn.no{EDIT_BASE}/{finn_id}"

    def result(changes: dict, *, saved_live: bool = False, violations: list | None = None) -> AdEdit:
        return AdEdit(finn_id=finn_id, state=state, edit_url=edit_url, title=str(data.get("title") or ""),
                      price=_price(data), changes=changes, changed=bool(changes), live=saved_live, violations=violations or [])

    if state not in EDITABLE_STATES:
        raise ValueError(f"Ad {finn_id} is {state!r}; only drafts and published ads can be edited")

    changes: dict[str, dict[str, Any]] = {}
    if title is not None and title.strip() != data.get("title"):
        changes["title"] = {"from": data.get("title"), "to": title.strip()}
    if description is not None and description.strip() != (data.get("description") or "").strip():
        changes["description"] = {"from": data.get("description"), "to": description.strip()}
    if price is not None and price != _price(data):
        if data.get("trade_type") not in (None, "SELL"):
            raise ValueError(f"Ad {finn_id} is not for sale ({data.get('trade_type')}), so it has no price")
        changes["price"] = {"from": _price(data), "to": price}
    if not changes:
        return result({})

    if state == "edit" and not live:
        raise ValueError(
            f"Ad {finn_id} is published: this changes the live ad at once. "
            "Pass live=True (CLI: --live) to do that."
        )

    for name, change in changes.items():
        if name == "price":
            data["price"] = {**(data.get("price") or {}), "price_amount": change["to"]}
        else:
            data[name] = change["to"]

    if state == "edit":
        blocking = validate_ad(finn, session, finn_id, data, item["etag"])
        if blocking:
            raise ValueError("finn.no would refuse this change: "
                             + "; ".join(f"{v.get('field')}: {v.get('message')}" for v in blocking))

    answer = save_draft(finn, session, finn_id, data, item["etag"], commit=(state == "edit"))
    say("Saved the published ad" if state == "edit" else "Saved the draft")
    return result(changes, saved_live=state == "edit", violations=answer.get("violations") or [])
