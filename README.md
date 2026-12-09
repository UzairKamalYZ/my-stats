# my-stats

A personal dashboard. Each section is a **stat module**: **Expenses**, read from the
uk-agents Expenditure Tracker's SQLite ledger, **Properties**, the listings the
uk-agents property crawler found, and **Crawler**, the crawler's own history.

- Live: `http://<this-machine>:8081` (via Caddy in `~/apps/proxy`)
- Stack: FastAPI + a single static page (no JS libraries, hand-drawn SVG charts,
  light/dark), refreshes every 60 s; on touch screens, pull down from the top to refresh.

## Tabs

One tab per stat module (`#expenses`, …), then embedded apps (`EMBEDS` in
`app/static/index.html`). Caddy serves each embed on the same origin
(`~/apps/proxy/Caddyfile`), so there are no Cloudflare Access or framing issues:

| Tab | Path | App |
|---|---|---|
| System (`#system`) | `/system/` | [sysdash](../../sysdash), native on :8087; listens on docker0 `172.17.0.1` for this (`SYSDASH_EXTRA_HOSTS` in its systemd unit) |
| Agents (chat bubble, bottom right; old `#agents` links open it) | `/agents/` | uk-agents Streamlit UI, native on :8501 (systemd user service `uk-agents`) |
| Fill & Sign | https://pdf.kamtechsolutions.eu | external: the link goes to the site (↗) |
| InvoMail | https://invo.kamtechsolutions.eu | external: the link goes to the site (↗), behind Cloudflare Access |
| FindMyCoach | https://coach.kamtechsolutions.eu | external: the link goes to the site (↗) |
| ArchLens | https://c4.kamtechsolutions.eu | external: the link goes to the site (↗) |
| My Medicine | https://med.kamtechsolutions.eu | external: the link goes to the site (↗) |

External apps (`external: true`) need only the `EMBEDS` entry. For an app on this host: a `handle_path /<name>/*` block in the Caddyfile (restart Caddy, the file is
bind-mounted) and one entry in `EMBEDS`. The app must use relative URLs to work under a prefix.

## Expenses

Reads `expenses.db` (default `~/.local/share/uk-agents/expenses/expenses.db`,
override with `EXPENSES_DB`) **read-only** and shows:

- tiles: this month, last month, 12-month total
- bar chart: spending per month for the last 12 months (empty months show as €0)
- ranked bars: where the money went this month, per place (top 9 + "Other")

Undone expenses (`deleted_at` set) are excluded, matching the tracker's own totals.

## Properties

The home page's **Properties** card (new listings this week) opens `#properties`: every
listing the uk-agents property crawler found, **newest first**, as cards with photo,
price (`/month` for rentals), city and postcode, type, bedrooms, m², and badges for
*For rent / For sale*, *New* (found in the last 48 h) and the status (*Under offer*,
*Sold*, *Rented*). A card opens the listing on its site.

Filters: **All / Rent / Buy**, free-text search (title, city, postcode, description),
city, property type, availability, bedrooms (1+ … 5+), min/max price, listed in the last
24 h / 3 / 7 / 30 days, site (shown when there's more than one), and sort (newest,
oldest, price up/down, largest). Filters are kept in the address
(`#properties?deal=rent&city=Gent`), so a filtered view can be bookmarked. On phones the
filters fold behind a **Filters** button. 48 listings load at a time ("Show more").

The data is the crawler's `seen.db` (`listings` table; default
`~/.local/share/property-crawler/seen.db`, override with `PROPERTIES_DB`), opened
**read-only**. The crawler works out rent/sale, availability, property type and postcode
for each listing; see uk-agents `property_crawler/README.md` → "What the crawler works
out for each listing" and "The listings table" (the columns this page relies on).
Listings the crawler stored before it kept details are left out until it sees them again.

`GET /api/properties` serves the page: query parameters `deal` (`rent`|`sale`), `city`,
`type`, `availability`, `site`, `q`, `min_price`, `max_price`, `min_rooms`, `min_area`,
`since_days`, `sort` (`newest`|`oldest`|`price_asc`|`price_desc`|`area_desc`), `limit`
(≤ 200) and `offset`. It returns `{ok, total, items, facets}`; `facets` lists each
filter's values with counts.

## Crawler

`#crawler`: when the uk-agents property crawler ran and what it found on each site, from
the same `seen.db` (`PROPERTIES_DB`), opened **read-only**:

- tiles: last pass (time, how long it took), listings found in it (and how many were new),
  new listings in the last 7 days, passes in the last 30 days (and how many failed)
- stacked bars: listings found per pass, one colour per site (fixed alphabetical order, so
  a site keeps its colour); ✕ marks a failed pass or site error, ! a blocked or backed-off
  site or a pass stopped early; hover/tap a bar for the per-site breakdown
- per site, last 30 days: found, new, passes, blocks and errors
- recent passes: start time, duration, status, found, new, and found per site (10 shown,
  the rest of the last 60 behind "Show earlier passes")

**Run crawler now** (top of the section) starts a pass outside the schedule. my-stats
can't start processes for uk-agents, so it writes the crawler's request file (`run-now`
next to `seen.db`, or `CRAWLER_REQUEST_FILE`) and the running crawler service starts a pass
within a second; the page then refreshes every 5 s until the pass is done. This file is the
only thing my-stats writes for the crawler. The button is disabled while a pass runs, while
a request waits, and for `CRAWLER_REQUEST_COOLDOWN_MINUTES` (15, the crawler's own setting
and default) after a pass started. A request nobody picks up within 2 minutes means the
crawler service isn't running: the page says so. `POST /api/crawler/run` needs the header
`X-Requested-With: my-stats` (the page sends it), so another site can't start the crawler;
it answers 409 when the crawler is busy or cooling down. Passes started this way are
labelled *Run now* in the table (*Manual* for `--once`).

A pass still `running` after 6 hours is shown as *Never finished* (its process died).
The tables (`crawl_runs`, `crawl_run_sites`) are described in uk-agents
`property_crawler/README.md` → "Crawl history". Until the crawler has been updated and run
once, the section says so.

## Colruyt prices

`#colruyt-crawler`: the same view for the [colruyt-intel](https://github.com/UzairKamalYZ/my-colryut)
nightly price crawler, from its database (`COLRUYT_DB`, default
`~/.local/share/colruyt-intel/colruyt.db`), opened **read-only**. colruyt-intel writes the same
`crawl_runs` / `crawl_run_sites` tables; per pass *found* = prices Colruyt returned for your
products, *new* = price or promo changes, and the site is `colruyt-<store>`.

**Run crawler now** works exactly like the property crawler's: it writes `run-now` next to the
database (or `COLRUYT_REQUEST_FILE`), the running colruyt-intel app starts a pass within a second,
and the button waits out `COLRUYT_REQUEST_COOLDOWN_MINUTES` (15, the app's own cooldown). A pass
Colruyt refuses shows as *stopped early* with the site *blocked*; the app then backs off by itself.
Every crawler section posts to `POST /api/stats/<id>/run` (same header rule; `/api/crawler/run`
still works for the property crawler).

A stat whose payload has `"view": "<name>"` is drawn by `VIEWS[name]` in
`index.html` instead of the generic tiles + charts.

## Adding a stat

1. Create `app/stats/<name>.py` with a subclass of `Stat` (see `app/stats/base.py`
   for the payload: `tiles`, `charts` of kind `bar` / `hbar`, `note`).
2. Register an instance in `REGISTRY` in `app/stats/__init__.py`.
3. Add a test in `tests/`. If the stat needs host data, read its path from an env var
   with a default under `~` (like `EXPENSES_DB`); set it in
   `deployment/my-stats.service` when the default doesn't fit.

The page renders any registered stat automatically. Raise `StatUnavailable("…")`
when the source is missing: that section shows the message, the rest still loads.

## Run

```bash
uv run uvicorn app.main:app --reload --port 8090   # local dev
uv run pytest                                       # tests
```

On the server it runs natively (no Docker) as the `my-stats` systemd user service, on
`172.17.0.1:8093` behind Caddy. The service runs `deployment/deploy.sh`, which redeploys
on every merge to `main` (tests, restart, health check, rollback): see
[deployment/README.md](deployment/README.md).

Data paths: `EXPENSES_DB` (default `~/.local/share/uk-agents/expenses/expenses.db`) and
`PROPERTIES_DB` (default `~/.local/share/property-crawler/seen.db`), both opened read-only.
