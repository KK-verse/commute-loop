"""Private OSRM adapter for a bounded, single-run matching job."""
from math import isfinite
from time import monotonic

import httpx
from fastapi import HTTPException

from . import config
from .pilot import distance_m
from .routing import _check_status, _validate, routing_info, UNAVAILABLE
from .pooling import optimize


class Roads:
    def __init__(self, client):
        self.client = client
        self.cache = {}
        self.deadline = monotonic() + 25

    def query(self, service, points, **opts):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise httpx.TimeoutException("Search deadline")
        coords = ";".join(f"{lng:.7f},{lat:.7f}" for lat, lng in points)
        response = self.client.get(f"{config.ROUTING_URL}/{service}/v1/driving/{coords}",
                                   timeout=min(config.ROUTING_TIMEOUT_S, remaining),
                                   params=dict(generate_hints="false", **opts))
        _check_status(response)
        data = response.json()
        if data.get("code") in ("NoRoute", "NoSegment", "NoTable"):
            return None
        if response.status_code != 200 or data["code"] != "Ok":
            raise ValueError("OSRM status")
        return data

    def route(self, points):
        if points in self.cache:
            return self.cache[points]
        data = self.query("route", points, overview="full", geometries="geojson",
                          steps="false", alternatives="false", continue_straight="false",
                          radiuses=";".join([str(config.MAX_ROAD_SNAP_M)]*len(points)))
        if not data:
            return None
        for point, waypoint in zip(points, data["waypoints"], strict=True):
            if distance_m(point, waypoint["location"][::-1]) > config.MAX_ROAD_SNAP_M + .5:
                return None
        r = data["routes"][0]
        _validate(r["geometry"], r["distance"], r["duration"], [points[0], points[-1]])
        legs = [(leg["duration"], leg["distance"]) for leg in r["legs"]]
        if (len(legs) != len(points)-1 or not all(isfinite(x) and x >= 0 for pair in legs for x in pair)
                or abs(sum(s for s, m in legs)-r["duration"]) > 1
                or abs(sum(m for s, m in legs)-r["distance"]) > 1):
            raise ValueError("Inconsistent OSRM legs")
        result = dict(geometry=r["geometry"], duration=r["duration"], distance=r["distance"], legs=legs)
        self.cache[points] = result
        return result

    def table(self, points):
        nodes = list(dict.fromkeys(points))
        data = self.query("table", nodes, annotations="duration,distance")
        if not data:
            return {}
        result = {}
        for i, a in enumerate(nodes):
            for j, b in enumerate(nodes):
                t, d = data["durations"][i][j], data["distances"][i][j]
                if t is not None and d is not None and isfinite(t) and isfinite(d) and min(t, d) >= 0:
                    result[a, b] = t, d
        return result


def search(riders, shift, rules, *, manual=False):
    info = routing_info()
    if (not info["enabled"] or info["provider"] != "osrm" or
            (info["external_host"] and config.MATCH_PRIVATE_OSRM_HOST != info["external_host"])):
        raise HTTPException(503, "Shared rides require a configured private OSRM service.")
    try:
        with httpx.Client(trust_env=False, timeout=config.ROUTING_TIMEOUT_S) as client:
            return optimize(riders, shift, rules, Roads(client), manual=manual)
    except httpx.TimeoutException:
        raise HTTPException(504, "The road search timed out. Try again.") from None
    except httpx.HTTPError:
        raise HTTPException(503, UNAVAILABLE) from None
    except (KeyError, AttributeError, IndexError, ValueError, TypeError, OverflowError):
        raise HTTPException(502, "The router returned incomplete road data. Please retry.") from None
