import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
STATIC_DIR = Path(__file__).resolve().parent / "static"

for _directory in (DATA_DIR, CACHE_DIR):
    _directory.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "parish_finder.db"
DATABASE_URL = os.getenv("PARISH_FINDER_DATABASE_URL", f"sqlite:///{DB_PATH}")
SCHEMA_VERSION = 2

# Kept for the v1 -> v2 migration. New sources live in app/scraping/registry.py.
LEGACY_DIOCESE_NAME = "Archdiocese of Milwaukee"
LEGACY_DIRECTORY_URL = "https://www.archmil.org/parishes/Find-Parish.htm"

# Sites may use this to reach you if a crawl is causing problems. Set the
# contact explicitly before running a large scrape.
CONTACT = os.getenv("PARISH_FINDER_CONTACT", "configure PARISH_FINDER_CONTACT")
USER_AGENT = os.getenv(
    "PARISH_FINDER_USER_AGENT",
    f"ParishFinder/0.2 (multi-diocese schedule index; contact: {CONTACT}) python-httpx",
)
REQUEST_TIMEOUT = 20.0
REQUEST_DELAY_SECONDS = 0.8
CACHE_TTL_SECONDS = 60 * 60 * 24 * 7
RESPECT_ROBOTS = True
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.5
STALE_AFTER_DAYS = 7

DEFAULT_CENTER_LAT = 43.041828
DEFAULT_CENTER_LON = -87.903944
DEFAULT_CENTER_LABEL = "Downtown Milwaukee, WI"
DEFAULT_RADIUS_MILES = 10.0
LOCAL_TIMEZONE = "America/Chicago"

# Initial metro area definition. A parish is imported only if
# its city (lowercased) appears here. Extend this set as coverage grows.
METRO_CITIES = frozenset(
    {
        "milwaukee",
        "wauwatosa",
        "west allis",
        "brookfield",
        "new berlin",
        "waukesha",
        "menomonee falls",
        "mequon",
        "cedarburg",
        "whitefish bay",
        "shorewood",
        "fox point",
        "glendale",
        "greenfield",
        "oak creek",
        "franklin",
        "hales corners",
        "south milwaukee",
        "cudahy",
        "st. francis",
        "elm grove",
        "pewaukee",
        "muskego",
        "germantown",
        "grafton",
        "saukville",
        "hartland",
        "delafield",
        "oconomowoc",
        "hartford",
        "west bend",
        "racine",
        "kenosha",
        "mount pleasant",
        "caledonia",
    }
)

# Timezone inference for directories that omit an explicit timezone. The
# exceptions matter: most of Indiana observes Eastern, Arizona stays on
# Standard Time, and the country's eastern/central/western edges differ.
DEFAULT_TIMEZONE = "America/Chicago"
STATE_TIMEZONES = {
    "AL": "America/Chicago", "AK": "America/Anchorage", "AZ": "America/Phoenix",
    "AR": "America/Chicago", "CA": "America/Los_Angeles", "CO": "America/Denver",
    "CT": "America/New_York", "DE": "America/New_York", "DC": "America/New_York",
    "FL": "America/New_York", "GA": "America/New_York", "HI": "Pacific/Honolulu",
    "ID": "America/Boise", "IL": "America/Chicago", "IN": "America/Indiana/Indianapolis",
    "IA": "America/Chicago", "KS": "America/Chicago", "KY": "America/New_York",
    "LA": "America/Chicago", "ME": "America/New_York", "MD": "America/New_York",
    "MA": "America/New_York", "MI": "America/Detroit", "MN": "America/Chicago",
    "MS": "America/Chicago", "MO": "America/Chicago", "MT": "America/Denver",
    "NE": "America/Chicago", "NV": "America/Los_Angeles", "NH": "America/New_York",
    "NJ": "America/New_York", "NM": "America/Denver", "NY": "America/New_York",
    "NC": "America/New_York", "ND": "America/Chicago", "OH": "America/New_York",
    "OK": "America/Chicago", "OR": "America/Los_Angeles", "PA": "America/New_York",
    "RI": "America/New_York", "SC": "America/New_York", "SD": "America/Chicago",
    "TN": "America/Chicago", "TX": "America/Chicago", "UT": "America/Denver",
    "VT": "America/New_York", "VA": "America/New_York", "WA": "America/Los_Angeles",
    "WV": "America/New_York", "WI": "America/Chicago", "WY": "America/Denver",
}

# The 50 states (DC is a jurisdiction too, but the 50-state goal excludes it).
US_STATES: tuple[str, ...] = tuple(sorted(set(STATE_TIMEZONES) - {"DC"}))

# Geographic coverage floor: at least this many parishes with indexed times
# in every state. One-per-state seeds are a starting point, not the target.
TARGET_PARISHES_PER_STATE = 10
