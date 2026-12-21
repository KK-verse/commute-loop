import { api } from "../api.js";
import { dayList, fmtTime, html } from "../ui.js";
import { getPilot, savedPoint } from "../noida.js";
import { createMap, placeMarker } from "../maps.js";
import { routePanel, routePreview } from "../route-preview.js";

export async function commute(me, config) {
  const [p, { places }] = await Promise.all([api("/commuter/profile"), getPilot(config)]);
  if (!p.home || !p.office) return {
    title: "My Commute",
    html: html`<div class="card empty"><h2>No Noida commute yet</h2><a class="btn" href="/app/book" data-link>Book a commute</a></div>`
  };
  const endpoints = [p.home, p.office].map(loc => ({
    place: places.find(place => place.name === loc.label), point: savedPoint(loc)
  }));
  const row = (key, value) => html`<div><div class="small muted">${key}</div><strong>${value}</strong></div>`;
  return {
    title: "My Commute",
    html: html`<header><h1>My commute</h1><p>Noida · Recurring request saved</p></header>
      <div class="cols">
        <div class="card stack">
          ${row("Residential pickup", p.home.label + (p.home.pickup_latitude != null ? " · custom pin" : ""))}
          ${row("Corporate destination", p.office.address)}
          ${endpoints[1].place.note ? html`<small>${endpoints[1].place.note}</small>` : ""}
          ${row("Office hours · IST", fmtTime(p.arrival_time) + " – " + fmtTime(p.departure_time))}
          ${row("Travel days", dayList(p.working_days))}
          <a class="btn" href="/app/book" data-link>Edit my commute</a>
          <a class="link" href="/app/schedule" data-link>View schedule</a>
        </div>
        <div class="saved-map">
          <div class="book-legend"><span class="Residential">Pickup</span><span class="Corporate">Office</span></div>
          <div class="book-canvas" aria-label="Saved Noida commute"></div>
          <div class="geo-alert" role="alert" hidden>Map tiles unavailable. Check your connection.</div>
          ${routePanel}
        </div>
      </div>`,
    mount(host) {
      const canvas = host.querySelector(".book-canvas");
      const map = createMap(canvas, config.tiles);
      const route = routePreview(host, map, config.maps.routing);
      route.set({ from: endpoints[0].point, to: endpoints[1].point, days:p.working_days, home: p.home.label, office: p.office.label });
      for (const {place, point} of endpoints) {
        placeMarker(place, point).bindPopup(place.name).addTo(map).getElement().classList.add("chosen");
      }
      const observer = new ResizeObserver(() => { map.invalidateSize(); route.fit(); });
      observer.observe(canvas);
      return () => { observer.disconnect(); route.dispose(); map.remove(); };
    }
  };
}
