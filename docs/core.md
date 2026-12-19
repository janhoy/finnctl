# finnctl core library

`finnctl` is a pure-Python library for finn.no. The [CLI](cli.md) and the [MCP server](mcp.md) are thin adapters around it. Everything they can do, you can do from Python.

```
┌──────────────┐  ┌──────────────────┐
│ finnctl CLI  │  │ finnctl-mcp      │   adapters: argument parsing, output, errors
│ (typer/rich) │  │ (MCP SDK, stdio) │
└──────┬───────┘  └────────┬─────────┘
       └─────────┬─────────┘
          ┌──────▼──────┐
          │   finnctl   │   core: HTTP, parsing, dataclasses
          └─────────────┘
```

The core depends only on `httpx` and `beautifulsoup4`.

```sh
uv add 'finnctl @ git+https://github.com/janhoy/finnctl'
```

## Python API

### FinnClient

`FinnClient` owns the HTTP connection to finn.no. The marketplace clients use it, and one instance can be shared between them. Use it as a context manager so the connection pool is closed:

```python
from finnctl import FinnClient

with FinnClient(timeout=15.0) as finn:
    ...
```

### Search

Each marketplace has a client with a `search()` method. It returns a result object with `ads`, `total` (exact number of matches), `page`, and `last_page`. `last_page` is `None` if finnctl had to fall back to HTML parsing. Every result and ad has `to_dict()`.

```python
from finnctl import FinnClient, LettingsClient, RealestateClient, TorgetClient

with FinnClient() as finn:
    # Torget (second-hand goods)
    bikes = TorgetClient(finn).search("barnesykkel", sort="price-asc", price_max=1000, location="Bergen")
    for ad in bikes.ads:
        print(ad.price, ad.location, ad.title, ad.url)

    # Homes for sale
    homes = RealestateClient(finn).search(
        property_types=["leilighet"], ownership_types=["selveier"],
        bedrooms_min=2, price_max=6_000_000, location="Oslo", sort="price-asc",
    )
    print(f"{homes.total} matches, {homes.last_page} pages")

    # Homes for rent (price filters are the monthly rent)
    rentals = LettingsClient(finn).search(
        "balkong", property_types=["leilighet", "rekkehus"], bedrooms_min=2,
        price_max=25_000, location="2.20007.20110.23007", page=2,
    )
```

| Client | Arguments (all keyword-only except `query`) | Ad type |
|--------|---------------------------------------------|---------|
| `TorgetClient` | `query`, `page`, `sort`, `price_min`, `price_max`, `location`, `coords`, `condition`, `condition_only`, `seller`, `trade_type` | `SearchAd`: `id`, `title`, `url`, `price`, `currency`, `location`, `trade_type`, `seller`, `published`, `sold`, `image_url`, `condition` |
| `RealestateClient` | `query`, `page`, `sort`, `price_min`, `price_max`, `property_types`, `ownership_types`, `bedrooms_min`, `area_min`, `location` | `HomeAd`: `id`, `title`, `url`, `price`, `total_price`, `currency`, `location`, `area_m2`, `bedrooms`, `property_type`, `ownership`, `image_url` |
| `LettingsClient` | same as `RealestateClient`, without `ownership_types` | `RentalAd`: `id`, `title`, `url`, `rent`, `currency`, `location`, `area_m2`, `bedrooms`, `property_type`, `image_url` |

Valid sort keys, property types and ownership forms are the keys of `SORT_MAP`, `PROPERTY_TYPES` and `OWNERSHIP_TYPES` in each marketplace module (`finnctl.marketplaces.torget`, `.realestate`, `.lettings`). Raw finn.no values also pass through: a numeric `property_type` code, or a sort value such as `PRICE_ASC`. An unknown friendly name raises `ValueError`.

Torget's filters, all checked (unknown values raise `ValueError`):

- `condition` is a minimum: one of `CONDITION_FILTER`'s keys, best first `new`, `like-new`, `good`, `used`, `needs-repair`. `condition="good"` finds good, like-new and new items. `conditions_at_least("good")` gives that list.
- `condition_only` is a list of exactly the conditions to find, e.g. `["good"]`. Give `condition` or `condition_only`, not both.
- `seller`: `private` or `dealer` (`SELLER_FILTER`).
- `trade_type`: a `SEARCH_TRADE_TYPES` key. The default, `offered`, finds ads selling or giving away; `sale`, `free`, `wanted` (Ønskes kjøpt) and `all` are the others.

The homes and lettings `bedrooms_min` is a minimum too, like finn.no's own "3+" filter, which has no maximum and stops at 5+.
 The Torget `query` is passed to finn.no's search engine as is: it accepts `"phrases"`, parentheses and `AND` / `OR` / `NOT`. `NOT` also matches structured fields, such as a phone's model field "iPhone 15/Plus/Pro/Max".

Value conventions:

- `price` / `rent` of `None` means finn.no shows no price, e.g. a "coming for sale" listing.
- On Torget, `price == 0` means the item is given away. `Ønskes kjøpt` ads, from someone *wanting to buy*, only come with `trade_type="wanted"` or `"all"`. `condition` is only filled in when results came from the HTML fallback; filter on it with the `condition` or `condition_only` argument instead. `seller` (`private`/`dealer`), `published` (ISO 8601, UTC) and `sold` come from the JSON API only. Sold ads stay in the results for a while, so leave them out of price comparisons of what is for sale, or use them as a hint of what things sell for.
- For new-development projects, `price`, `total_price`, `area_m2` and `bedrooms` are the lowest ("from") values.

#### Locations

`location` takes a county name or a finn.no location code. The first number of a code is its depth: `0.` county, `1.` municipality, `2.` district. For example, `2.20007.20110.23007` is Buskerud › Drammen › Nedre Eiker. County names are mapped in `finnctl.client.LOCATION_CODES`, and `finnctl.marketplaces.realestate.resolve_location_code()` resolves either form.

On Torget, a place name that isn't a known county is geocoded with OpenStreetMap Nominatim, and the search switches to distance sort from there. Pass `coords=Coordinates(lat, lon)` to sort by distance from a point yourself. `FinnClient.get_ip_location()` gives the machine's approximate location.

### Ad details

`get_listing()` returns everything finn.no shows about a public ad. It works for any marketplace; the richest data comes from Torget and real estate.

```python
from finnctl import FinnClient, ListingNotFoundError, get_listing

with FinnClient() as finn:
    try:
        listing = get_listing(finn, "482706095")
    except ListingNotFoundError:
        ...

print(listing.marketplace, listing.title)            # realestate  Gjennomgående og lys 4R …
print(listing.price_label, listing.price)            # Prisantydning  3990000
print(listing.key_info["total_price"], listing.key_info["shared_cost_monthly"])
print(listing.facilities, listing.viewings)
```

`Listing` fields:

| Field | Description |
|-------|-------------|
| `id`, `url`, `title` | The finnkode, the ad's canonical URL, and its title |
| `marketplace` | `torget`, `realestate`, `lettings`, `realestate-project`, `realestate-planned`, `mobility`, … |
| `price`, `price_label`, `currency` | The headline price and what it means: `Pris`, `Prisantydning` or `Månedsleie` (monthly rent). Both are `None` when there is no price. |
| `description` | The main ad text, as plain text |
| `sections` | Extra text chapters by heading, e.g. `Beliggenhet`, `Parkering` |
| `address`, `area_name`, `latitude`, `longitude` | Location |
| `key_info` | Facts under stable snake_case keys (see below) |
| `facilities` | e.g. `["Balkong/Terrasse", "Heis"]` |
| `viewings` | e.g. `["2026-12-20 12:00–13:00"]` |
| `images` | Full-size image URLs |
| `status` | e.g. `Solgt` or `Utleid` once sold or let; otherwise `None` |
| `updated` | Last edit, ISO-8601 |
| `source` | `structured` or `html` (see [below](#how-finnctl-talks-to-finnno)) |

`key_info` only contains facts the ad actually has:

- **Real estate:** `property_type`, `ownership`, `bedrooms`, `rooms`, `floor`, `construction_year`, `primary_area_m2`, `usable_area_m2`, `internal_usable_area_m2`, `external_usable_area_m2`, `open_area_m2`, `plot_area_m2`, `plot_owned`, `energy_label`, `total_price`, `shared_cost_monthly`, `collective_debt`, `tax_value`, `sales_costs`, `housing_cooperative`.
- **Rentals:** additionally `deposit`, `rent_includes`, `rental_period_from`, `rental_period_to`, `furnishing`, `animals_allowed`.
- **Development projects:** `project_name`, `project_phase`, `project_development_start`, `project_sale_start`, `project_completion`.
- **Torget:** `category` (a path such as `Sport og friluftsliv > Sykkelsport > Sykler`), `ad_type`, and the category's own attributes by finn.no id, e.g. `condition`, `bike_wheel_size`, `brand`.
- **Other marketplaces:** whatever the page's schema.org data has, e.g. `brand` and `model`.

### Session and identity

Ads you own need a logged-in session: a finn.no `Cookie` header. The CLI's `finnctl login` captures it from your browser, but the library only stores and uses it.

```python
from finnctl import Session, load_session, require_session, save_session, session_from_cookie

session = load_session()            # from ~/.finnctl/session.json, or None
session = require_session()         # same, but raises RuntimeError if not logged in

# Bring your own cookie:
session = session_from_cookie("…")  # also looks up email / login id from finn.no
save_session(session)               # written with mode 0600
```

Other helpers: `validate_cookie(cookie) -> bool`, `fetch_identity(cookie) -> dict`, `refresh_identity(session)` (fills in a missing email or login id), `clear_session()`, and `Session.display_name`. `Session.to_dict()` leaves the cookie out unless you pass `include_cookie=True`.

### Your own ads

```python
from finnctl import FinnClient, MyItemsClient, require_session

session = require_session()
with FinnClient() as finn:
    mine = MyItemsClient(finn, session).fetch_all(state="all", marketplace="torget")
    for ad in mine.ads:          # MyAd: finn_id, title, url, marketplace, status, price, image_url, updated
        print(ad.finn_id, ad.status, ad.title)
    print(mine.facets)           # counts per state, e.g. {"ACTIVE": 7, "EXPIRED": 3, …}
```

`state` takes `active`, `all`, `rejected`, `expired` or `done`, or the Norwegian names; see `my_items.STATE_MAP`. `fetch_ad_state(finn, session, finn_id)` returns one ad's raw state, such as `ACTIVE` or `EXPIRED`.

#### Download, change and upload

```python
from finnctl import AdCache, fetch_ad_payload, image_uris, pause_ad, push_ad

with FinnClient() as finn:
    payload = fetch_ad_payload(finn, session, "123456789")   # the editor's JSON for the ad
    AdCache.save("123456789", payload, image_uris(payload), name="staver")

    payload = AdCache.load_ad("staver")
    payload["data"]["title"] = "Alpinstaver 95 og 100 cm"
    edit_url = push_ad(finn, session, AdCache.finn_id_of("staver"), payload, price=350)
    # The ad is now a draft: open edit_url to publish.

    pause_ad(finn, session, AdCache.resolve_finn_id("staver"))
```

`AdCache` stores ads in `~/.finnctl/cache/<name>/`, as `meta.json`, `ad.json` and `images/`. A cache name must be a single folder name (letters, digits, `_`, `-`, `.`, not starting with `.`); anything else raises `ValueError`. Functions that put a finn ID into a URL (`pause_ad`, `push_ad`, `fetch_ad_payload`, `fetch_ad_state`) also raise `ValueError` unless the ID is numeric. Methods:

- `list()` returns `CachedAd` objects.
- `find(id_or_name)` returns the folder.
- `load_ad(id_or_name)` returns the payload.
- `finn_id_of(name)` raises if the name isn't cached.
- `resolve_finn_id(id_or_name)` returns the input unchanged if it isn't cached.
- `delete(id_or_name)` removes the cached ad.

#### Republish

`republish_ad()` runs the whole re-listing flow and returns a `RepublishResult`:

```python
from finnctl import republish_ad

with FinnClient() as finn:
    result = republish_ad(finn, session, "staver", price=300, progress=print)

print(result.action, result.paused, result.edit_url)   # "reuploaded" True https://www.finn.no/recommerce/create/…
```

- **Expired ad:** nothing is uploaded unless a price is given (`action="opened"`).
- **Active ad:** the ad is paused, re-fetched, cached and pushed back with a tiny description change, so duplicate detection doesn't block it (`action="reuploaded"`).
- **Any other state:** raises `ValueError`.

In every case the ad ends as a draft, and the user publishes it from `edit_url`.

#### Create a new Torget ad

`create_draft_ad()` creates a new, unpublished Torget draft with images, and returns a `DraftResult` (`finn_id`, `edit_url`, `title`, `category`, `images`, `violations`):

```python
from finnctl import create_draft_ad

with FinnClient() as finn:
    draft = create_draft_ad(
        finn, session,
        title="Barnesykkel 20 tommer",
        description="Lite brukt. Nye dekk i fjor.",
        category="Barnesykkel",                # label, path or numeric id
        price=800,
        condition="good",                      # new, like-new, good, used, needs-repair
        attributes={"childrens_bike_wheel_size": "20\""},  # the category's own fields
        image_paths=["~/Bilder/sykkel1.jpg", "~/Bilder/sykkel2.jpg"],
        progress=print,
    )
print(draft.edit_url, draft.violations)
```

- The category and its fields come from finn.no's own form, read from the new draft's edit page. Attributes take an option's label or value, and a wrong field or option raises `ValueError` listing the valid ones.
- Nothing is uploaded until the title, description and fields have been saved, so a refusal costs no uploads. Images are uploaded in order; the first is the main picture.
- It never publishes. The user opens `edit_url` to choose shipping and publish.
- `finn_id=` fills in an existing draft instead of creating one, for example to retry. It refuses an ad that isn't a draft.
- `fetch_edit_config(finn, session, finn_id)` returns the edit page's whole config, including `model`, the form with every category and field.

#### Title, text and price of your ads

```python
from finnctl import edit_ad

with FinnClient() as finn:
    result = edit_ad(finn, session, "123456789", price=100, title="Ny tittel", live=True)
    result.changes   # {"price": {"from": 150, "to": 100}, "title": {"from": "…", "to": "Ny tittel"}}
```

`title`, `description` and `price` left as `None` are kept, and so is everything else in the ad. A value equal to the current one is no change, and with no changes nothing is saved. Drafts and published ads are saved as for images, below: a published ad needs `live=True`, is validated first, and the change is live at once. A price on an ad that is not for sale, or an empty title or description, raises `ValueError`.

#### Images of your ads

```python
from finnctl import edit_ad_images, list_ad_images

with FinnClient() as finn:
    imgs = list_ad_images(finn, session, "123456789")      # AdImages: state, images (position, uri, url, …)
    edit_ad_images(finn, session, "123456789",
                   add=["~/Bilder/ny.jpg"],                 # becomes position len(images) + 1
                   remove=[9], order=[len(imgs.images) + 1], live=True)
```

`order` lists positions to put first; the rest keep their order. `remove` and `order` refer to the current images followed by the added ones. Bad positions or files raise `ValueError` / `FileNotFoundError` before anything is uploaded.

The ad's state decides how it is saved. A draft (`state == "draft"`, which includes expired ads) is saved with `commit: false`, and nothing is published. A published ad (`state == "edit"`) can only be changed the way finn.no's editor does it, with `commit: true` ("Lagre endringer"), which changes the live ad at once. So it needs `live=True`, is checked with finn.no's validate endpoint before any upload, and a refused change raises `ValueError`.

### Errors and logging

| Exception | When |
|-----------|------|
| `ValueError` | Invalid input: an unknown property type or sort key, a non-numeric finnkode, an ad state that can't be republished |
| `ListingNotFoundError` (a `LookupError`) | `get_listing()` for a finnkode that doesn't exist |
| `FileNotFoundError` | A cached ad that isn't there |
| `RuntimeError` | `require_session()` with no saved session |
| `SessionExpiredError` (a `RuntimeError`) | finn.no rejected the session: it answered 401/403 or redirected to its login page. Run `finnctl login --force`. |
| `httpx.HTTPStatusError` / `httpx.HTTPError` | Other finn.no errors and network problems |
| `StructuredDataError` | A structured finn.no source gave unexpected data. Search and `get_listing()` handle this themselves by falling back to HTML; you only see it if you call `FinnClient.get_json()` or `get_route_data()` directly. |

finnctl logs on the `finnctl` logger and never prints. Fallbacks are logged at `WARNING`.

## How finnctl talks to finn.no

finn.no has no public API. finnctl uses the same requests finn.no's own web pages make, and prefers structured data (JSON) over parsing HTML. Each feature has a fallback, so a change on finn.no's side degrades results instead of breaking them.

All requests go to `https://www.finn.no` with a desktop browser `User-Agent` and `Accept-Language: nb-NO`.

### Data sources

| Feature | Primary source | Fallback |
|---------|----------------|----------|
| Torget search | `GET /recommerce/forsale/search/api/search/SEARCH_ID_BAP_COMMON?q=…` (plain JSON) | schema.org JSON-LD in `/recommerce/forsale/search` |
| Homes / rentals search | `GET /realestate/{homes,lettings}/search.html.data?…` (route data) | `<article class="sf-search-ad">` cards in the HTML page |
| Ad details: which marketplace? | `GET /<finnkode>` without following redirects; the `Location` header names the ad page | |
| Ad details: real estate | `GET /realestate/<vertical>/ad.html.data?finnkode=…` (route data) | JSON-LD / OpenGraph tags |
| Ad details: Torget | The ad model in `window.__staticRouterHydrationData` on the item page | JSON-LD / OpenGraph tags |
| Ad details: other marketplaces | JSON-LD / OpenGraph tags | |

The search endpoints take the same query parameters as finn.no's search pages: `q`, `sort`, `page`, `location`, `price_from`, `price_to`, `property_type`, `ownership_type`, `min_bedrooms`, `area_from`, `lat`, `lon`. The friendly names in the Python API are mapped to these.

### The search service response

Both search sources return the response of finn.no's search service:

```json
{
  "docs": [ { "ad_id": 482706095, "heading": "…", "canonical_url": "…",
              "price_suggestion": {"amount": 3990000}, "number_of_bedrooms": 3,
              "area_range": {"size_from": 96}, "coordinates": {"lat": 59.96, "lon": 10.92}, … } ],
  "filters": [ … every facet and its valid values … ],
  "metadata": { "result_size": {"match_count": 1282}, "paging": {"current": 1, "last": 14}, … }
}
```

`finnctl.marketplaces.search_docs` turns docs into the search dataclasses. Fields differ between ad types: projects have `price_range_suggestion` instead of `price_suggestion`, for example. Amounts of `0` mean "not set", except on Torget.

### Route data (`.data`) and turbo-stream

finn.no's real estate pages are [React Router](https://reactrouter.com) apps. Every page URL also answers at `<path>.data`, e.g. `/realestate/homes/ad.html.data?finnkode=…`, with the data the page's route loaders produced. The response (`content-type: text/x-script`) is encoded in React Router's *turbo-stream* format: a flat JSON array where values refer to each other by index.

```
[{"_1":2},"routes/realestate/item/homes-ad",{"_3":4},"data",{"_5":6},"adId",482706095]
 → {"routes/realestate/item/homes-ad": {"data": {"adId": 482706095}}}
```

`finnctl.turbo_stream.decode()` decodes it, and `FinnClient.get_route_data(path, params)` returns `{route_id: loader_data}`. For an ad page, the loader data's `objectData.ad` is finn.no's ad model. It carries a `meta.schemaName` such as `realestate-home`, `realestate-letting` or `realestate-project`, and a `schemaVersion`. `get_listing()` maps that model to `Listing`.

To inspect any page's route data while developing:

```python
from finnctl import FinnClient
with FinnClient() as finn:
    data = finn.get_route_data("/realestate/lettings/search.html", {"location": "0.20061"})
    print(list(data))   # ['root', 'routes/realestate/search/layout', 'routes/realestate/search/search']
```

### Your own ads

These endpoints need the session cookie:

| Operation | Request |
|-----------|---------|
| Identity (login id, email) | `GET /frontpage-layout-v2/podium-resource/header/api` |
| List your ads | `GET /my-items/api/summary?limit=50&offset=…&facet=ACTIVE` (paged) |
| One ad's state | `GET /my-items/api/single?adId=…` |
| Editable ad payload | Base64 JSON in the `data-config` attribute of the editor page, `GET /recommerce/create/<id>`: the ad (`item`), its state and the form `model` |
| Update an ad | `PUT /recommerce/create/api/item/<id>` with the payload and an `E-Tag` header |
| New Torget draft | `POST /create-item/start/podium-resource/ad-insertion-frontpage-private-podlet/api/create` with `adType=recommerce`; the redirect names the new finn ID |
| Upload an image | `POST /recommerce/create/api/image/<id>?type=…&size=…`, multipart field `image`; answers with the image's path, width and height |
| Save a draft | `PUT /recommerce/create/api/item/<id>` with `{"commit": false, "data": …, "itemState": "draft"}`. Numeric option values must be numbers; `commit: true` would publish. A 409 answer means saved, with `violations` listing what is missing. |
| Save a published ad | The same `PUT` with `commit: true`: the editor never saves a published ad (`itemState` `edit`) without committing. A 409 answer means refused. |
| Validate | `PUT /recommerce/create/api/item/<id>/validate` with the bare `data`; answers with `violations` and saves nothing |
| Delete an ad | `DELETE /my-items/api/action/items/<id>` with the `CSRF-Token` |
| Pause an ad | `PUT /my-items/api/action/items/<id>/pause` with a `CSRF-Token` read from `window.MYADS_STATE` on `/my-items` |

### Other services

- **OpenStreetMap Nominatim:** geocoding Torget place names that aren't counties.
- **ipapi.co:** approximate location for distance sort when no location is given (CLI and MCP only).
- **images.finncdn.no:** downloading images into the ad cache.

### Stability

All of this is internal to finn.no and can change without notice. When a structured source fails, finnctl logs a warning on the `finnctl` logger and uses the fallback. `Listing.source` and the `last_page` field (`None` after a fallback) show which path was used.

The tests run fully offline. They use synthetic data in the shape of finn.no's responses, plus a small turbo-stream encoder in `tests/conftest.py`. When finn.no changes a format, update the parser and add a test with the new shape.
