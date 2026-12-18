"""
Create a new Torget ad as an unpublished draft.

The flow mirrors finn.no's own "Ny annonse → Torget" pages:

1. ``POST /create-item/start/podium-resource/ad-insertion-frontpage-private-podlet/api/create``
   with ``adType=recommerce`` creates an empty draft and redirects to
   ``/recommerce/create/<finn_id>``.
2. The edit page embeds the draft and the form model (categories, and each
   category's attributes with their options); see ``ad_get.fetch_edit_config``.
3. ``POST /recommerce/create/api/image/<finn_id>`` uploads one image (multipart
   field ``image``) and answers with its path, width and height.
4. ``PUT /recommerce/create/api/item/<finn_id>`` with ``{"commit": false, "data": …}``
   and the ``E-Tag`` header saves the draft. ``commit: true`` is what the
   "Publiser" button sends; this module never sends it.

The draft stays invisible to others until the user publishes it on finn.no.
"""

from __future__ import annotations

import mimetypes
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..auth import Session, check_authenticated, check_finn_id
from ..client import FinnClient
from .ad_get import fetch_edit_config

CREATE_PATH = "/create-item/start/podium-resource/ad-insertion-frontpage-private-podlet/api/create"
EDIT_BASE = "/recommerce/create"

CONDITIONS: dict[str, str] = {
    "new":          "1",  # Helt ny - Uåpnet/med lapp
    "like-new":     "2",  # Som ny - Ikke synlig brukt
    "good":         "3",  # Pent brukt - I god stand
    "used":         "4",  # Godt brukt - Synlig brukt
    "needs-repair": "5",  # Må fikses - Noen mangler/ødelagte deler
}
TRADE_TYPES: dict[str, str] = {"sale": "SELL", "free": "GIVEAWAY", "wanted": "WANTED"}

IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
               ".heic": "image/heic", ".webp": "image/webp"}


@dataclass
class DraftResult:
    finn_id: str
    edit_url: str
    title: str
    category: str
    images: int
    violations: list[dict] = field(default_factory=list)  # what finn.no still wants before publishing

    def to_dict(self) -> dict:
        return asdict(self)


def create_draft(finn: FinnClient, session: Session) -> str:
    """Create an empty Torget draft and return its finn_id."""
    resp = finn._http.post(
        CREATE_PATH,
        headers={**session.auth_header(), "Origin": "https://www.finn.no",
                 "Referer": "https://www.finn.no/create-item/start"},
        data={"adType": "recommerce"},
        follow_redirects=False,
    )
    check_authenticated(resp)
    m = re.search(r"/recommerce/create/(\d+)", resp.headers.get("location", ""))
    if resp.status_code not in (301, 302, 303) or not m:
        raise ValueError(f"finn.no did not create a draft (HTTP {resp.status_code})")
    return m.group(1)


def upload_image(finn: FinnClient, session: Session, finn_id: str, path: str | Path) -> dict:
    """Upload one image file to a draft. Returns its entry for the ad's ``image`` list."""
    finn_id = check_finn_id(finn_id)
    path = Path(path).expanduser()
    content_type = IMAGE_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
    if not content_type or not content_type.startswith("image/"):
        raise ValueError(f"Not an image file: {path.name}")
    if not path.is_file():
        raise FileNotFoundError(f"No such image: {path}")
    with path.open("rb") as fh:
        resp = finn._http.post(
            f"{EDIT_BASE}/api/image/{finn_id}",
            params={"type": content_type, "size": path.stat().st_size},
            headers={**session.auth_header(), "Origin": "https://www.finn.no",
                     "Referer": f"https://www.finn.no{EDIT_BASE}/{finn_id}"},
            files={"image": (path.name, fh, content_type)},
            timeout=180,
        )
    check_authenticated(resp)
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    if not data.get("path"):
        raise ValueError(f"finn.no rejected image {path.name}: {resp.text[:200]}")
    return {"uri": data["path"], "description": "",
            "width": data.get("width"), "height": data.get("height")}


def check_image_paths(paths: Iterable[str | Path]) -> list[Path]:
    """Expand and check local image files. Raises before anything is sent to finn.no."""
    checked = []
    for p in (Path(p).expanduser() for p in paths):
        if not p.is_file():
            raise FileNotFoundError(f"No such image: {p}")
        if p.suffix.lower() not in IMAGE_TYPES:
            raise ValueError(f"Not a supported image type: {p.name} (use {', '.join(IMAGE_TYPES)})")
        checked.append(p)
    return checked


def save_draft(
    finn: FinnClient, session: Session, finn_id: str, data: dict, etag: str, *, commit: bool = False,
) -> dict:
    """
    Save the ad's fields. Returns finn.no's answer (etag, violations…).

    By default (``commit=False``) nothing is published. ``commit=True`` is the
    editor's submit button: on a draft it would publish, so only ``ad_images``
    uses it, for ads that are already published ("Lagre endringer").
    """
    finn_id = check_finn_id(finn_id)
    resp = finn._http.put(
        f"{EDIT_BASE}/api/item/{finn_id}",
        headers={**session.auth_header(), "Content-Type": "application/json", "E-Tag": etag},
        json={"commit": commit, "data": data, "itemState": "edit" if commit else "draft"},
    )
    check_authenticated(resp)
    if resp.status_code == 409:
        if commit:  # a committed change is refused as a whole
            violations = (resp.json() or {}).get("violations") or []
            raise ValueError("finn.no refused the change: "
                             + "; ".join(f"{v.get('field')}: {v.get('message')}" for v in violations))
        return resp.json()  # a draft is saved; violations list what is still missing
    if resp.status_code == 400:
        raise ValueError(f"finn.no refused to save the draft (HTTP 400): {resp.text[:300] or 'no details'}")
    resp.raise_for_status()
    return resp.json() if resp.content else {}


# ── form model helpers ────────────────────────────────────────────────────────

def resolve_category(form_model: list[dict], category: str | int) -> tuple[int, str]:
    """Find a category by id, label ("Mobiltelefoner") or path ("Telefoner og tilbehør > Mobiltelefoner")."""
    values = next(f for f in form_model if f["name"] == "category")["values"]
    by_id = {v["id"]: v for v in values}

    def path(v: dict) -> str:
        parts = [v["label"]]
        while v.get("parentId") in by_id:
            v = by_id[v["parentId"]]
            parts.append(v["label"])
        return " > ".join(reversed(parts))

    if str(category).isdigit() and int(category) in by_id:
        return int(category), path(by_id[int(category)])
    wanted = [p.strip().lower() for p in str(category).split(">")]
    matches = [v for v in values if v.get("persistable", True)
               and [p.lower() for p in path(v).split(" > ")][-len(wanted):] == wanted]
    if len(matches) == 1:
        return matches[0]["id"], path(matches[0])
    if matches:
        raise ValueError(f"Category {category!r} is ambiguous: " + "; ".join(path(v) for v in matches))
    close = [path(v) for v in values if wanted[-1] in v["label"].lower()][:15]
    raise ValueError(f"Unknown category {category!r}." + (f" Close matches: {'; '.join(close)}" if close else ""))


def category_fields(form_model: list[dict], category_id: int) -> dict[str, dict]:
    """The attribute fields finn.no shows for a category, with their options."""
    cid = str(category_id)
    return {f["name"]: f for f in form_model
            if cid in ((f.get("dependencies") or {}).get("category") or [])}


def _wire_value(value: str | int) -> str | int:
    # The form lists option values as strings, but the save endpoint answers 400
    # unless numeric ones are sent as numbers (as the browser does).
    return int(value) if isinstance(value, str) and value.isdigit() else value


def _option_value(fld: dict, wanted: str) -> str | int:
    options = fld.get("options")
    if not options:  # free number/text field
        return int(wanted) if fld.get("type") == "number" and str(wanted).isdigit() else wanted
    for o in options:
        if str(wanted).lower() in (str(o["value"]).lower(), str(o["label"]).lower()):
            return _wire_value(o["value"])
    raise ValueError(f"{fld['label']} ({fld['name']}): {wanted!r} is not an option. "
                     f"Options: {', '.join(o['label'] for o in options)}")


def build_data(
    form_model: list[dict],
    base: dict,
    *,
    title: str,
    description: str,
    category: str | int,
    price: int | None = None,
    condition: str | None = None,
    trade_type: str = "sale",
    attributes: dict[str, str] | None = None,
    images: Iterable[dict] = (),
) -> tuple[dict, str]:
    """Merge the ad's fields into the draft's current data. Returns (data, category path)."""
    if trade_type not in TRADE_TYPES:
        raise ValueError(f"Unknown trade_type {trade_type!r}. Valid: {', '.join(TRADE_TYPES)}")
    if condition is not None and condition not in CONDITIONS:
        raise ValueError(f"Unknown condition {condition!r}. Valid: {', '.join(CONDITIONS)}")
    cat_id, cat_path = resolve_category(form_model, category)
    fields = category_fields(form_model, cat_id)

    # Keep the draft's own fields (address, …) but drop attributes of other categories.
    category_bound = {f["name"] for f in form_model if (f.get("dependencies") or {}).get("category")}
    data = {k: v for k, v in base.items() if k not in category_bound or k in fields}
    data.update(title=title.strip(), description=description.strip(),
                category=cat_id, trade_type=TRADE_TYPES[trade_type])
    if trade_type == "sale":
        if price is None:
            raise ValueError("A sale needs a price")
        data["price"] = {"price_amount": int(price)}
    else:
        data.pop("price", None)
    if condition is not None:
        if "condition" not in fields:
            raise ValueError(f"Category {cat_path} has no condition field")
        data["condition"] = _wire_value(CONDITIONS[condition])
    for name, wanted in (attributes or {}).items():
        if name == "condition":
            raise ValueError("Pass condition with the condition argument")
        if name not in fields:
            valid = ", ".join(f"{n} ({f['label']})" for n, f in fields.items() if n != "condition")
            raise ValueError(f"{name!r} is not a field of {cat_path}. Fields: {valid or 'none'}")
        data[name] = _option_value(fields[name], wanted)
    images = list(images)
    if images:
        data["image"] = images
    return data, cat_path


# ── the whole flow ────────────────────────────────────────────────────────────

def create_draft_ad(
    finn: FinnClient,
    session: Session,
    *,
    title: str,
    description: str,
    category: str | int,
    price: int | None = None,
    condition: str | None = None,
    trade_type: str = "sale",
    attributes: dict[str, str] | None = None,
    image_paths: Iterable[str | Path] = (),
    finn_id: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> DraftResult:
    """
    Create (or, with `finn_id`, fill in) an unpublished Torget draft.

    Everything is checked against finn.no's form before any image is uploaded,
    so a bad category or attribute fails fast. Images are uploaded in the given
    order; the first one is the ad's main picture.
    """
    say = progress or (lambda _msg: None)
    paths = check_image_paths(image_paths)  # fail before touching finn.no

    if finn_id is None:
        finn_id = create_draft(finn, session)
        say(f"Created draft {finn_id}")
    config = fetch_edit_config(finn, session, finn_id)
    if config.get("itemState") != "draft":
        raise ValueError(f"Ad {finn_id} is {config.get('itemState')!r}, not a draft; refusing to change it")
    item = config["item"]

    # Validate everything except images first.
    data, cat_path = build_data(
        config["model"], item.get("data") or {}, title=title, description=description,
        category=category, price=price, condition=condition, trade_type=trade_type,
        attributes=attributes,
    )
    # Save the text first, so finn.no can refuse it before any image is uploaded.
    answer = save_draft(finn, session, finn_id, data, item["etag"])
    say("Saved title, description and details")
    if paths:
        uploaded = []
        for n, p in enumerate(paths, 1):
            say(f"Uploading image {n}/{len(paths)}: {p.name}")
            uploaded.append(upload_image(finn, session, finn_id, p))
        data["image"] = uploaded
        answer = save_draft(finn, session, finn_id, data, answer.get("etag") or item["etag"])
        say(f"Saved {len(uploaded)} images")
    return DraftResult(
        finn_id=finn_id,
        edit_url=f"https://www.finn.no{EDIT_BASE}/{finn_id}",
        title=data["title"],
        category=cat_path,
        images=len(data.get("image") or []),
        violations=answer.get("violations") or [],
    )
