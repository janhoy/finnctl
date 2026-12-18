"""
List, add, remove and reorder the images of one of your Torget ads.

Works on drafts (new or expired ads) and on published ads. The difference
matters, and mirrors finn.no's own editor:

- A **draft** (edit page state ``draft``) is saved with ``commit: false``:
  nothing is published.
- A **published** ad (state ``edit``) can only be changed with ``commit: true``,
  the editor's "Lagre endringer" button: the change is live at once. The
  editor never saves a published ad without committing, so neither do we.
  Callers must pass ``live=True`` to allow it.

Positions are 1-based. Images to add are appended after the current ones and
numbered on from them, so ``remove`` and ``order`` can refer to both.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..auth import Session, check_authenticated, check_finn_id
from ..client import FinnClient
from .ad_create import EDIT_BASE, check_image_paths, save_draft, upload_image
from .ad_get import fetch_edit_config

IMAGE_URL = "https://images.finncdn.no/dynamic/default/"

EDITABLE_STATES = ("draft", "edit")


@dataclass
class AdImage:
    position: int
    uri: str
    url: str
    width: int | None = None
    height: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AdImages:
    finn_id: str
    state: str                       # "draft" (not published) or "edit" (published)
    edit_url: str
    images: list[AdImage]
    changed: bool = False
    live: bool = False               # True if the change went straight to the published ad
    violations: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {**asdict(self), "images": [i.to_dict() for i in self.images]}


def _images(entries: Iterable[dict]) -> list[AdImage]:
    return [AdImage(position=n, uri=e["uri"], url=IMAGE_URL + e["uri"],
                    width=e.get("width"), height=e.get("height"))
            for n, e in enumerate(entries, 1)]


def list_ad_images(finn: FinnClient, session: Session, finn_id: str) -> AdImages:
    """The ad's images, in display order (the first is the main picture)."""
    config = fetch_edit_config(finn, session, finn_id)
    return AdImages(
        finn_id=str(finn_id),
        state=str(config.get("itemState")),
        edit_url=f"https://www.finn.no{EDIT_BASE}/{finn_id}",
        images=_images((config["item"].get("data") or {}).get("image") or []),
    )


def plan_images(count: int, *, remove: Iterable[int] = (), order: Sequence[int] | None = None) -> list[int]:
    """
    The new image list as positions (1-based) into the current-plus-added images.

    `order` lists positions to put first, in that order; the rest follow in their
    current order. `remove` drops positions. Raises ValueError on a bad position.
    """
    remove = list(remove)
    order = list(order or [])
    for name, positions in (("remove", remove), ("order", order)):
        bad = [p for p in positions if not 1 <= p <= count]
        if bad:
            raise ValueError(f"{name}: no image at position {', '.join(map(str, bad))} (there are {count})")
        if len(set(positions)) != len(positions):
            raise ValueError(f"{name}: a position is listed twice")
    clash = set(remove) & set(order)
    if clash:
        raise ValueError(f"Position {', '.join(map(str, sorted(clash)))} is both removed and ordered")
    rest = [p for p in range(1, count + 1) if p not in order and p not in remove]
    return order + rest


def validate_ad(finn: FinnClient, session: Session, finn_id: str, data: dict, etag: str) -> list[dict]:
    """Ask finn.no what it would object to in `data`, without saving anything."""
    finn_id = check_finn_id(finn_id)
    resp = finn._http.put(
        f"{EDIT_BASE}/api/item/{finn_id}/validate",
        headers={**session.auth_header(), "Content-Type": "application/json", "E-Tag": etag},
        json=data,
    )
    check_authenticated(resp)
    resp.raise_for_status()
    return resp.json().get("violations") or []


def edit_ad_images(
    finn: FinnClient,
    session: Session,
    finn_id: str,
    *,
    add: Iterable[str | Path] = (),
    remove: Iterable[int] = (),
    order: Sequence[int] | None = None,
    live: bool = False,
    progress: Callable[[str], None] | None = None,
) -> AdImages:
    """
    Add, remove and reorder an ad's images in one save.

    Everything is checked before any upload: the positions, the files, the ad's
    state (a published ad needs ``live=True``) and finn.no's own validation.
    """
    say = progress or (lambda _msg: None)
    finn_id = check_finn_id(finn_id)
    paths = check_image_paths(add)

    config = fetch_edit_config(finn, session, finn_id)
    state = str(config.get("itemState"))
    if state not in EDITABLE_STATES:
        raise ValueError(f"Ad {finn_id} is {state!r}; only drafts and published ads can be edited")
    if state == "edit" and not live:
        raise ValueError(
            f"Ad {finn_id} is published: changing its images changes the live ad at once. "
            "Pass live=True (CLI: --live) to do that."
        )
    item = config["item"]
    data = dict(item.get("data") or {})
    current = list(data.get("image") or [])
    new_order = plan_images(len(current) + len(paths), remove=remove, order=order)
    if not paths and new_order == list(range(1, len(current) + 1)):
        return list_ad_images(finn, session, finn_id)   # nothing to do

    if state == "edit":  # don't upload for a change finn.no would refuse
        blocking = validate_ad(finn, session, finn_id, {**data, "image": current}, item["etag"])
        if blocking:
            raise ValueError("finn.no reports problems with this ad, fix them first: "
                             + "; ".join(f"{v.get('field')}: {v.get('message')}" for v in blocking))

    uploaded = []
    for n, p in enumerate(paths, 1):
        say(f"Uploading image {n}/{len(paths)}: {p.name}")
        uploaded.append(upload_image(finn, session, finn_id, p))
    pool = current + uploaded
    data["image"] = [pool[p - 1] for p in new_order]

    answer = save_draft(finn, session, finn_id, data, item["etag"], commit=(state == "edit"))
    say("Saved the published ad" if state == "edit" else "Saved the draft")
    return AdImages(
        finn_id=finn_id,
        state=state,
        edit_url=f"https://www.finn.no{EDIT_BASE}/{finn_id}",
        images=_images(data["image"]),
        changed=True,
        live=state == "edit",
        violations=answer.get("violations") or [],
    )
