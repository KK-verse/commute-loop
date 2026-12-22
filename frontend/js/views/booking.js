import * as L from "../vendor/leaflet.js";
import { api, session } from "../api.js";
import { DAYS, dayList, fmtTime, html, toast } from "../ui.js";
import { getPilot, matches, savedPoint } from "../noida.js";
import { createMap, placeMarker } from "../maps.js";
import { serviceAreas } from "../service-areas.js";
import { routePanel, routePreview } from "../route-preview.js";

const pickup = "Residential";
const office = "Corporate";

function picker(type, title, hint) {
  return html`<div class="book-picker ${type}">
    <label for="${type}">${title}</label>
    <input id="${type}" type="search" autocomplete="off" placeholder="${hint}" role="combobox"
      aria-autocomplete="list" aria-controls="${type}-options" aria-expanded="false">
    <div id="${type}-options" role="listbox" aria-label="${title}" hidden></div>
  </div>`;
}

// Search is entirely local. An uncommitted search never counts as a selected place.
function bindPicker(root, places, select, clear) {
  const input = root.querySelector("input");
  const list = root.querySelector("[role=listbox]");
  let index = -1, results = [];
  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function show(query) {
    results = places.filter(p => matches(p, query));
    index = -1;
    input.removeAttribute("aria-activedescendant");
    list.innerHTML = results.length ? results.map((p,i) => html`
      <button type="button" tabindex="-1" role="option" id="${input.id}-${i}" data-index="${i}">
        ${p.name}${p.name.startsWith("Sector ") ? "" : html`<small>Sector ${p.sector}</small>`}
      </button>`.s).join("") : "<p>No matching Noida locations</p>";
    list.hidden = false;
    list.scrollTop = 0;
    input.setAttribute("aria-expanded", "true");
  }
  input.onfocus = () => { input.select(); show(""); };
  input.onclick = () => { if (list.hidden) show(""); };
  input.oninput = () => { clear(); show(input.value); };
  input.onblur = close;
  list.onmousedown = e => e.preventDefault();
  list.onclick = e => {
    const option = e.target.closest("[data-index]");
    if (option) select(results[+option.dataset.index]);
  };
  input.onkeydown = e => {
    if (e.key === "Escape") close();
    if (e.key === "Enter") {
      e.preventDefault();
      if (!list.hidden && results.length) select(results[Math.max(index, 0)]);
    }
    if (["ArrowUp", "ArrowDown"].includes(e.key)) {
      e.preventDefault();
      if (list.hidden) show("");
      if (!results.length) return;
      index = Math.max(0, Math.min(results.length - 1, index + (e.key === "ArrowUp" ? -1 : 1)));
      [...list.children].forEach((el, i) => el.setAttribute("aria-selected", i === index));
      input.setAttribute("aria-activedescendant", list.children[index].id);
      list.children[index].scrollIntoView({ block: "nearest" });
    }
  };
  return place => { input.value = place.name; close(); };
}

export async function booking(me, config) {
  const [profile, pilot] = await Promise.all([api("/commuter/profile"), getPilot(config)]);
  const days = profile.working_days.length ? profile.working_days : [0, 1, 2, 3, 4];
  const title = profile.home ? "Edit your commute" : "Book a commute";
  return {
    title,
    html: html`<div class="booking">
      <header><div><span class="book-kicker">NOIDA PILOT</span><h1>${title}</h1><small class="muted">${profile.full_name} · ${location.host}</small></div>
        <a data-link href="/app">Cancel</a></header>
      <div class="book-grid">
        <form class="book-form">
          <div class="book-progress"><span></span><progress max="5" value="1"></progress></div>
          ${picker(pickup, "1. Residential pickup", "Search a sector or zone")}
          <button type="button" class="btn block" id="locate">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 0v4m0 16v4M0 12h4m16 0h4"/>
            </svg>Use my current location
          </button>
          <div class="book-position" role="status"></div>
          <button id="adjust" type="button" class="link" hidden>Adjust pickup pin</button>
          ${picker(office, "2. Corporate destination", "Search an office or sector")}
          <p class="book-note"></p>
          <fieldset><legend>3. Office hours · IST</legend>
            <div class="book-times">
              <label>Arrive by<input type="time" name="arrival" required value="${profile.arrival_time || "09:00"}"></label>
              <label>Leave at<input type="time" name="departure" required value="${profile.departure_time || "18:00"}"></label>
            </div>
          </fieldset>
          <fieldset><legend>4. Recurring days</legend>
            <div class="book-days">${DAYS.map((day,i) => html`
              <label class="chip"><input type="checkbox" name="day" value="${i}" ${days.includes(i) ? "checked" : ""}><span>${day}</span></label>`)}
            </div>
          </fieldset>
          <p role="alert"></p>
          <button class="btn block">Review commute →</button>
        </form>
        <section class="book-map" aria-label="Noida pilot locations">
          <div class="book-legend"><span class="Residential">Pickup</span><span class="Corporate">Office</span>
            <button type="button" class="link" id="show-all">All locations</button></div>
          <div class="book-canvas" aria-label="Interactive Noida map"></div>
          <div class="geo-alert" role="alert" hidden>Map tiles unavailable. You can still search by name.</div>
          <div class="book-hint" aria-live="polite"></div>
          ${routePanel}
        </section>
      </div>
      <dialog aria-labelledby="review-heading">
        <h2 id="review-heading">5. Review your commute</h2>
        <div class="book-summary"></div>
        <p class="small muted">${profile.home ? "This updates your recurring request." : "This submits a recurring request."} A ride is confirmed only after a match is accepted.</p>
        <p role="alert"></p>
        <div class="book-confirm"><button class="btn ghost" id="edit">Edit</button><button class="btn" id="confirm">Confirm request</button></div>
      </dialog>
    </div>`,
    mount: (host, _, go) => mountBooking(host, config, pilot, profile, go)
  };
}

function mountBooking(host, config, pilot, profile, go) {
  const { places } = pilot;
  const zones = serviceAreas(pilot);
  const find = selector => host.querySelector(selector);
  const form = find("form");
  const dialog = find("dialog");
  const status = find(".book-position");
  const hint = find(".book-hint");
  const adjust = find("#adjust");
  const locate = find("#locate");
  const error = find("form [role=alert]");
  const canvas = find(".book-canvas");
  const map = createMap(canvas, config.tiles);
  const route = routePreview(host, map, config.maps.routing);
  const markers = new Map();
  const inputs = {};
  const selected = {};
  let pin = null, accuracy = null, editing = false, disposed = false, generation = 0;
  const gps = L.layerGroup().addTo(map);
  let boundary, viewingAll = false;
  const all = places.map(p => p.point);
  const fit = points => map.fitBounds(points, { padding: [38, 45], maxZoom: 16, animate: false });
  for (const loc of [profile.home, profile.office]) {
    const place = places.find(p => p.name === loc?.label);
    if (place) selected[place.type] = place;
  }
  if (profile.home?.pickup_latitude != null) {
    pin = savedPoint(profile.home);
    accuracy = profile.home.accuracy_m;
  }
  const point = () => pin || selected[pickup]?.point;
  const pair = () => selected[pickup] && selected[office];
  const valid = () => selected[pickup] && zones.supports(selected[pickup], L.latLng(point()));
  function frame() {
    if (editing) map.fitBounds(boundary.getBounds(), { padding: [18, 20], animate: false });
    else if (pair() && valid() && !viewingAll) route.fit();
    else fit(all);
  }
  if (pair()) fit([point(), selected[office].point]);
  else fit(all);
  function update() {
    const step = !selected[pickup] ? 1 : !selected[office] ? 2 :
      !form.arrival.value || !form.departure.value || form.departure.value <= form.arrival.value ? 3 :
      !find("[name=day]:checked") ? 4 : 5;
    find(".book-progress span").textContent = "Step " + step + " of 5";
    find("progress").value = step;
    error.textContent = "";
    adjust.hidden = !selected[pickup];
    adjust.textContent = editing ? "Finish adjusting" : "Adjust pickup pin";
    find(".book-note").textContent = selected[office]?.note || "";
    const next = selected[pickup] ? office : pickup;
    for (const [place, marker] of markers) {
      const active = selected[place.type] === place;
      const draggable = active && place.type === pickup;
      marker.setLatLng(draggable ? point() : place.point);
      // Prioritize the next selectable category where nearby markers overlap.
      marker.setZIndexOffset(draggable ? 1500 : active ? 1200 : place.type === next ? 600 : 0);
      marker.getElement().classList.toggle("chosen", active);
      marker.getElement().setAttribute("aria-pressed", String(active));
      if (draggable) marker.dragging.enable();
      else marker.dragging?.disable();
    }
    boundary?.remove();
    if (editing) boundary = zones.layer(selected[pickup]).addTo(map);
    const showRoute = pair() && valid() && !editing;
    hint.hidden = !!showRoute;
    route.set(showRoute ? { from: point(), to: selected[office].point, days: [...form.querySelectorAll("[name=day]:checked")].map(x=>+x.value), home: selected[pickup].name, office: selected[office].name } : null);
    hint.textContent = editing ? "Drag the pin or tap inside the shaded area · " + zones.description(selected[pickup])
      : selected[pickup] && !valid() ? "Your saved pin is outside the current pilot area. Adjust it or choose another pickup."
      : selected[pickup] ? "Choose a blue office marker or search by name."
      : "Choose a green pickup marker or search by sector.";
  }
  function cancelLocation() {
    generation++;
    locate.disabled = false;
    gps.clearLayers();
    status.textContent = "";
    accuracy = null;
  }
  function choose(place, custom = null, fromGps = false) {
    viewingAll = false;
    if (place.type === pickup) {
      if (!fromGps) cancelLocation();
      pin = custom;
    }
    selected[place.type] = place;
    inputs[place.type](place);
    editing = false;
    update();
    frame();
  }
  function movePin(ll) {
    const zone = selected[pickup];
    if (!zones.supports(zone, ll)) {
      markers.get(zone).setLatLng(point());
      status.textContent = "Outside this zone. Keep your pin in the highlighted area.";
      editing = true;
      update();
      frame();
      return;
    }
    viewingAll = false;
    cancelLocation();
    pin = [ll.lat, ll.lng];
    editing = false;
    update();
    status.textContent = "Adjusted pickup in " + zone.name + ".";
    frame();
  }
  for (const type of [pickup, office]) {
    inputs[type] = bindPicker(find(".book-picker." + type), places.filter(p => p.type === type), choose, () => {
      delete selected[type];
      if (type === pickup) { pin = null; cancelLocation(); }
      editing = false;
      update();
      frame();
    });
  }
  for (const place of places) {
    const marker = placeMarker(place).bindTooltip(place.name, { direction: "top", offset: [0,-14] }).addTo(map);
    markers.set(place, marker);
    marker.on("click", event => {
      marker.closeTooltip();
      // On touch screens a tap near the pin can land inside its expanded target.
      // During adjustment use the actual tap, even when a marker intercepted it.
      if (editing && event.originalEvent?.type === "click") {
        movePin(map.mouseEventToLatLng(event.originalEvent));
      } else if (selected[pickup] !== place) choose(place);
    });
    marker.on("dragstart", () => route.set(null));
    marker.on("dragend", () => movePin(marker.getLatLng()));
  }
  map.on("click", e => { if (editing) movePin(e.latlng); });
  adjust.onclick = () => {
    viewingAll = false;
    editing = !editing;
    update();
    frame();
    canvas.scrollIntoView({ block: "center", behavior: "instant" });
  };
  find("#show-all").onclick = () => { viewingAll = true; editing = false; update(); fit(all); };
  for (const place of Object.values(selected)) inputs[place.type](place);
  if (pin) status.textContent = "Saved pickup pin in " + selected[pickup].name + ".";
  update();
  form.oninput = event => { if (event.target.type !== "search") update(); };
  const observer = new ResizeObserver(() => { map.invalidateSize(); frame(); });
  observer.observe(canvas);

  locate.onclick = () => {
    cancelLocation();
    const request = generation;
    const fallback = " Select a Noida pickup manually.";
    if (!window.isSecureContext || !navigator.geolocation) {
      status.textContent = "Location is unavailable. Use HTTPS or localhost." + fallback;
      return;
    }
    locate.disabled = true;
    status.textContent = "Checking your position once…";
    function failed(err) {
      if (disposed || request !== generation) return;
      locate.disabled = false;
      status.textContent = (err.code === 1 ? "Location permission denied." : "Position unavailable.") + fallback;
    }
    try {
      navigator.geolocation.getCurrentPosition(({ coords }) => {
        if (disposed || request !== generation) return;
        locate.disabled = false;
        const here = L.latLng(coords.latitude, coords.longitude);
        const candidates = places.filter(p => p.type === pickup)
          .sort((a,b) => here.distanceTo(a.point) - here.distanceTo(b.point));
        const nearest = candidates.find(p => zones.supports(p, here));
        const precision = "Accuracy ±" + Math.ceil(coords.accuracy) + " m.";
        if (!nearest) {
          status.textContent = "The pilot is limited to selected Noida pickup zones. " + precision +
            (here.distanceTo(candidates[0].point) < 3000 ? " Nearest zone: " + candidates[0].name + "." : "") + fallback;
          frame();
          return;
        }
        L.circle(here, { radius: coords.accuracy, weight: 1, color: "#6643ad", interactive: false }).addTo(gps);
        L.circleMarker(here, { radius: 8, color: "#6643ad", fillOpacity: 1, interactive: false }).addTo(gps);
        L.tooltip({ permanent: true, direction: "bottom", offset: [0,18] })
          .setLatLng(here).setContent("You · " + precision).addTo(gps);
        if (coords.accuracy > 150) {
          map.setView(here, 15);
          status.textContent = precision + " Check your position near " + nearest.name + "." + fallback;
          return;
        }
        accuracy = coords.accuracy;
        choose(nearest, [here.lat, here.lng], true);
        if (!pair()) map.setView(here, 16);
        status.textContent = "Nearest pickup: " + nearest.name + ". " + precision + " Check your pin before confirming.";
      }, failed, { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 });
    } catch (e) { failed(e); }
  };

  function payload(place) {
    return { label: place.name, address: place.name + ", Noida", latitude: place.point[0], longitude: place.point[1] };
  }
  let requestBody;
  form.onsubmit = event => {
    event.preventDefault();
    if (!pair()) {
      error.textContent = "Choose a listed pickup and office using search or the map.";
      find(selected[pickup] ? "#Corporate" : "#Residential").focus();
      return;
    }
    if (!valid()) {
      error.textContent = "Adjust your pickup inside the selected Noida service area.";
      return;
    }
    if (form.departure.value <= form.arrival.value) {
      error.textContent = "Return departure must be later than office arrival.";
      return;
    }
    const days = [...form.querySelectorAll("[name=day]:checked")].map(el => +el.value);
    if (!days.length) { error.textContent = "Select at least one travel day."; return; }
    if (locate.disabled) status.textContent = "";
    generation++;
    locate.disabled = false;
    editing = false;
    update();
    frame();
    const home = payload(selected[pickup]);
    if (pin) Object.assign(home, { pickup_latitude: pin[0], pickup_longitude: pin[1], accuracy_m: accuracy });
    const { full_name, company_name, preferred_vehicle, max_extra_minutes, prefers_fixed_group, accepts_alternative_matches } = profile;
    requestBody = { preserve_bookings:true, expected_request:profile.request_id ?? null, expected_update:profile.request_update ?? null, full_name, company_name, city: "Noida", home, office: payload(selected[office]),
      preferred_vehicle, max_extra_minutes, prefers_fixed_group, accepts_alternative_matches,
      arrival_time: form.arrival.value, departure_time: form.departure.value, working_days: days };
    find(".book-summary").innerHTML = html`
      <p class="Residential">${home.label}${pin ? " · custom pin" : ""}</p>
      <p class="Corporate">${selected[office].name} · Sector ${selected[office].sector}</p>
      <p>${selected[office].note}</p>
      <p>Arrive by ${fmtTime(form.arrival.value)} · Leave at ${fmtTime(form.departure.value)} IST</p>
      <p>${dayList(days)}</p>
      ${profile.request_id ? html`<p>Only unassigned trips change. Proposed and confirmed rides keep their original dates, stops and fares. Cancel those rides separately in My Commute to change them.</p>` : ""}`.s;
    find("dialog [role=alert]").textContent = "";
    dialog.showModal();
  };
  const confirm = find("#confirm");
  const edit = find("#edit");
  edit.onclick = () => dialog.close();
  dialog.oncancel = e => { if (confirm.disabled) e.preventDefault(); };
  confirm.onclick = async () => {
    confirm.disabled = edit.disabled = true;
    confirm.textContent = "Saving…";
    try {
      await api("/commuter/onboarding", { method: "PUT", body: requestBody });
      if (disposed) return;
      dialog.close();
      session.setUser({ ...session.user, onboarding_complete: true });
      toast("Recurring commute request saved.");
      go("/app/commute", true);
    } catch (e) {
      find("dialog [role=alert]").textContent = e.message;
      confirm.disabled = edit.disabled = false;
      confirm.textContent = "Confirm request";
    }
  };
  return () => {
    disposed = true;
    route.dispose();
    observer.disconnect();
    map.remove();
  };
}
