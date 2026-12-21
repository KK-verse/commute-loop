import { farePanel } from "./views/finance.js";
import * as L from "./vendor/leaflet.js";
import { createMap } from "./maps.js";
import { $$, fmtDate, fmtTime, html } from "./ui.js";

const km = m => (m / 1000).toFixed(2) + " km";
const min = s => (s / 60).toFixed(1) + " min";
const factors = { T: "Timing", R: "Route overlap", D: "Detour", P: "Pickup proximity", W: "Wait" };
const labels = { pickup: "Pickup", dropoff: "Drop-off", start: "Driver start", end: "Driver finish" };
export const stages = { proposed: "Awaiting admin review", approved: "Awaiting rider responses", confirmed: "Confirmed" };
const names = o => o.riders.map(r => r.name.split(" ")[0]).join(" · ");

export function sharedRide(o, myTrip = null, actions = "") {
  const mine = o.riders.find(r => r.trip === myTrip);
  const changes = o.riders.filter(r=>o.revisions?.[r.trip] && (!mine || r.trip === myTrip));
  return html`<section class="shared" data-ride="${o.fingerprint}">
    <div class="row spread wrap shared-heading">
      <div><h3>${mine ? "Your shared ride" : names(o)}</h3>
        <div class="small muted">${fmtDate(o.day)} · ${o.direction === "morning" ? "To office" : "Homebound"} · ${o.riders.length}/${o.capacity} seats · ${o.capacity - o.riders.length} free</div>
      </div>
      <div class="row wrap">${o.status ? html`<span class="badge ${o.status === "confirmed" ? "green" : "orange"}">${stages[o.status]}</span>` : ""}
        <strong class="ride-score">${o.score.toFixed(1)}<small> / 100 match</small></strong></div>
    </div>
    ${mine ? html`<div class="ride-personal"><b>Pickup ${fmtTime(mine.pickup)}</b><b>${o.direction === "morning" ? "Office" : "Home"} ${fmtTime(mine.arrival)}</b><span>+${min(mine.extra_s)} · +${km(mine.extra_m)}</span></div>` : ""}
    ${changes.length ? html`<div class="ride-note"><b>${o.status==="confirmed" ? "Agreed changes" : "Revised terms for this ride only"}</b>
      ${changes.map(r=>html`<p><strong>${r.name}</strong> · ${o.revisions[r.trip].join(" · ")}.</p>`)}
      ${o.status==="confirmed" ? "" : "Each affected rider must explicitly agree. Declining releases the group."}</div>` : ""}
    ${mine ? html`<strong>${mine.origin} → ${mine.destination}</strong>` : ""}
    ${mine ? farePanel(o,myTrip) : ""}
    ${actions}
    <div class="ride-split">
      <div class="ride-visual">
        <div class="ride-map" aria-label="Shared road route with numbered stops"></div>
        <div class="geo-alert" role="alert" hidden>Map tiles unavailable. The stop list is still available.</div>
        <div class="ride-summary">
          <div><b>${km(o.distance_m)}</b><span>Road distance</span></div>
          <div><b>${min(o.driving_s)}</b><span>Driving</span></div>
          <div><b>${min(o.duration_s)}</b><span>With stops</span></div>
        </div>
      </div>
      <ol class="ride-sequence">${o.stops.map((s, i) => html`<li>
        <button class="ride-number ${s.type}" data-stop="${i}" aria-label="Show stop ${i+1} on map">${i+1}</button>
        <div><span>${labels[s.type]}${s.trip ? " · " + (myTrip === s.trip ? "You" : s.name.split(" ")[0]) : ""}</span><strong>${s.label}</strong></div>
        <time>${fmtTime(s.eta)}</time></li>`)}</ol>
    </div>
    <div class="ride-source">${o.demo ? "Demo commuters · " : ""}OSRM road network · IST · No live traffic</div>
    ${mine ? "" : farePanel(o,myTrip)}
    <p class="ride-why">${o.reason}</p>
    <details class="ride-breakdown"><summary>Score and individual detours</summary>
      <div class="ride-factors">${Object.entries(factors).map(([k,label]) => html`<div><span>${label}</span><b>${Math.round(o.components[k]*100)}%</b> · ${Math.round(o.weights[k]*100)}% weight</div>`)}</div>
      ${o.riders.map(r => html`<div class="ride-details"><strong>${r.name} · ${r.origin} → ${r.destination}</strong>
      <p>Solo ${km(r.solo_m)} · ${min(r.solo_s)} &nbsp; / &nbsp; Shared ${km(r.ride_m)} · ${min(r.ride_s)}</p>
      <p>Extra ${km(r.extra_m)} · ${min(r.extra_s)} &nbsp; / &nbsp; ${o.direction === "morning" ? "Early arrival" : "Wait"} ${min(r.wait_s)}</p></div>`)}
    </details>
  </section>`;
}

export function mountRideMaps(host, options, tiles) {
  const byId = new Map(options.filter(Boolean).map(o => [o.fingerprint, o]));
  const clean = [];
  for (const node of $$("[data-ride]", host)) {
    const o = byId.get(node.dataset.ride);
    if (!o) continue;
    const map = createMap(node.querySelector(".ride-map"), tiles);
    const casing = L.geoJSON(o.geometry, {style:{ color:"#fff", weight:9 }, interactive:false}).addTo(map);
    const line = L.geoJSON(o.geometry, {style:{color:"#155de1", weight:5, smoothFactor:0}, interactive:false}).addTo(map);
    line.bringToFront();
    const bounds = casing.getBounds();
    const groups = new Map();
    o.stops.forEach((s,i) => {
      const key = [s.lat,s.lng].join();
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(i);
      bounds.extend([s.lat,s.lng]);
    });
    const markers = [], pins = [];
    for (const indices of groups.values()) {
      const s = o.stops[indices[0]];
      const label = indices.map(i => i+1).join("·");
      const title = indices.map(i => (i+1) + ". " + o.stops[i].name + " · " + o.stops[i].label + " · " + fmtTime(o.stops[i].eta)).join("\n");
      const popup = document.createElement("div");
      popup.textContent = title;
      popup.style.whiteSpace = "pre-line";
      const marker = L.marker([s.lat,s.lng], {
        title, riseOnHover: true,
        icon: L.divIcon({className:"ride-pin ride-number " + s.type, html:label, iconSize:[Math.max(28, label.length*9+12),28]})
      }).addTo(map).bindPopup(popup);
      pins.push({marker, width:marker.options.icon.options.iconSize[0]});
      for (const i of indices) markers[i] = marker;
    }
    // Shift only the label. A leader keeps the actual stop identifiable at overview zoom.
    const leaders = L.layerGroup().addTo(map);
    function placeLabels() {
      leaders.clearLayers();
      const occupied = [], size = map.getSize();
      for (const {marker,width} of pins) {
        const point = map.latLngToContainerPoint(marker.getLatLng());
        let dx = 0, dy = 0;
        const offsets = [[0,0],[0,34],[0,-34],[-35,0],[35,0],[35,34],[-35,34],[-35,-34],[35,-34],[0,68],[0,-68]];
        for (const [x,y] of offsets) {
          const cx=point.x+x, cy=point.y+y;
          if (cx<width/2 || cy<15 || cx>size.x-width/2 || cy>size.y-22 ||
              (cx<57 && cy<96) || (cx>size.x-105 && cy<58)) continue;
          if (occupied.some(p=>Math.abs(p.x-cx)<(width+p.width)/2+3 && Math.abs(p.y-cy)<31)) continue;
          dx=x; dy=y;
          break;
        }
        occupied.push({x:point.x+dx,y:point.y+dy,width});
        const el=marker.getElement();
        if (el) { el.style.marginLeft=(dx-width/2)+"px"; el.style.marginTop=(dy-14)+"px"; }
        if (dx || dy) {
          const pin=marker.getLatLng(), label=map.containerPointToLatLng(point.add([dx,dy]));
          const style={color:"#16243f",weight:1.5,interactive:false};
          L.polyline([pin,label],style).addTo(leaders);
          L.circleMarker(pin,{...style,radius:3,fillColor:"#fff",fillOpacity:1}).addTo(leaders);
        }
      }
    }
    map.on("moveend",placeLabels);
    const fit = () => {
      map.fitBounds(bounds, {padding:[38,40], maxZoom:16, animate:false});
      placeLabels();
    };
    fit();
    for (const b of $$("[data-stop]", node)) b.onclick = () => {
      const marker = markers[Number(b.dataset.stop)];
      map.setView(marker.getLatLng(), Math.max(16,map.getZoom()));
      marker.openPopup();
    };
    const reset = L.control({position:"topright"});
    reset.onAdd = () => {
      const button = L.DomUtil.create("button", "ride-reset");
      button.textContent = "Fit route";
      L.DomEvent.disableClickPropagation(button);
      button.onclick = () => { map.closePopup(); fit(); };
      return button;
    };
    reset.addTo(map);
    const observer = new ResizeObserver(() => { map.invalidateSize(); fit(); });
    observer.observe(map.getContainer());
    clean.push(() => { observer.disconnect(); map.remove(); });
  }
  return () => clean.forEach(fn => fn());
}
