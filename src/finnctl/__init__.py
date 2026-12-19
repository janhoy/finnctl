"""
finnctl — finn.no client library and CLI tool.

Library usage::

    from finnctl import FinnClient, TorgetClient, MyItemsClient
    from finnctl import Session, load_session, save_session, clear_session, require_session

    # Search without authentication
    with FinnClient() as finn:
        results = TorgetClient(finn).search("sykkel", sort="newest")
        for ad in results.ads:
            print(ad.title, ad.price)

    # Full details of any public ad, by finnkode
    from finnctl import get_listing
    with FinnClient() as finn:
        listing = get_listing(finn, "123456789")
        print(listing.title, listing.price, listing.key_info)

    # Access user's own ads (requires a saved session)
    from finnctl import require_session
    session = require_session()
    with FinnClient() as finn:
        ads = MyItemsClient(finn, session).fetch_all()

The MCP server for AI agents lives in finnctl.mcp_server (``finnctl-mcp``).
"""

from .auth import (
    Session,
    clear_session,
    fetch_identity,
    load_session,
    refresh_identity,
    require_session,
    save_session,
    session_from_cookie,
    validate_cookie,
)
from .client import Coordinates, FinnClient, SearchAd, SearchResult, StructuredDataError
from .marketplaces.ad_cache import AdCache, CachedAd
from .marketplaces.ad_create import DraftResult, create_draft_ad
from .marketplaces.ad_edit import AdEdit, edit_ad
from .marketplaces.ad_get import fetch_ad_payload, image_uris
from .marketplaces.ad_images import AdImage, AdImages, edit_ad_images, list_ad_images
from .marketplaces.ad_put import pause_ad, push_ad
from .marketplaces.ad_republish import RepublishResult, republish_ad
from .marketplaces.lettings import LettingsClient, RentalAd, RentalSearchResult
from .marketplaces.listing import Listing, ListingNotFoundError, get_listing
from .marketplaces.my_items import MyAd, MyAdsResult, MyItemsClient, fetch_ad_state
from .marketplaces.realestate import HomeAd, HomeSearchResult, RealestateClient
from .marketplaces.torget import TorgetClient

__all__ = [
    "FinnClient",
    "TorgetClient",
    "RealestateClient",
    "HomeAd",
    "HomeSearchResult",
    "LettingsClient",
    "RentalAd",
    "RentalSearchResult",
    "MyItemsClient",
    "MyAd",
    "MyAdsResult",
    "Listing",
    "ListingNotFoundError",
    "get_listing",
    "republish_ad",
    "RepublishResult",
    "create_draft_ad",
    "DraftResult",
    "edit_ad",
    "AdEdit",
    "list_ad_images",
    "edit_ad_images",
    "AdImages",
    "AdImage",
    "StructuredDataError",
    "AdCache",
    "CachedAd",
    "fetch_ad_payload",
    "image_uris",
    "push_ad",
    "pause_ad",
    "fetch_ad_state",
    "SearchAd",
    "SearchResult",
    "Coordinates",
    "Session",
    "load_session",
    "save_session",
    "clear_session",
    "require_session",
    "fetch_identity",
    "validate_cookie",
    "session_from_cookie",
    "refresh_identity",
]
