import asyncio

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import config, routing
from app.pilot import PICKUPS, OFFICES, POLYGONS, covers, distance_m, supports_pickup
from app.schemas import RoutePreviewIn, LocationIn
from app.pilot import validate_location


def point(coords):
    return dict(zip(("latitude", "longitude"), coords))


home = PICKUPS["Sector 107"]["point"]
office = OFFICES["Windsor Grand"]["point"]
request = dict(origin=point(home), destination=point(office), pickup_zone="Sector 107")


@pytest.fixture(autouse=True)
def private_service(monkeypatch):
    routing._requests.cache_clear()
    monkeypatch.setattr(config, "ROUTING_PROVIDER", "osrm")
    monkeypatch.setattr(config, "ROUTING_URL", "http://127.0.0.1:5005")


def test_all_references_and_edges():
    assert len(POLYGONS) == 10
    for name, p in PICKUPS.items():
        assert supports_pickup(p["point"], name)
    lon, lat = POLYGONS["Sector 107"][0][0][0]
    assert supports_pickup((lat, lon), "Sector 107")
    beyond_old_radius = (28.55318, 77.344)
    assert distance_m(beyond_old_radius, PICKUPS["Sector 44"]["point"]) > 500
    assert supports_pickup(beyond_old_radius, "Sector 44")
    assert not covers((28.70, 77.38), POLYGONS["Noida"])


def test_zone_mismatch_and_pin_just_outside_polygon():
    outside = (28.545899, 77.373)
    assert distance_m(outside, home) < 500
    assert not supports_pickup(outside, "Sector 107")
    loc = LocationIn(**point(home), label="Sector 107", address="test",
                     pickup_latitude=outside[0], pickup_longitude=outside[1])
    with pytest.raises(ValueError):
        validate_location(loc, PICKUPS)
    for change in [dict(origin=point(outside)), dict(pickup_zone="Sector 44"),
                   dict(destination=point(home)), dict(origin=point((29, 77))),
                   dict(pickup_zone="Unknown"), dict(direction="shortest")]:
        with pytest.raises(ValidationError):
            RoutePreviewIn(**{**request, **change})


def test_radius_applies_only_to_unmapped_zones(monkeypatch):
    assert set(PICKUPS) - set(POLYGONS) == {"Sector 104", "Sector 110", "Sector 150", "Raipur Khadar"}
    near = (28.5421872, 77.3689856)
    monkeypatch.setattr(config, "PILOT_FALLBACK_RADIUS_M", 200)
    assert supports_pickup(near, "Sector 104")
    monkeypatch.setattr(config, "PILOT_FALLBACK_RADIUS_M", 80)
    assert not supports_pickup(near, "Sector 104")
    assert supports_pickup((28.55318, 77.344), "Sector 44")


def route_geometry():
    return {"type": "LineString", "coordinates": [home[::-1], [77.36, 28.548], office[::-1]]}


def response():
    return {"code": "Ok", "routes": [{"distance": 5341.2, "duration": 538.5,
                                     "weight_name": "routability", "geometry": route_geometry()}]}


def run(**changes):
    body = RoutePreviewIn(**{**request, **changes})
    return asyncio.run(routing.preview(body, "test-user"))


def test_osrm_directions_and_units(monkeypatch):
    calls = []

    async def get(client, url, params):
        calls.append(url)
        assert params["geometries"] == "geojson" and params["overview"] == "full"
        assert "radiuses" in params and not client.trust_env
        data = response()
        if len(calls) == 2:
            data["routes"][0]["geometry"]["coordinates"].reverse()
            data["routes"][0]["duration"] = 666
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    result = run()
    assert result["distance_meters"] == 5341.2 and result["duration_seconds"] == 538.5
    assert result["geometry"] == route_geometry() and not result["traffic_aware"]
    assert run(direction="return")["duration_seconds"] == 666
    assert calls[0].endswith("77.3762260,28.5458990;77.3402800,28.5422200")
    assert calls[1].endswith("77.3402800,28.5422200;77.3762260,28.5458990")


@pytest.mark.parametrize("code,provider_status,status", [
    ("NoRoute", 400, 422), ("NoSegment", 400, 422), ("rate", 429, 429), ("down", 503, 503),
    ("timeout", 504, 504), ("invalid", 200, 502), ("off_road", 200, 422), ("geometry", 200, 502),
    ("connect", 0, 503), ("slow", 0, 504),
])
def test_route_failure(monkeypatch, code, provider_status, status):
    async def get(client, url, params):
        if code == "slow":
            raise httpx.ReadTimeout(url)
        if code == "connect":
            raise httpx.ConnectError(url)
        data = response()
        if code == "off_road":
            data["routes"][0]["geometry"]["coordinates"][0][0] -= 0.02
        elif code == "geometry":
            data["routes"][0]["geometry"]["coordinates"] = []
        else:
            data["code"] = code
        return httpx.Response(provider_status, json=data)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    with pytest.raises(HTTPException) as err:
        run()
    assert err.value.status_code == status and "77.376" not in err.value.detail


def test_alternate_adapter_and_external_approval(monkeypatch):
    monkeypatch.setattr(config, "ROUTING_PROVIDER", "graphhopper")
    monkeypatch.setattr(config, "ROUTING_URL", "https://router.example.org")
    assert routing.routing_info()["external_host"] == "router.example.org"
    with pytest.raises(HTTPException) as err:
        run()
    assert err.value.status_code == 403

    async def post(client, url, json):
        assert json["points"] == [home[::-1], office[::-1]] and json["profile"] == "car"
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "paths": [{"time": 987000, "distance": 5341, "points": route_geometry()}]})
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert run(approved_host="router.example.org")["duration_seconds"] == 987
    monkeypatch.setattr(config, "ROUTING_URL", "http://router.example.org")
    assert not routing.routing_info()["enabled"]


def test_per_user_limit_and_expiry(monkeypatch):
    monkeypatch.setattr(routing, "monotonic", lambda: 12)
    for _ in range(40):
        routing.limit("one")
    with pytest.raises(HTTPException) as err:
        routing.limit("one")
    assert err.value.status_code == 429
    routing.limit("two")
    monkeypatch.setattr(routing, "monotonic", lambda: 73)
    routing.limit("one")
