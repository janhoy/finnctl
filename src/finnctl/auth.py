"""
Session management for finn.no.

Stores a raw Cookie header value captured from the browser after login.
Cookie string is saved to ~/.finnctl/session.json (mode 0600).

Library users: call load_session() to retrieve a stored session, or construct
a Session(cookie="...") directly if you have obtained cookies by other means.
"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

SESSION_FILE = Path.home() / ".finnctl" / "session.json"

FINN_LOGIN_URL = "https://www.finn.no/auth/login"

# Lightweight endpoint that returns the logged-in user's identity for a cookie.
IDENTITY_URL = "https://www.finn.no/frontpage-layout-v2/podium-resource/header/api"


@dataclass
class Session:
    cookie: str
    email: str | None = None
    login_id: int | None = None
    spid_id: int | None = None
    # Legacy fields kept for backwards-compat when loading old Bearer-token sessions
    access_token: str = ""
    refresh_token: str | None = None
    expires_at: float = 0.0

    @property
    def is_expired(self) -> bool:
        # Cookie sessions have no predictable expiry; treat as always valid.
        return False

    def auth_header(self) -> dict[str, str]:
        """Return a headers dict suitable for use with httpx / requests."""
        return {"Cookie": self.cookie}

    @property
    def display_name(self) -> str:
        """Best human-readable identifier for this session."""
        return self.email or (f"loginId {self.login_id}" if self.login_id else "unknown")

    def to_dict(self, *, include_cookie: bool = False) -> dict:
        """Identity fields as a dict. The cookie is omitted unless asked for."""
        d = {"email": self.email, "login_id": self.login_id, "spid_id": self.spid_id}
        if include_cookie:
            d["cookie"] = self.cookie
        return d


class SessionExpiredError(RuntimeError):
    """finn.no rejected the session cookie (expired, logged out, or invalid)."""


def check_authenticated(response: httpx.Response) -> None:
    """
    Raise SessionExpiredError if finn.no answered an authenticated request by
    refusing it. finn.no does that with 401/403, or by redirecting to its login
    page, which an HTTP client that follows redirects sees as an HTML 200.
    """
    hops = [*response.history, response]
    if response.status_code in (401, 403) or any(
        r.url.path.startswith("/auth/login")
        or r.headers.get("location", "").startswith(("/auth/login", "https://www.finn.no/auth/login"))
        for r in hops
    ):
        raise SessionExpiredError(
            "Your finn.no session has expired or is invalid. Run: finnctl login --force"
        )


def check_finn_id(finn_id: str | int) -> str:
    """Return the finn ID as a string, or raise ValueError if it is not numeric.

    finn IDs are put into URL paths, so anything else must be refused.
    """
    value = str(finn_id).strip()
    if not value.isdigit():
        raise ValueError(f"Not a finn ID (must be numeric): {finn_id!r}")
    return value


def load_session() -> "Session | None":
    """Load the saved session from disk. Returns None if not found or invalid."""
    if not SESSION_FILE.exists():
        return None
    try:
        with open(SESSION_FILE) as f:
            data = json.load(f)
        if "cookie" not in data:
            # Old Bearer-token session — not usable with the current auth scheme.
            return None
        known = {k: v for k, v in data.items() if k in Session.__dataclass_fields__}
        return Session(**known)
    except Exception:
        return None


def save_session(session: "Session") -> None:
    """Persist session to disk with 0600 permissions."""
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SESSION_FILE, "w") as f:
        json.dump(asdict(session), f, indent=2)
    os.chmod(SESSION_FILE, 0o600)


def clear_session() -> None:
    """Delete the saved session file."""
    if SESSION_FILE.exists():
        SESSION_FILE.unlink()


def require_session() -> "Session":
    """Return the active session or raise RuntimeError if not logged in."""
    session = load_session()
    if session is None:
        raise RuntimeError("Not logged in. Run: finnctl login")
    return session


# ── identity ──────────────────────────────────────────────────────────────────

def fetch_identity(cookie: str) -> dict:
    """
    Return finn.no's identity record (loginId, spidId, email, …) for a cookie.

    Returns an empty dict if the cookie is not logged in or the call fails.
    """
    try:
        r = httpx.get(
            IDENTITY_URL,
            headers={"Cookie": cookie, "User-Agent": "finnctl/0.1"},
            timeout=httpx.Timeout(8.0),
            follow_redirects=False,
        )
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def validate_cookie(cookie: str) -> bool:
    """Return True if the cookie gives an authenticated response from finn.no."""
    return bool(fetch_identity(cookie).get("loginId"))


def session_from_cookie(cookie: str) -> Session:
    """Build a Session from a cookie, filling identity fields if finn.no knows them."""
    identity = fetch_identity(cookie)
    return Session(
        cookie=cookie,
        login_id=identity.get("loginId"),
        spid_id=identity.get("spidId"),
        email=identity.get("email") or identity.get("displayName"),
    )


def refresh_identity(session: Session, *, save: bool = True) -> Session:
    """
    Fill in missing identity fields (login_id, email, …) from finn.no.

    Sessions created by pasting a cookie have no identity until this runs.
    The updated session is persisted when ``save`` is true and anything changed.
    """
    if session.login_id:
        return session
    identity = fetch_identity(session.cookie)
    if identity.get("loginId"):
        session.login_id = identity.get("loginId")
        session.spid_id = identity.get("spidId")
        session.email = identity.get("email") or identity.get("displayName")
        if save:
            save_session(session)
    return session
