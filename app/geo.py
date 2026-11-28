import math
import re

EARTH_RADIUS_MILES = 3958.7613
_CLOCK_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$")


def haversine_miles(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> float:
    """Great-circle distance in miles between two WGS84 points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def bounding_box(lat: float, lon: float, radius_miles: float):
    """Cheap pre-filter box, in degrees, before exact haversine checks."""
    lat_delta = radius_miles / 69.0
    cos_lat = max(0.01, math.cos(math.radians(lat)))
    lon_delta = radius_miles / (69.0 * cos_lat)
    return (
        max(-90.0, lat - lat_delta),
        min(90.0, lat + lat_delta),
        max(-180.0, lon - lon_delta),
        min(180.0, lon + lon_delta),
    )


def parse_clock(value: str | None) -> int | None:
    """Parse 'HH:MM' or 'H' into minutes since midnight. Returns None if blank."""
    if not value or not value.strip():
        return None
    match = _CLOCK_RE.match(value)
    if not match:
        raise ValueError(f"Invalid time: {value!r}. Use HH:MM (24-hour).")
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"Invalid time: {value!r}. Use HH:MM (24-hour).")
    return hour * 60 + minute


def format_clock(minutes: int | None) -> str | None:
    if minutes is None:
        return None
    minutes %= 24 * 60
    hour, minute = divmod(minutes, 60)
    suffix = "AM" if hour < 12 else "PM"
    display_hour = hour % 12 or 12
    return f"{display_hour}:{minute:02d} {suffix}"
