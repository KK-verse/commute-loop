"""Audit the demonstration routes against OSM way segments in the private router's source PBF."""
import json
import sys
from pathlib import Path

import httpx
import osmium
from shapely import LineString, STRtree
from shapely.geometry import Point

places = json.loads((Path(__file__).resolve().parents[1] / "backend/app/noida.json").read_text())
pairs = [("Sector 107", "Windsor Grand"), ("Sector 137", "HCLTech Corporate Campus"),
         ("Sector 93A", "Candor TechSpace"), ("Sector 104", "Advant Navis Business Park")]
points = {p["name"]: list(reversed(p["point"])) for p in places}
# This local equirectangular scaling is used only for verifying map alignment.
def xy(x, y):
    return x * 97800, y * 110900


roads = []
ways = osmium.FileProcessor(sys.argv[1]).with_locations()
ways.with_filter(osmium.filter.EntityFilter(osmium.osm.WAY)).with_filter(osmium.filter.KeyFilter("highway"))
for way in ways:
    coords = [xy(n.lon, n.lat) for n in way.nodes if n.location.valid()]
    if len(coords) > 1:
        roads.append(LineString(coords))
tree = STRtree(roads)

with httpx.Client(base_url="http://127.0.0.1:5005", trust_env=False) as client:
    for home, office in pairs:
        for start, end in ((home, office), (office, home)):
            coords = ";".join(f"{points[key][0]:.7f},{points[key][1]:.7f}" for key in (start, end))
            data = client.get("/route/v1/driving/" + coords, params={
                "overview": "full", "geometries": "geojson", "radiuses": "150;150", "generate_hints": "false"
            }).raise_for_status().json()["routes"][0]
            path = LineString([xy(*p) for p in data["geometry"]["coordinates"]])
            # Check vertices and sample all segments at intervals of at most ten metres.
            samples = [Point(p) for p in path.segmentize(10).coords]
            error = max(s.distance(roads[tree.nearest(s)]) for s in samples)
            print(start, "->", end, data["distance"], "m", data["duration"], "s", len(path.coords),
                  "vertices", len(samples), "samples", round(error, 2), "m max offset")
            if error > 2:
                raise ValueError("Check map extract/version or route geometry.")
