import * as L from "./vendor/leaflet.js";
import { esc } from "./ui.js";

const osm = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const attribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>';

export function createMap(canvas, tiles = {}) {
  const map = L.map(canvas, { zoomSnap: 0.25, zoomAnimation: false });
  const alert = canvas.parentElement.querySelector(".geo-alert");
  const custom = tiles.url?.startsWith("https://") && tiles.credit;
  L.tileLayer(custom ? tiles.url : osm, {
    attribution: custom ? esc(tiles.credit) + " · " + attribution : attribution,
    maxZoom: 19, updateWhenIdle: true, referrerPolicy: "strict-origin-when-cross-origin"
  }).on("loading", () => alert.hidden = true)
    .on("tileerror", () => alert.hidden = false).addTo(map);
  return map;
}

export function placeMarker(place, point = place.point) {
  const marker = L.marker(point, {
    title: place.name, riseOnHover: true,
    icon: L.divIcon({ className: "geo-pin " + place.type, iconSize: [19, 19] })
  });
  marker.on("add", () => marker.getElement().setAttribute("aria-label", place.name));
  return marker;
}
