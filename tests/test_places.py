"""The search for places that the weather plugins use, with recorded answers of both services."""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "nookboard/sdk"))
import nookboard_places as places  # noqa: E402
from nookboard_weather import PLACES, coordinates, place  # noqa: E402


def photon(name, kind, latitude, longitude, country="KR", **around):
    about = {"name": name, "osm_value": kind, "countrycode": country} | around
    return {"properties": about, "geometry": {"coordinates": [longitude, latitude]}}


def city(name, code, latitude, longitude, **more):
    return {"name": name, "country_code": code, "latitude": latitude, "longitude": longitude, "feature_code": "PPL"} | more


@pytest.fixture
def services(monkeypatch):
    """What each service answers, or the problem it has."""
    answers = {"photon": {"features": []}, "open-meteo": {}}

    def get(address, **query):
        answer = next(answers[name] for name in answers if name in address)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(places, "_get", get)
    return answers


def test_the_place_most_people_mean_comes_first(services):
    services["photon"]["features"] = [
        photon("안동", "quarter", 35.234, 128.917, city="김해시", state="경상남도"),
        photon("안동시", "city", 36.563, 128.726, state="경상북도"),
        photon("안동 주유소", "locality", 36.5, 128.7),
        photon("안동리", "village", 39.8, 126.3, country="KP"),
        photon("하동", "town", 35.1, 127.7),
    ]
    services["open-meteo"]["results"] = [city("안동", "KR", 34.57, 127.35)]
    found = places.search("안동")
    assert [(one["title"], one["description"]) for one in found] == [("안동시", "경상북도"), ("안동", "김해시, 경상남도")]
    assert found[0]["const"] == "36.56,128.73 안동시, 경상북도"


def test_cities_elsewhere_are_found_by_their_korean_names(services):
    services["open-meteo"]["results"] = [
        city("도쿄", "JP", 35.6895, 139.69171, admin1="도쿄 도", country="일본", population=9733276),
        city("도쿄", "US", 1, 2), city("도쿄 공항", "JP", 35.5, 139.8, feature_code="AIRP", population=1),
    ]
    assert places.search("도쿄") == [{"const": "35.69,139.69 도쿄, 도쿄 도, 일본", "title": "도쿄", "description": "도쿄 도, 일본"}]


@pytest.mark.parametrize("broken", ["photon", "open-meteo"])
def test_one_service_is_enough(services, broken):
    services["photon"]["features"] = [photon("안동시", "city", 36.563, 128.726)]
    services["open-meteo"]["results"] = [city("안동시", "KR", 36.568, 128.73)]
    services[broken] = OSError("offline")
    assert [one["title"] for one in places.search("안동시")] == ["안동시"]


def test_no_answer_is_not_the_same_as_no_place(services):
    assert places.search("없는곳") == []
    services["photon"] = services["open-meteo"] = OSError("offline")
    assert places.search("없는곳") is None


def test_what_is_found_can_be_used_and_shown_again(services):
    services["photon"]["features"] = [photon("안동시", "city", 36.563, 128.726, state="경상북도")]
    [found] = places.search("안동시")
    settings = {"weatherPlace": found["const"]}
    assert place(settings) == (36.56, 128.73)
    assert places.chosen(settings) == found


def test_places_from_before_the_search_keep_their_names():
    assert places.NAMES.keys() == PLACES.keys()
    assert places.chosen({"weatherPlace": "busan"})["title"] == "부산"
    old = {"weatherPlace": "custom", "weatherLatitude": 36.57, "weatherLongitude": 128.73}
    assert places.chosen(old) == {"const": "custom", "title": "36.57, 128.73", "description": ""}
    assert places.chosen({"weatherPlace": "custom"})["title"] == "직접 입력"


@pytest.mark.parametrize("text, spot", [
    ("37.57, 126.98", (37.57, 126.98)), ("-34,-58.4 부에노스아이레스", (-34, -58.4)),
    ("91,0", None), ("0,181", None), ("37.57", None), ("안동", None), ("", None),
])
def test_coordinates(text, spot):
    assert coordinates(text) == spot


def test_a_problem_is_told_to_the_settings(services, monkeypatch, capsys):
    services["photon"] = services["open-meteo"] = OSError("offline")
    start = {"settings": {"weatherPlace": "seoul"}, "query": "안동"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(start)))
    places.main()
    assert json.loads(capsys.readouterr().out)["type"] == "error"
