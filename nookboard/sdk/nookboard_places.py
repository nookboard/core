"""Finds places by name for the "weatherPlace" setting. Standard library only.

A plugin names a program that calls main() as its choices, with "query": true. What is chosen is a text such as
"36.56,128.73 안동시, 경상북도", so that place() from nookboard_weather needs no network to know where it is.
"""

import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from nookboard_weather import coordinates, place

TIMEOUT = 8
MOST = 20
# The choices from before there was a search.
NAMES = {
    "seoul": "서울", "busan": "부산", "incheon": "인천", "daegu": "대구", "daejeon": "대전", "gwangju": "광주",
    "ulsan": "울산", "sejong": "세종", "suwon": "수원", "chuncheon": "춘천", "gangneung": "강릉", "cheongju": "청주",
    "jeonju": "전주", "jeju": "제주", "tokyo": "도쿄", "shanghai": "상하이", "london": "런던", "paris": "파리",
    "newyork": "뉴욕", "losangeles": "로스앤젤레스",
}
# What OpenStreetMap calls places that have a weather of their own, the ones most people mean first.
KINDS = ("city", "county", "province", "state", "borough", "island", "archipelago", "town", "suburb", "quarter",
         "village", "islet", "neighbourhood", "hamlet")


def _get(address, **query):
    request = urllib.request.Request(f"{address}?{urllib.parse.urlencode(query, doseq=True)}",
                                     headers={"User-Agent": "nookboard-weather"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def _choice(name, latitude, longitude, *around):
    """Two decimals are about a kilometre: enough for the weather, and not the address of a home."""
    around = ", ".join(dict.fromkeys(part for part in around if part and part != name))
    return {"const": f"{latitude:.2f},{longitude:.2f} {name}" + (f", {around}" if around else ""),
            "title": name, "description": around}


def korean(query):
    """From OpenStreetMap through Photon, which knows every district of Korea."""
    found = _get("https://photon.komoot.io/api/", q=query, limit=30, osm_tag=["place", "boundary:administrative"])
    # Photon also returns names that are only similar.
    words = query.casefold().split()
    places = []
    for one in found["features"]:
        about, (longitude, latitude) = one["properties"], one["geometry"]["coordinates"]
        name, kind = about.get("name", ""), about.get("osm_value")
        if about.get("countrycode") == "KR" and kind in KINDS and any(word in name.casefold() for word in words):
            around = (about.get(part) for part in ("district", "city", "county", "state"))
            places.append((KINDS.index(kind), _choice(name, latitude, longitude, *around)))
    return [choice for _, choice in sorted(places, key=lambda one: one[0])]


def worldwide(query):
    """From GeoNames through Open-Meteo, which knows the Korean names of cities elsewhere."""
    found = _get("https://geocoding-api.open-meteo.com/v1/search", name=query, count=MOST, language="ko")
    places = [one for one in found.get("results", []) if one.get("feature_code", "").startswith(("PPL", "ADM", "ISL"))]
    # Without a number of inhabitants it is a hamlet, of which many have the same name.
    places = [one for one in places if one.get("population")] or places
    return [
        (one.get("country_code"),
         _choice(one["name"], one["latitude"], one["longitude"], one.get("admin1"), one.get("country")))
        for one in places
    ]


def _try(find, query):
    try:
        return find(query)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"places: {exc!r}", file=sys.stderr)
        return None


def search(query):
    """The places with this name, or None if neither service answers. One is enough."""
    if spot := coordinates(query):
        return [{"const": f"{spot[0]:g},{spot[1]:g}", "title": f"{spot[0]:g}, {spot[1]:g}", "description": "위도, 경도"}]
    with ThreadPoolExecutor(2) as pool:
        here, elsewhere = pool.map(_try, (korean, worldwide), (query, query))
    if here is None and elsewhere is None:
        return None
    places = (here or []) + [choice for country, choice in elsewhere or [] if country != "KR" or not here]
    return list({choice["const"]: choice for choice in places}.values())[:MOST]


def chosen(settings):
    """How the settings show what was chosen before."""
    value = settings["weatherPlace"]
    if value in NAMES:
        return {"const": value, "title": NAMES[value]}
    spot = place(settings)
    if spot is None:
        return {"const": value, "title": "직접 입력"} if value == "custom" else None
    name, _, around = value.partition(" ")[2].partition(", ")
    where = f"{spot[0]:g}, {spot[1]:g}"
    return {"const": value, "title": name or where, "description": around}


def main():
    start = json.loads(sys.stdin.readline())
    if query := start.get("query", "").strip():
        found = search(query)
    else:
        one = chosen(start["settings"])
        found = [one] if one else []
    if found is None:
        print(json.dumps({"type": "error", "message": "지역을 검색하지 못했습니다. 인터넷 연결을 확인하세요"}))
        return
    for one in found:
        print(json.dumps({"type": "choice"} | one))
