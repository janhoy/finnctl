# finnctl CLI

The `finnctl` command wraps the [finnctl Python library](core.md). Install it as in the [README](../README.md#install), or from a checkout:

```sh
uv sync --extra cli --extra mcp && uv run finnctl --help
```

| Command | What it does |
|---------|--------------|
| [`torget search`](#torget-search) | Search Torget (second-hand goods) |
| [`realestate search`](#realestate-search) (alias `eiendom`) | Search homes for sale |
| [`lettings search`](#lettings-search) (alias `leie`) | Search homes for rent |
| [`ad`](#ad) | Full details of any public ad |
| [`login` / `logout` / `whoami`](#login) | Manage your finn.no session |
| [`ads …`](#your-own-ads) | List, download, pause, update and republish your own ads |
| [`torget ads create`](#create-a-torget-ad) | Create a new Torget ad as an unpublished draft, with images |
| [`torget ads edit`](#change-a-torget-ads-title-text-or-price) | Change the title, description or price of your Torget ads |
| [`mcp`](mcp.md) | Run the MCP server for AI agents (`--allow-write` to allow changes) |
| [`torget ads images`](#images-of-your-torget-ads) | List, add, remove and reorder the images of your Torget ads |

## Output formats

The search commands print a table by default. Two other formats are available:

- `--plain`: one ad per line, for `grep`, `awk` and `sort`.
- `--json`: structured output, for `jq` and scripts. Available for realestate, lettings and `ad`.

All prices are in NOK.

## Locations

The `--location` option takes a county name, such as `Oslo`, `Akershus`, `Rogaland`, `Trøndelag` or `Buskerud`. It also takes a finn.no location code. The first number of a code is its depth: `0.` is a county, `1.` a municipality and `2.` a district. For example, `2.20007.20110.23007` is Buskerud › Drammen › Nedre Eiker.

To find a code, set the filter on finn.no and copy the `location=` value from the URL.

Torget also accepts city names. A name that isn't a known county is geocoded, and results are sorted by distance from that place.

## torget search

Search Torget, the second-hand marketplace for general goods.

```sh
finnctl torget search skistaver
finnctl torget search "røde stoler" --limit 10
finnctl torget search sykkel --sort price-asc --price-max 2000
finnctl torget search barnevogn --location Bergen
finnctl torget search sofa --sort distance            # nearest to you (IP-based location)
finnctl torget search lego --page 2 --plain | grep -i "star wars"
finnctl torget search '("iphone 15 pro" OR "iphone 15pro") AND ("128 gb" OR 128gb)' \
    --condition-only good --seller private --json   # only "Pent brukt", private sellers
finnctl torget search sykkel --condition good --price-max 3000   # good or better
finnctl torget search barnesykkel --type free --location Bergen
```

The query goes to finn.no's search engine as is, so it understands `"quoted phrases"`, `(parentheses)` and `AND` / `OR` / `NOT` in upper case. Sellers spell things differently ("128 gb", "128GB", "15pro"), so `OR` the variants together. Be careful with `NOT`: it also matches an ad's structured fields. An iPhone ad whose model field is "iPhone 15/Plus/Pro/Max" disappears with `NOT max`, even when it is a plain 15 Pro.

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--price-min` | | | Minimum price |
| `--price-max` | | | Maximum price |
| `--location` | `-l` | | County, city or location code |
| `--condition` | `-c` | | Minimum condition: this one or better. Best first: `new`, `like-new`, `good` (Pent brukt), `used` (Godt brukt), `needs-repair`. `good` also finds like-new and new. |
| `--condition-only` | | | Exactly this condition, e.g. `good` for Pent brukt only. Repeat for several. |
| `--seller` | | | `private` or `dealer` |
| `--type` | | `offered` | `offered` (for sale or given away), `sale`, `free` (Gis bort), `wanted` (Ønskes kjøpt: people who want to buy) or `all` |
| `--sort` | `-s` | `newest` | `newest`, `oldest`, `relevance`, `price-asc`, `price-desc`, `distance` |
| `--limit` | `-n` | 20 | Number of results to show |
| `--page` | `-p` | 1 | Page number |
| `--plain` | | | One ad per line: `price  location  title` |
| `--json` | | | The result as JSON, with each ad's `seller`, `published` and `sold` |

A price of `Gratis` means the item is given away.

The defaults follow what a search for a thing usually means. `--condition good` finds items in good condition *or better*, and other filters such as `--price-max` keep new ones out of reach if they're too dear. Use `--condition-only` for exactly one condition, for example to compare prices with an item in that condition. "Ønskes kjøpt" ads, from people who want to buy, are left out unless you ask for them with `--type wanted` or `--type all`.

## realestate search

Search *Bolig til salgs* (homes for sale). The command also works as `finnctl eiendom search`.

```sh
finnctl realestate search --type leilighet --ownership selveier --bedrooms-min 2 --location Oslo --price-max 6000000
finnctl realestate search enebolig --bedrooms-min 3 --location 2.20007.20110.23007
finnctl realestate search --type leilighet --type rekkehus --location Oslo --sort price-asc
finnctl eiendom search hytte --price-min 2000000 --plain
```

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `QUERY` | | | Optional keywords, e.g. `peis` |
| `--price-min` / `--price-max` | | | Asking price range |
| `--type` | `-t` | | Property type (repeatable) |
| `--ownership` | `-o` | | Ownership form (repeatable) |
| `--bedrooms-min` | `-b` | | At least this many bedrooms: 3 means 3+, as on finn.no, which has no maximum or exact count and caps the filter at 5+ |
| `--area-min` | | | Minimum living area (m²) |
| `--location` | `-l` | | County or location code |
| `--sort` | `-s` | `newest` | `newest`, `oldest`, `price-asc`, `price-desc`, `area-asc`, `area-desc` |
| `--limit` | `-n` | 20 | Number of results to show |
| `--page` | `-p` | 1 | Page number |
| `--json` / `--plain` | | | Output format |

- **Property types:** `leilighet`, `enebolig` (alias `hus`), `tomannsbolig`, `rekkehus`, `garasje`.
- **Ownership forms:** `selveier` (alias `eier`), `borettslag` (alias `andel`), `aksje`, `obligasjon`.

Results include new-development projects, as on finn.no. For those, the price and area shown are the lowest ("from") values.

Each ad in the JSON output has `id`, `title`, `url`, `price` (asking price), `total_price` (including fees and collective debt), `location`, `area_m2`, `bedrooms`, `property_type`, `ownership` and `image_url`. The output also includes `total`, `page` and `last_page`:

```sh
# The 5 cheapest 3-bedroom flats in Oslo, as "price  url"
finnctl realestate search -t leilighet -b 3 -l Oslo -s price-asc -n 5 --json \
  | jq -r '.ads[] | "\(.price)\t\(.url)"'
```

## lettings search

Search *Bolig til leie* (homes for rent). The command also works as `finnctl leie search`. It has the same options as `realestate search`, except `--ownership`. Prices are the **monthly rent**.

```sh
finnctl lettings search --type leilighet --bedrooms-min 2 --location Oslo --price-max 25000
finnctl lettings search --type hybel --location Oslo --sort price-asc
finnctl leie search hage --type enebolig --location Bergen --json
```

- **Property types:** `leilighet`, `enebolig` (alias `hus`), `tomannsbolig`, `rekkehus`, `hybel` (bedsit/studio), `bofellesskap` (room in a shared flat), `hytte`, `garasje`, `andre`.
- **Sort values:** `newest`, `price-asc`, `price-desc`, `area-asc`, `area-desc`, `relevance`.

Each ad in the JSON output has `id`, `title`, `url`, `rent`, `location`, `area_m2`, `bedrooms`, `property_type` and `image_url`.

## ad

Show the full details of any public ad by its *finnkode*, the number in the ad's URL. It works across marketplaces. Torget and real estate ads (homes for sale, rentals, development projects) give the richest data. Other marketplaces, such as cars and boats, give the basics: title, price, description and images.

```sh
finnctl ad 123456780
finnctl ad 477489967 --json | jq '.key_info'
finnctl ad 482706095 --json | jq '{price, total: .key_info.total_price, monthly: .key_info.shared_cost_monthly}'
```

Example output:

```
Lys og romslig 3-roms med balkong
Eksempelgata 1, 0450 Oslo
https://www.finn.no/realestate/lettings/ad.html?finnkode=123456780

Månedsleie: 32 000 kr

  Boligtype: Leilighet
  Soverom: 2
  BRA (m²): 73
  Depositum: 20 000 kr
  Leie fra: 2027-02-08
  Leie til: 2027-07-31
  …
Fasiliteter: Balkong/Terrasse, Barnevennlig, …
Visning: etter avtale/by appointment

Beskrivelse
…
```

The JSON output is the library's `Listing`; its fields are described in [core.md](core.md#ad-details).

## Login

Seeing or changing your own ads needs a finn.no session.

```sh
finnctl login          # reads finn.no cookies from your default browser
finnctl login --force  # re-authenticate even if a session exists
finnctl whoami
finnctl logout
```

`login` first looks for a logged-in finn.no session in your default browser, then in Firefox. If it finds none, it opens finn.no and asks you to paste your cookie header. Browser DevTools → Network → any finn.no request → Request Headers → `cookie`.

The session is stored in `~/.finnctl/session.json` with mode `0600`. The MCP server uses the same file.

## Your own ads

All of these need [`finnctl login`](#login).

```sh
finnctl ads list                          # active ads
finnctl ads list --state all -m torget    # all states, Torget only
finnctl ads list --state expired
```

`--state` takes `active`, `all`, `rejected`, `expired` or `done`. The Norwegian names also work: `aktiv`, `alle`, `avvist`, `utløpt`, `ferdig`.

### Download, edit, and push back

`ads get` saves an ad and its images to `~/.finnctl/cache/<finn-id or name>/`. You can edit `ad.json` there and push it back:

```sh
finnctl ads get 123456789 --name staver   # cache as "staver"
$EDITOR ~/.finnctl/cache/staver/ad.json   # change title, description, …
finnctl ads put staver --price 350        # upload; optionally change the price
```

`put` replaces the live ad's content and leaves it as a **draft**. Open the printed edit URL to review and publish. To change a published Torget ad in place, use [`torget ads edit`](#change-a-torget-ads-title-text-or-price) instead.

### Pause and republish

```sh
finnctl ads pause staver                  # hide from search (not deleted)
finnctl ads republish 123456789           # re-list so it shows up as new
finnctl ads republish staver --price 300  # re-list with a new price
```

`republish` depends on the ad's state:

- **Expired:** no upload is needed. Open the printed edit URL and publish. With `--price`, the ad is re-uploaded with the new price.
- **Active:** the ad is paused, downloaded to the cache, and re-uploaded as a draft. The description gets a trailing `.` so finn.no's duplicate detection doesn't block it. Open the edit URL to publish.

### Create a Torget ad

`torget ads create` makes a new Torget ad as a **draft**, with images. Nothing is published: open the printed edit URL to check the ad, choose shipping, and publish.

```sh
finnctl torget ads create \
    --title "iPhone 15 Pro 128 GB naturlig titan" \
    --category Mobiltelefoner --price 5300 --condition good \
    -a mobile_brand=Apple -a "mobile_model=iPhone 15" -a "mobile_memory_size=128 GB" \
    --description-file annonse.txt \
    -i eske.jpg -i bakside.jpg -i forside.jpg
```

| Option | Short | Description |
|--------|-------|-------------|
| `--title` | `-t` | Headline (required) |
| `--category` | `-c` | Category label (`Mobiltelefoner`), path (`Telefoner og tilbehør > Mobiltelefoner`) or id (required). An unknown or ambiguous name lists the close matches. |
| `--description` / `--description-file` | `-d` / `-f` | The ad text, or a file with it (`-` reads stdin) |
| `--price` | `-p` | Price in NOK; required for a sale |
| `--condition` | | `new`, `like-new`, `good` (Pent brukt), `used` (Godt brukt), `needs-repair` |
| `--type` | | `sale` (default), `free` (Gis bort) or `wanted` (Ønskes kjøpt) |
| `--attr` | `-a` | The category's own fields as `name=value`, e.g. `mobile_brand=Apple`. A wrong name or value lists the valid ones. Repeat for several. |
| `--image` | `-i` | Image file (jpg, png, heic, webp). Repeat for several; the first is the main picture. |
| `--draft` | | Fill in an existing draft instead of creating a new one, e.g. to retry |
| `--json` | | Print the result as JSON |

Everything is checked, and the text saved, before any image is uploaded.

### Change a Torget ad's title, text or price

`torget ads edit` changes the title, description and/or price of one of your Torget ads in one save. Only the fields you give change; images, category and condition stay as they are.

```sh
finnctl torget ads edit 123456789 --price 100 --live                 # lower the price of a published ad
finnctl torget ads edit 123456789 -t "Ny tittel" -f tekst.txt --live
finnctl torget ads edit 123456789 --price 250                        # a draft: saved, not published
```

| Option | Short | Description |
|---|---|---|
| `--title` | `-t` | New title |
| `--description` | `-d` | New description |
| `--description-file` | `-f` | Read the new description from a file (`-` for stdin) |
| `--price` | `-p` | New price in NOK |
| `--live` | | Allow changing a published ad. The change is visible at once |
| `--json` | | Output the result, with each change as from/to, as JSON |

A draft (new or expired ad) is saved without publishing. A published ad is saved the way finn.no's "Lagre endringer" button does it, so the change is live at once; that needs `--live`, and finn.no validates the change first. Giving a field its current value changes nothing.

### Images of your Torget ads

`torget ads images` lists an ad's images, or adds, removes and reorders them in one save. Positions start at 1; image 1 is the main picture. Added images get the next positions after the current ones, so `--remove` and `--order` can refer to them.

```sh
finnctl torget ads images 123456789                          # list, with positions
finnctl torget ads images 123456789 --order 3                # make image 3 the main picture
finnctl torget ads images 123456789 --order 4,1              # 4 first, then 1, then the rest
finnctl torget ads images 123456789 --remove 9,11            # delete images 9 and 11
finnctl torget ads images 123456789 --add ny.jpg --order 12  # add one and put it first
```

A draft, which includes an expired ad, is saved without publishing. A **published** ad needs `--live`, because finn.no's editor can only change a published ad by saving the change to it ("Lagre endringer"): the change is visible at once. Without `--live` the command refuses and changes nothing.

### The cache

```sh
finnctl ads cache list
finnctl ads cache delete staver -y
```
