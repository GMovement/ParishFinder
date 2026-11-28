"""Small offline gazetteer so place search needs no external geocoding API."""

from dataclasses import dataclass

from .config import (
    DEFAULT_CENTER_LABEL,
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LON,
)


@dataclass(frozen=True)
class Place:
    label: str
    subtitle: str
    lat: float
    lon: float
    kind: str = "place"


PLACES: tuple[Place, ...] = (
    Place(DEFAULT_CENTER_LABEL, "Milwaukee County, WI", DEFAULT_CENTER_LAT, DEFAULT_CENTER_LON),
    Place("Milwaukee, WI", "Milwaukee County", 43.0389, -87.9065),
    Place("Wauwatosa, WI", "Milwaukee County", 43.0510, -88.0066),
    Place("West Allis, WI", "Milwaukee County", 43.0187, -88.0577),
    Place("Brookfield, WI", "Waukesha County", 43.0000, -88.1300),
    Place("New Berlin, WI", "Waukesha County", 42.9740, -88.1134),
    Place("Waukesha, WI", "Waukesha County", 43.0097, -88.2319),
    Place("Menomonee Falls, WI", "Waukesha County", 43.1788, -88.1288),
    Place("Mequon, WI", "Ozaukee County", 43.2223, -87.9446),
    Place("Cedarburg, WI", "Ozaukee County", 43.2850, -87.9800),
    Place("Whitefish Bay, WI", "Milwaukee County", 43.1047, -87.8965),
    Place("Shorewood, WI", "Milwaukee County", 43.0890, -87.8840),
    Place("Fox Point, WI", "Milwaukee County", 43.1550, -87.9450),
    Place("Glendale, WI", "Milwaukee County", 43.1200, -87.9300),
    Place("Greenfield, WI", "Milwaukee County", 42.9750, -87.9700),
    Place("Oak Creek, WI", "Milwaukee County", 42.8570, -87.9355),
    Place("Franklin, WI", "Milwaukee County", 42.9000, -88.0500),
    Place("Hales Corners, WI", "Milwaukee County", 42.9500, -88.0500),
    Place("South Milwaukee, WI", "Milwaukee County", 42.9081, -87.8573),
    Place("Cudahy, WI", "Milwaukee County", 42.9602, -87.8579),
    Place("St. Francis, WI", "Milwaukee County", 42.9785, -87.8786),
    Place("Elm Grove, WI", "Waukesha County", 43.0450, -88.0700),
    Place("Pewaukee, WI", "Waukesha County", 43.0842, -88.2128),
    Place("Muskego, WI", "Waukesha County", 42.9400, -88.1400),
    Place("Germantown, WI", "Washington County", 43.2200, -88.1200),
    Place("Grafton, WI", "Ozaukee County", 43.3200, -87.9700),
    Place("Saukville, WI", "Ozaukee County", 43.3800, -87.9500),
    Place("Hartland, WI", "Waukesha County", 43.1050, -88.3400),
    Place("Delafield, WI", "Waukesha County", 43.0100, -88.4000),
    Place("Oconomowoc, WI", "Waukesha County", 43.1100, -88.5000),
    Place("Hartford, WI", "Washington County", 43.3200, -88.3800),
    Place("West Bend, WI", "Washington County", 43.4241, -88.1868),
    Place("Racine, WI", "Racine County", 42.7260, -87.7900),
    Place("Kenosha, WI", "Kenosha County", 42.6000, -87.8200),
    Place("Hubertus, WI", "Washington County", 43.2442, -88.3287),
    Place("Random Lake, WI", "Sheboygan County", 43.5521, -87.9610),
    Place("Belgium, WI", "Ozaukee County", 43.4717, -87.8986),
    # A few central Milwaukee ZIP centroids, accurate enough to center a radius search.
    Place("53202", "Downtown / East Side, Milwaukee", 43.0418, -87.9039, "zip"),
    Place("53204", "Walker's Point, Milwaukee", 43.0249, -87.9159, "zip"),
    Place("53211", "East Side / UW-Milwaukee", 43.0729, -87.8783, "zip"),
    Place("53215", "South Side, Milwaukee", 42.9877, -87.9648, "zip"),
    Place("53226", "Wauwatosa", 43.0664, -88.0268, "zip"),
    # Pilot coverage outside Milwaukee. Coordinates are city centroids, which
    # are sufficient to center a radius search before exact geocoding is added.
    Place("New York, NY", "New York County", 40.7128, -74.0060),
    Place("Brooklyn, NY", "Kings County", 40.6782, -73.9442),
    Place("Queens, NY", "Queens County", 40.7282, -73.7949),
    Place("Bronx, NY", "Bronx County", 40.8371, -73.8860),
    Place("Yonkers, NY", "Westchester County", 40.9312, -73.8987),
    Place("White Plains, NY", "Westchester County", 41.0340, -73.7635),
    Place("Tucson, AZ", "Pima County", 32.2226, -110.9747),
    Place("Sierra Vista, AZ", "Cochise County", 31.5443, -110.2771),
    Place("10001", "Manhattan / Chelsea", 40.7506, -73.9972, "zip"),
    Place("10707", "Yonkers, NY", 40.9382, -73.8954, "zip"),
    Place("85701", "Downtown Tucson, AZ", 32.2200, -110.9700, "zip"),
)
