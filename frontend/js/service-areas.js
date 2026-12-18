import * as L from "./vendor/leaflet.js";

// Match the server's inclusive ray-crossing rule, including ring boundaries.
// GeoJSON positions are [longitude, latitude].
function ring({lat: y, lng: x}, points) {
  let inside = false;
  for (let i = 1; i < points.length; i++) {
    const [a,b] = points[i-1], [c,d] = points[i];
    if (Math.min(a,c) <= x && x <= Math.max(a,c) && Math.min(b,d) <= y && y <= Math.max(b,d)
        && Math.abs((x-a)*(d-b) - (y-b)*(c-a)) < 1e-13) return 2;
    if ((b > y) !== (d > y) && x < a + (c-a)*(y-b)/(d-b)) inside = !inside;
  }
  return Number(inside);
}

export function covers(point, geometry) {
  return geometry.coordinates.some(([outer, ...holes]) =>
    ring(point, outer) && !holes.some(hole => ring(point, hole) === 1));
}

export function serviceAreas({ areas, fallback_radius_m: radius }) {
  const shapes = new Map(areas.features.map(f => [f.properties.name, f.geometry]));
  const style = { color: "#14754c", fillOpacity: 0.14, weight: 2, interactive: false };
  return {
    supports(place, point) {
      const shape = shapes.get(place.name);
      return covers(point, shapes.get("Noida")) &&
        (shape ? covers(point, shape) : point.distanceTo(place.point) <= radius);
    },
    layer(place) {
      const shape = shapes.get(place.name);
      return shape ? L.geoJSON(shape, { style, interactive: false }) :
        L.circle(place.point, { ...style, radius });
    },
    description(place) {
      return shapes.has(place.name) ? "OSM residential area" : radius + " m pilot radius";
    }
  };
}
