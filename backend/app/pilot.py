"""Noida service catalogue, pin validation and query scope for pilot data."""
import json
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from sqlalchemy import select

from . import config
from .models import CommuteRequest, MatchGroup, RecurringPlan, SavedLocation, TripInstance

PLACES = json.loads(Path(__file__).with_name("noida.json").read_text(encoding="utf-8"))
PICKUPS = {p["name"]: p for p in PLACES if p["type"] == "Residential"}
OFFICES = {p["name"]: p for p in PLACES if p["type"] == "Corporate"}
AREAS = json.loads(Path(__file__).with_name("areas.geojson").read_text(encoding="utf-8"))
POLYGONS = {f["properties"]["name"]: f["geometry"]["coordinates"] for f in AREAS["features"]}
POOL_VERSION = "osrm-pool-v1"
SEED_VERSION = "noida-seed-v1"


def distance_m(point, reference):
    lat, lng = map(radians, point)
    lat0, lng0 = map(radians, reference)
    h = sin((lat - lat0) / 2)**2 + cos(lat) * cos(lat0) * sin((lng - lng0) / 2)**2
    return 12_742_000 * asin(sqrt(min(1, h)))


def address(place):
    sector = "Sector " + place["sector"]
    return ", ".join(dict.fromkeys([place["name"], sector, "Noida"]))


def _ring(point, ring):
    """Ray crossing on local GeoJSON rings. 0 = outside, 1 = inside, 2 = edge."""
    y, x = point  # App coordinates are lat/lon, GeoJSON is lon/lat.
    inside = False
    for (a, b), (c, d) in zip(ring, ring[1:]):
        if (min(a, c) <= x <= max(a, c) and min(b, d) <= y <= max(b, d)
                and abs((x-a)*(d-b) - (y-b)*(c-a)) < 1e-13):
            return 2
        if (b > y) != (d > y) and x < a + (c-a) * (y-b) / (d-b):
            inside = not inside
    return int(inside)


def covers(point, polygons):
    return any(_ring(point, outer) and not any(_ring(point, hole) == 1 for hole in holes)
               for outer, *holes in polygons)


def supports_pickup(point, name):
    if name not in PICKUPS or not covers(point, POLYGONS["Noida"]):
        return False
    if name in POLYGONS:
        return covers(point, POLYGONS[name])
    return distance_m(point, PICKUPS[name]["point"]) <= config.PILOT_FALLBACK_RADIUS_M


if not all(supports_pickup(p["point"], name) for name, p in PICKUPS.items()) or not all(
        covers(p["point"], POLYGONS["Noida"]) for p in OFFICES.values()):
    raise RuntimeError("A pilot reference lies outside its configured Noida service area.")


def validate_location(location, catalogue):
    place = catalogue.get(location.label)
    if not place or distance_m((location.latitude, location.longitude), place["point"]) > 1:
        raise ValueError("Choose a listed Noida location with its original reference coordinates.")
    lat, lng = location.pickup_latitude, location.pickup_longitude
    if lat is not None or lng is not None:
        if catalogue is not PICKUPS or lat is None or lng is None:
            raise ValueError("Only a residential pickup can have an adjusted pin. Supply both coordinates.")
        if not supports_pickup((lat, lng), place["name"]):
            raise ValueError("Move the pickup inside the highlighted Noida service area.")
    # Store canonical data even if a client submits an unrelated address or provider ID.
    location.latitude, location.longitude = place["point"]
    location.address = address(place)
    location.geocode_source = "noida"
    location.place_id = None
    location.pickup_label = "Adjusted pickup" if lat is not None else None
    location.confirmed = True
    return location


# Only the server writes the new source tag. Old real locations and their related
# requests, plans and trips stay intact, even after their owner books in Noida.
def pilot_locations():
    return select(SavedLocation.id).where(SavedLocation.geocode_source == "noida")


def pilot_request():
    return (CommuteRequest.home_location_id.in_(pilot_locations()) &
            CommuteRequest.office_location_id.in_(pilot_locations()))


def pilot_plan():
    return RecurringPlan.request_id.in_(select(CommuteRequest.id).where(pilot_request()))


def pilot_trip():
    return TripInstance.plan_id.in_(select(RecurringPlan.id).where(pilot_plan()))


def pilot_group():
    return ((MatchGroup.is_demo.is_(True) & (MatchGroup.engine_version == SEED_VERSION)) |
            ((MatchGroup.is_demo.is_(False) | (MatchGroup.engine_version == POOL_VERSION)) & MatchGroup.id.in_(
                select(TripInstance.match_group_id).where(pilot_trip(), TripInstance.match_group_id.is_not(None)))))


def pilot_assignment():
    from .models import DriverAssignment
    return DriverAssignment.match_group_id.in_(select(MatchGroup.id).where(pilot_group()))
