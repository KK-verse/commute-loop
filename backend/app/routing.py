"""Transient single-commuter driving previews. No database or demo-graph access."""
import asyncio
from collections import deque
from functools import lru_cache
from math import isfinite
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from . import config
from .pilot import distance_m

OFF_ROAD = "No accessible driving road close enough to the pin. Adjust the pickup or choose another location."
NO_ROUTE = "No connected driving route found. Try moving the pickup near an accessible road."
UNAVAILABLE = "Road routing is unavailable. Try again shortly."
RATE_LIMIT = "Too many route requests. Wait a minute and retry."


@lru_cache(maxsize=2048)
def _requests(user_id):
    # Per-process timestamps only. No coordinates or saved route history.
    return deque()


def limit(user_id):
    queue = _requests(user_id)
    now = monotonic()
    while queue and now - queue[0] >= 60:
        queue.popleft()
    if len(queue) >= 40:
        raise HTTPException(429, RATE_LIMIT, headers={"Retry-After": "60"})
    queue.append(now)


def _check_status(response):
    if response.status_code == 429:
        raise HTTPException(429, RATE_LIMIT)
    if response.status_code in (408, 504):
        raise httpx.TimeoutException("Route timeout")
    if response.status_code >= 500:
        raise HTTPException(503, UNAVAILABLE)


async def osrm(client, points):
    coords = ";".join(f"{lng:.7f},{lat:.7f}" for lat, lng in points)
    response = await client.get(f"{config.ROUTING_URL}/route/v1/driving/{coords}", params={
        "overview": "full", "geometries": "geojson", "alternatives": "false",
        "steps": "false", "generate_hints": "false",
        "radiuses": ";".join([str(config.MAX_ROAD_SNAP_M)] * 2),
    })
    _check_status(response)
    data = response.json()
    if data.get("code") in ("NoRoute", "NoSegment"):
        raise HTTPException(422, NO_ROUTE if data["code"] == "NoRoute" else OFF_ROAD)
    if response.status_code != 200 or data.get("code") != "Ok":
        raise HTTPException(502, UNAVAILABLE)
    route = data["routes"][0]
    return route["geometry"], route["distance"], route["duration"], route["weight_name"]


async def graphhopper(client, points):
    """Optional self-hosted GraphHopper JSON route API with an operator-defined car profile."""
    response = await client.post(f"{config.ROUTING_URL}/route", json={
        "points": [[lng, lat] for lat, lng in points], "profile": "car",
        "points_encoded": False, "instructions": False, "calc_points": True, "way_point_max_distance": 0,
    })
    _check_status(response)
    if response.status_code == 400:
        raise HTTPException(422, NO_ROUTE)
    response.raise_for_status()
    path = response.json()["paths"][0]
    return path["points"], path["distance"], path["time"] / 1000, "car"


PROVIDERS = {"osrm": osrm, "graphhopper": graphhopper}


def routing_info():
    url = urlsplit(config.ROUTING_URL)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    valid = (url.hostname and not url.username and not url.password and not url.query and not url.fragment
             and (url.scheme == "https" or (url.scheme == "http" and local)))
    return {"provider": config.ROUTING_PROVIDER, "enabled": bool(valid and config.ROUTING_PROVIDER in PROVIDERS),
            "external_host": None if local or not valid else url.hostname}


def _number(n):
    return type(n) in (int, float) and isfinite(n)


def _validate(geometry, distance, seconds, points):
    coords = geometry["coordinates"]
    if (geometry["type"] != "LineString" or not isinstance(coords, list) or len(coords) < 2
            or not all(_number(n) and n > 0 for n in (distance, seconds))):
        raise ValueError("Incomplete route")
    for lng, lat in coords:
        if not _number(lng) or not _number(lat) or abs(lng) > 180 or abs(lat) > 90:
            raise ValueError("Invalid position")
    offsets = [distance_m(p, (xy[1], xy[0])) for p, xy in zip(points, [coords[0], coords[-1]])]
    if max(offsets) > config.MAX_ROAD_SNAP_M + 0.5:
        raise HTTPException(422, OFF_ROAD)
    return [round(n) for n in offsets]


async def preview(body, user_id):
    info = routing_info()
    if not info["enabled"]:
        raise HTTPException(503, UNAVAILABLE)
    if info["external_host"] and body.approved_host != info["external_host"]:
        raise HTTPException(403, "Approve the configured routing service before sharing these points.")
    limit(user_id)
    if getattr(body, "fare_days", None) is None:
        return await _leg(body, info)
    reverse = "return" if body.direction == "outbound" else "outbound"
    async def optional_leg():
        try:
            return await _leg(body.model_copy(update={"direction": reverse}), info)
        except HTTPException:
            return None
    result, other = await asyncio.gather(_leg(body, info), optional_leg())
    result["opposite"] = other
    return result


async def _leg(body, info):
    points = [(p.latitude, p.longitude) for p in (body.origin, body.destination)]
    if body.direction == "return":
        points.reverse()
    try:
        async with asyncio.timeout(config.ROUTING_TIMEOUT_S):
            # Never forward coordinates through system proxies, redirects or client logs.
            async with httpx.AsyncClient(trust_env=False, timeout=config.ROUTING_TIMEOUT_S) as client:
                geometry, meters, seconds, weight = await PROVIDERS[info["provider"]](client, points)
        offsets = _validate(geometry, meters, seconds, points)
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "Road routing took too long. Please retry.") from None
    except httpx.HTTPError:
        raise HTTPException(503, UNAVAILABLE) from None
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError):
        raise HTTPException(502, "The routing service returned an incomplete route. Please retry.") from None
    return {"source": info["provider"], "direction": body.direction, "traffic_aware": False,
            "objective": weight, "geometry": geometry, "distance_meters": meters,
            "duration_seconds": seconds, "road_offsets_m": offsets}
