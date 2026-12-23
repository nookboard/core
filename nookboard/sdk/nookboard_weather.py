"""Places and icons for plugins that show the weather. Standard library only."""

import re

PLACES = {
    "seoul": (37.57, 126.98), "busan": (35.18, 129.08), "incheon": (37.46, 126.71), "daegu": (35.87, 128.6),
    "daejeon": (36.35, 127.38), "gwangju": (35.16, 126.85), "ulsan": (35.54, 129.31), "sejong": (36.48, 127.29),
    "suwon": (37.26, 127.03), "chuncheon": (37.88, 127.73), "gangneung": (37.75, 128.88), "cheongju": (36.64, 127.49),
    "jeonju": (35.82, 127.15), "jeju": (33.5, 126.53), "tokyo": (35.68, 139.69), "shanghai": (31.23, 121.47),
    "london": (51.51, -0.13), "paris": (48.85, 2.35), "newyork": (40.71, -74.01), "losangeles": (34.05, -118.24),
}

CLOUD = {"d": "M7 19h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.1 12.1A3.5 3.5 0 0 0 7 19Z"}
HIGH_CLOUD = {"d": "M7 15h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.1 8.1A3.5 3.5 0 0 0 7 15Z"}


def accent(d, **more):
    return {"d": d, "accent": True, **more}


SUN = [
    accent("M16.2 12A4.2 4.2 0 0 1 7.8 12A4.2 4.2 0 0 1 16.2 12Z"),
    accent(
        "M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"
    ),
]
MOON = [accent("M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10Z")]
PARTLY_DAY = [accent("M13.6 6.3a3.6 3.6 0 0 1 6 3.6M16.8 1.6v1.6M22.6 7.4H21M20.9 3.3l-1.2 1.2"), CLOUD]
PARTLY_NIGHT = [accent("M15 5.6a4.6 4.6 0 0 1 2.4-4 5 5 0 0 0 5 5.9 4.6 4.6 0 0 1-2 1.9"), CLOUD]
FOG = [HIGH_CLOUD, {"d": "M5 18.5h14M8 21.5h8"}]
RAIN = [HIGH_CLOUD, accent("M8.5 18l-1 3M12.5 18l-1 3M16.5 18l-1 3")]
SNOW = [HIGH_CLOUD, accent("M8 18.5v.01M12 18.5v.01M16 18.5v.01M10 21.5v.01M14 21.5v.01", width=2.2)]
STORM = [HIGH_CLOUD, accent("M12.8 16.5l-2.6 3h3.2l-2.2 3")]


def icon(code, day):
    """For a WMO weather code, as listed in the Open-Meteo documentation."""
    if code <= 1:
        return SUN if day else MOON
    if code == 2:
        return PARTLY_DAY if day else PARTLY_NIGHT
    if code in (45, 48):
        return FOG
    if 71 <= code <= 77 or code in (85, 86):
        return SNOW
    if code >= 95:
        return STORM
    if 51 <= code <= 82:
        return RAIN
    return [CLOUD]


def coordinates(text):
    """Latitude and longitude at the start of a text such as "36.56,128.73 안동시", or None."""
    match = re.match(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)(?:\s|$)", text, re.ASCII)
    if not match:
        return None
    latitude, longitude = map(float, match.groups())
    return (latitude, longitude) if abs(latitude) <= 90 and abs(longitude) <= 180 else None


def place(settings):
    """Latitude and longitude, or None when there is no such place."""
    value = settings["weatherPlace"]
    if value == "custom":  # From before there was a search, with coordinates in settings of their own.
        spot = settings.get("weatherLatitude"), settings.get("weatherLongitude")
        return None if None in spot else spot
    return PLACES.get(value) or coordinates(value)
