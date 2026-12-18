import { api } from "./api.js";

// Both map views and driver setup share the server's validated pilot catalogue.
export async function getPilot(config) {
  if (!config.pilot) Object.assign(config, await api("/config"));
  if (!config.pilot?.places?.length) throw new Error("Noida locations are unavailable. Please try again.");
  return config.pilot;
}

const normalize = text => text.toLowerCase().replace(/[\s-]/g, "");
export const matches = (place, query) =>
  normalize(place.name + " Sector " + place.sector).includes(normalize(query));

export function savedPoint(location) {
  return location.pickup_latitude == null
    ? [location.latitude, location.longitude]
    : [location.pickup_latitude, location.pickup_longitude];
}
