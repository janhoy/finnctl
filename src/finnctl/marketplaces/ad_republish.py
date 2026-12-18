"""
Re-list one of the user's own ads on finn.no.

The flow depends on the ad's current state:

* EXPIRED: finn.no still holds the ad data, so nothing needs uploading. The user
  only has to open the edit page and publish. If a new price is requested, the
  ad is re-uploaded with that price.
* ACTIVE: the ad is paused first. It is then fetched, cached locally, and pushed
  back as a draft, with a tiny description tweak to avoid finn.no's
  duplicate-ad detection.
* Any other state cannot be republished and raises ValueError.

In every case the ad ends up as a draft, and the user must open the returned
edit URL in a browser to publish it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Literal

from ..auth import Session
from ..client import FinnClient
from .ad_cache import AdCache
from .ad_get import fetch_ad_payload, image_uris, marketplace_from_payload
from .ad_put import EDIT_BASE, pause_ad, push_ad
from .my_items import fetch_ad_state

EDIT_URL_BASE = f"https://www.finn.no{EDIT_BASE}"

Progress = Callable[[str], None]


@dataclass
class RepublishResult:
    finn_id: str
    prior_state: str                          # e.g. "ACTIVE", "EXPIRED"
    action: Literal["opened", "reuploaded"]   # whether anything was uploaded
    paused: bool                              # whether the ad was paused first
    edit_url: str                             # open in a browser to publish
    title: str | None = None
    cache_folder: str | None = None           # set when the ad was re-cached
    price: int | None = None                  # the price override, if any

    def to_dict(self) -> dict:
        return asdict(self)


def republish_ad(
    finn: FinnClient,
    session: Session,
    id_or_name: str,
    *,
    name: str | None = None,
    price: int | None = None,
    progress: Progress | None = None,
) -> RepublishResult:
    """
    Re-list an ad. See the module docstring for the per-state behaviour.

    Args:
        id_or_name: finn ID, or the name of a locally cached ad.
        name:       cache folder name to use when re-caching (defaults to finn ID).
        price:      optional new price (NOK).
        progress:   optional callback that receives human-readable step messages.

    Raises:
        ValueError if the ad's state cannot be republished or the ad can't be parsed.
        httpx.HTTPStatusError on finn.no API failures.
    """
    say = progress or (lambda _msg: None)
    finn_id = AdCache.resolve_finn_id(id_or_name)
    state = fetch_ad_state(finn, session, finn_id)
    edit_url = f"{EDIT_URL_BASE}/{finn_id}"

    if state == "EXPIRED":
        if price is None:
            say(f"Ad {finn_id} is expired — no re-upload needed.")
            return RepublishResult(
                finn_id=finn_id, prior_state=state, action="opened",
                paused=False, edit_url=edit_url,
            )
        return _reupload(finn, session, finn_id, state, name, price, paused=False, say=say)

    if state == "ACTIVE":
        say(f"Pausing active ad {finn_id}…")
        pause_ad(finn, session, finn_id)
        say("Ad paused.")
        return _reupload(finn, session, finn_id, state, name, price, paused=True, say=say)

    raise ValueError(f"Cannot republish ad {finn_id} in state {state!r}.")


def _reupload(
    finn: FinnClient,
    session: Session,
    finn_id: str,
    state: str,
    name: str | None,
    price: int | None,
    *,
    paused: bool,
    say: Progress,
) -> RepublishResult:
    """Fetch the ad, tweak the text, cache it, and push it back as a draft."""
    say(f"Fetching ad {finn_id}…")
    payload = fetch_ad_payload(finn, session, finn_id)

    # Slightly modify the description to avoid finn's duplicate-ad detection.
    data = payload.setdefault("data", {})
    desc = data.get("description", "")
    if desc and not desc.endswith("."):
        data["description"] = desc + "."

    uris = image_uris(payload)
    title = data.get("title", "")
    say(f"  {title}")
    say(f"  {len(uris)} image(s) — downloading…")

    folder = AdCache.save(
        finn_id, payload, uris, name=name, marketplace=marketplace_from_payload(payload)
    )
    say(f"Cached → {folder}")

    if price is not None:
        say(f"Updating price to {price:,} kr…".replace(",", " "))
    say(f"Pushing ad {finn_id} to finn.no…")
    edit_url = push_ad(finn, session, finn_id, payload, price=price)

    return RepublishResult(
        finn_id=finn_id,
        prior_state=state,
        action="reuploaded",
        paused=paused,
        edit_url=edit_url,
        title=title or None,
        cache_folder=str(folder),
        price=price,
    )
