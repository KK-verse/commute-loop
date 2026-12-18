"""Clip a regional OSM PBF with a margin around Noida. Requires pyosmium (pip install osmium)."""
import sys

import osmium

source, target = sys.argv[1:]
roads = set()
with osmium.BackReferenceWriter(target, source, remove_tags=False) as writer:
    objects = osmium.FileProcessor(source).with_locations("sparse_mem_array")
    objects.with_filter(osmium.filter.EntityFilter(osmium.osm.WAY | osmium.osm.RELATION))
    for obj in objects:
        if obj.is_way():
            # Keep complete ways crossing the margin, including named residential areas.
            for n in obj.nodes:
                if n.location.valid() and 77.27 <= n.lon <= 77.56 and 28.36 <= n.lat <= 28.625:
                    writer.add_way(obj)
                    roads.add(obj.id)
                    break
        elif any(m.type == "w" and m.ref in roads for m in obj.members):
            if obj.tags.get("type") in ("restriction", "multipolygon", "boundary", "connectivity", "route") or "restriction" in obj.tags:
                writer.add_relation(obj)
print(len(roads), "ways in clip before reference completion")
