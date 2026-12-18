"""Generate the reviewed pilot polygons from the OSM clip. Requires osmium and shapely."""
import json
import sys
from pathlib import Path

import osmium
from shapely.geometry import Point, shape

# Use only the reviewed residential component containing the listed pickup.
# A similarly named polygon elsewhere is not a reason to expand service.
SOURCES = {
    "relation/18814682": "Noida",
    "way/68791348": "Sector 44", "way/71865999": "Sector 45", "way/68775365": "Sector 46",
    "way/296352012": "Sector 93A", "way/170566145": "Sector 93B", "way/68789822": "Sector 100",
    "way/170571037": "Sector 107", "way/170571038": "Sector 137", "way/170571041": "Sector 143",
}
APP = Path(__file__).resolve().parents[1] / "backend" / "app"
places = json.loads((APP / "noida.json").read_text(encoding="utf-8"))
factory = osmium.geom.GeoJSONFactory()
features = []
objects = osmium.FileProcessor(sys.argv[1]).with_areas()
for area in objects.with_filter(osmium.filter.EntityFilter(osmium.osm.AREA)):
    key = ("way/" if area.from_way() else "relation/") + str(area.orig_id())
    if key not in SOURCES:
        continue
    name = SOURCES[key]
    tag, value = ("boundary", "administrative") if name == "Noida" else ("landuse", "residential")
    if area.tags.get("name") != name or area.tags.get(tag) != value:
        raise ValueError(f"Recheck OSM tags for {key}")
    geometry = json.loads(factory.create_multipolygon(area))
    geom = shape(geometry)
    points = [Point(*reversed(p["point"])) for p in places if name in ("Noida", p["name"])]
    if not geom.is_valid or not points or not all(geom.covers(p) for p in points):
        raise ValueError(f"Recheck reference coordinates for {name}")
    features.append({"type": "Feature", "properties": {"name": name, "osm": key, tag: value}, "geometry": geometry})

if len(features) != len(SOURCES):
    raise ValueError("Incomplete extract. Check all reviewed OSM IDs before updating the catalogue.")
data = {"type": "FeatureCollection", "attribution": "© OpenStreetMap contributors, ODbL 1.0",
        "license": "https://www.openstreetmap.org/copyright", "features": features}
(APP / "areas.geojson").write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
