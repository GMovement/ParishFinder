# Parish Finder

A web app (installable as a PWA on phones and desktop) for finding **Mass, Confession, and Eucharistic Adoration** times near a location. It has grown from a Milwaukee-only prototype into a **multi-source, multi-diocese national index**: official diocesan directories in all 50 states now meet the 10-timed-parishes-per-state target, with a curated **one-official-parish-per-state floor for all 50 states** (plus DC).

## What works today

- Location search by city, ZIP, or parish name, plus device geolocation.
- Filters by sacrament type, weekday, and time window; radius up to 100 miles. Parishes with no matching times are omitted from the list and map, and the list shows a clear empty-state message when nothing matches.
- Mobile layout scrolls the whole page past a compact map, with a "View results" shortcut over the map.
- Results show distance, address, source diocese, next matching times, map pins, and directions.
- Detail panel shows the full weekly schedule, language/notes, date-specific overrides where published, source link, and when the data was last checked.
- Data is sourced and timestamped; stale data is flagged in the UI.
- Multiple upstream site layouts are supported through registered adapters; most new dioceses are data-only additions to `app/scraping/source_catalog.json`.
- `GET /api/coverage` reports both the one-per-state floor and the stronger **10 timed parishes per state** target, with missing/under-target states listed.
- Scrapes can be run immediately or queued as jobs; each source has its own run history.
- Offline-friendly: the app shell and recent API responses are cached by the service worker.
- A static export in `docs/` can be published on GitHub Pages with client-side search/filtering.

## Quick start

```bash
cd parish-finder
python -m venv .venv
.venv\Scripts\activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m scripts.make_icons
python -m scripts.scrape --source archmil --limit 60
python -m scripts.scrape --source archny --limit 60
python -m scripts.scrape --source tucson --limit 100
python -m scripts.scrape --source state_seed
python -m scripts.scrape --all-sources           # all enabled official sources
# python -m scripts.scrape --all-sources --state MA
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. API docs are at <http://127.0.0.1:8000/docs>.

Run tests with `python -m pytest -q`.

## Publishing to GitHub Pages

GitHub Pages serves static files only — it cannot run the FastAPI backend or read the SQLite database. This project includes a build step that exports the current database into a self-contained static site in `docs/`; search, filters, and the detail drawer then run entirely in the browser.

1. Create a new repository on GitHub and copy this project into it.
2. Build the static site from the project root:

   ```bash
   python -m scripts.export_static
   ```

   This writes `docs/index.html`, the web-app assets, and `docs/data/*.json` (roughly 7 MB of schedule data).
3. Commit and push the whole project, including the `docs/` folder.
4. In the repository, open **Settings → Pages → Build and deployment**, choose **Deploy from a branch**, select branch `main` and folder `/docs`, then save.
5. Visit `https://<your-username>.github.io/<repository-name>/`.

After any scrape that changes the data, re-run `python -m scripts.export_static` and commit the refreshed `docs/data/*.json` files. The static build is a read-only snapshot and intentionally omits the `/api/admin/*` scraping endpoints; keep the local FastAPI app at <http://127.0.0.1:8000> as the full editor/scraper. For a custom domain, add a `CNAME` file inside `docs/` and configure it in Pages settings.

### Configuration

| Variable | Purpose |
| --- | --- |
| `PARISH_FINDER_CONTACT` | Contact string in the `User-Agent`; set this before larger crawls. |
| `PARISH_FINDER_USER_AGENT` | Full override for the `User-Agent`. |
| `PARISH_FINDER_DATABASE_URL` | SQLAlchemy URL; defaults to SQLite in `data/parish_finder.db`. PostgreSQL is supported. |
| `PARISH_FINDER_ADMIN_TOKEN` | If set, required as `X-Admin-Token` for `/api/admin/*`. |

## Scraping

### Registered sources

Pilot sources live in `app/scraping/registry.py`; the remaining official dioceses are data-only records in `app/scraping/source_catalog.json`. All are seeded into the `sources` table at startup.

| Key / catalog group | Source | Adapter | Notes |
| --- | --- | --- | --- |
| `archmil` | Archdiocese of Milwaukee | `archmil_directory` + `archmil_place` | Directory entries carry coordinates/IDs; a second fetch per parish reads schedule columns. Restricted to the original Milwaukee metro city set. |
| `archny` | Archdiocese of New York | `embedded_json_directory` | A single directory page embeds `data-schedule` JSON, so no per-parish fetch is needed. |
| `tucson` and ~40 catalog dioceses | Dioceses using the shared eCatholic platform | `ecatholic_finder` | `li.site` entries carry coordinates and Mass/Confession/Adoration blocks on one page. Placeholder `0,0` coordinates fall back to the published city centroid. |
| `wilmington` | Diocese of Wilmington | `dpi_gis_directory` | DPI GIS list with escaped `data-mass-times` JSON rows. |
| `bridgeport` | Diocese of Bridgeport | `bridgeport_api_directory` | Parish buttons plus a first-party `wp-json` schedule API. |
| `little_rock` | Diocese of Little Rock | `arkansas_mass_times` | Nine day-tabled Mass schedules grouped by parish link. |
| `wichita` | Diocese of Wichita | `wichita_directory` | Parish cards plus embedded `plPlaces` coordinates and schedule text. |
| `state_seed` | State Coverage Seeds | `state_seed_directory` | Curated official cathedral/parish pages in `app/scraping/state_seeds.json`; one per state plus DC. Locations and source links are verified; Mass times are not fabricated. |

### CLI

```bash
# Immediate, bounded scrape
python -m scripts.scrape --source archny --limit 60
python -m scripts.scrape --source tucson --force
python -m scripts.scrape --source state_seed   # no network requests

# All enabled catalog sources (bounded by each source's default_limit)
python -m scripts.scrape --all-sources
python -m scripts.scrape --all-sources --state MA --force

# Queue work for a worker/scheduler
python -m scripts.scrape --queue --source archmil --limit 20
python -m scripts.scrape --run-queue

# Execute a specific queued job
python -m scripts.scrape --job 1
```

`--cities` overrides a source's configured city filter. `--limit` overrides the catalog default. `--delay`, `--ignore-robots`, `--force`, `--queue`, `--job`, and `--run-queue` are also available.

### HTTP behavior

The fetcher in `app/scraping/http.py` is deliberately polite:

- Checks `robots.txt` per origin.
- Applies a configurable default delay plus per-source/per-host overrides.
- Caches HTML for 7 days by default; revalidates stale pages with `ETag` / `If-Modified-Since` and accepts `304 Not Modified`.
- Retries transient 429/5xx responses with backoff and respects numeric `Retry-After`.

### Admin API

With `PARISH_FINDER_ADMIN_TOKEN` set, send `X-Admin-Token` on these endpoints:

- `GET /api/admin/status` — counts, per-source status, last runs.
- `GET /api/admin/sources` — registered sources and their enabled state.
- `PUT /api/admin/sources/{key}/enabled` — pause/resume a source without editing code.
- `POST /api/admin/scrape` with e.g. `{"source":"archny","limit":60,"queue":true}` — run now or enqueue.
- `POST /api/admin/jobs/run` — execute queued jobs.
- `GET /api/admin/jobs` / `GET /api/admin/jobs/{id}` — inspect queue results.

`GET /api/sources` is the public, read-only source list used by the UI. `GET /api/coverage` is the public state-coverage report.

## Architecture

```
app/
  config.py            settings, database URL, timezones, crawl defaults
  db.py                engine/sessions; init_db() runs migrations and seeds sources
  migrations.py        forward-only schema upgrades (v1 -> v2 included)
  models.py            Source, Parish, ScheduleEntry, DateOverride, ScrapeRun, ScrapeJob
  schemas.py           API response models
  geo.py               haversine distance, bounding box, time parsing
  gazetteer.py         offline city/ZIP lookup (no geocoding API key needed)
  routers/             /api/search, /api/places, /api/parishes, /api/sources, /api/admin
  scraping/
    registry.py        source configuration and adapter factory
    source_catalog.json data-only list of additional official diocesan sources
    adapters.py        eCatholic, embedded-JSON, API, table, CSS and seed parsers
    city_coordinates.json approximate city centroids for directories without coordinates
    http.py            polite cached fetcher with robots/ETag/retries
    normalize.py       free-text days/times -> structured weekday slots
    state_seeds.py     loads curated state coverage records
    state_seeds.json   one verified official parish/cathedral per state (+ DC)
    runner.py          multi-source scrape orchestration, queue, status
  static/              PWA frontend (Leaflet + OpenStreetMap, no build step)
scripts/               CLI scraper and icon generator
tests/                 normalization, adapters, and API smoke tests
```

Data model highlights:

- `Parish.external_id` is namespaced as `<source key>:<upstream id>`, so two dioceses can never collide. The v1 database's 60 bare ArchMil IDs (and 366 schedule entries) were migrated automatically to `archmil:*` without data loss; a backup is kept at `data/parish_finder.db.v1.bak`.
- `ScheduleEntry` is keyed by a per-parish fingerprint of (kind, day, start, end, language). Re-scrapes update in place and remove entries that disappear from that source.
- `Source` records adapter choice, state/timezone, enabled/verified flags, per-source crawl delay, and city filters.
- `DateOverride` stores one-off holy-day/date-specific times published by eCatholic directories.
- `state_seed` parishes are location-only coverage seeds; the UI says their times have not been indexed yet rather than showing an empty schedule as "no Masses". They do **not** count toward the 10-timed-parishes-per-state target.
- When an official directory omits coordinates, `city_coordinates.json` supplies an approximate city centroid purely for map placement; all times still link back to the official source page/API.
- `ScrapeJob` and `ScrapeRun` separate queued work from completed run history.
- Every entry stores `source_url`, `source_kind`, and `confidence`; the UI links back to the source and flags stale data.
- Times are minutes since midnight and weekdays are 0–6 (Mon–Sun). `Parish.timezone` (inferred from the source/state) keeps "today" and day offsets correct across dioceses.

## Adding a diocese

1. Inspect the directory markup. If it matches an existing layout, append a record to `app/scraping/source_catalog.json` (including `state`, `timezone` if exceptional, and a conservative `default_limit`) and restart; no runner or frontend change is needed.
2. If it uses a new layout, add a parser in `app/scraping/adapters.py` returning `RawParish` and, when needed, `RawSchedules`, register it in `ADAPTERS`, then point the catalog record at it.
3. Run a bounded scrape (`--limit 5`) and inspect `/api/admin/status` before raising the limit.
4. Add representative city/ZIP centers to `app/gazetteer.py` if the area is not already searchable, and city centroids to `app/scraping/city_coordinates.json` if the source omits coordinates.

## Known limitations / next steps

- **Coverage is broad but not complete.** All 50 states have an official parish/cathedral location, and all 50 now have at least 10 parishes with indexed times from official diocesan or parish pages. The current index holds about 2,180 parishes and 16,300 schedule entries across 66 sources; many more parishes still rely on linked detail pages or printed directories without machine-readable schedules. Approximately 196 US Catholic jurisdictions and 16k+ parishes exist.
- **Licensing:** MassTimes.org data is explicitly copyrighted and cannot be scraped or redistributed without written permission. eCatholic's `FindAMass.org` is promising because it aggregates from participating parish sites, but terms and coverage still need review. Partnership/outreach has not started.
- **Gazetteer:** city/ZIP centers are still manually curated. A national gazetteer plus PostgreSQL/PostGIS (or a geocoding service) is needed for reliable search everywhere.
- **Timezones:** inferred from state/source, which is wrong for a few boundary areas (e.g. northwest Indiana). Per-parish override data would fix this.
- **Date overrides:** currently only the eCatholic holy-day blocks are parsed, with a simple "next occurrence" year rollover. Summer/special-schedule notices are still preserved only as notes.
- **Scheduler:** jobs are stored in the database but executed by an explicit CLI/API call. A production scheduler (APScheduler/Celery + cron) should drive `run_pending_jobs()`.
- **Accuracy:** parish schedules change often; this app is a convenience index, not an authoritative source. The UI always links back to the diocesan page.
#   P a r i s h F i n d e r  
 