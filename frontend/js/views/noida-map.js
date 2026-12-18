import * as L from "../vendor/leaflet.js";
import { html, logo } from "../ui.js";
import { createMap, placeMarker } from "../maps.js";
import { matches } from "../noida.js";

export function mountMap(app, tiles, { places }) {
  app.innerHTML = html`
    <main class="geo" id="main">
      <header>${logo()}<a href="/" data-link>← Home</a></header>
      <section aria-label="Noida locations">
        <div class="geo-tools">
          <h1>Noida map</h1>
          <input type="search" placeholder="Search by name or sector" aria-label="Search by name or sector">
          <div class="geo-filters" role="group" aria-label="Location type">
            ${["All", "Corporate", "Residential"].map(type => html`
              <button data-type="${type}">${type}</button>`)}
          </div>
          <small role="status"></small>
        </div>
        <div class="geo-results" aria-label="Location results"></div>
        <div class="geo-stage">
          <div class="geo-map" aria-label="Interactive map of Noida"></div>
          <div class="geo-actions"><button id="fit">Reset view</button><button id="expand">Fullscreen</button></div>
          <div class="geo-alert" role="alert" hidden>Some map tiles failed to load. Check your connection.</div>
        </div>
      </section>
    </main>`.s;

  const root = app.querySelector(".geo");
  const find = selector => root.querySelector(selector);
  const canvas = find(".geo-map");
  const map = createMap(canvas, tiles);

  const markers = L.featureGroup().addTo(map);
  const input = find("input");
  const results = find(".geo-results");
  const filters = root.querySelectorAll("[data-type]");
  let type = "All";

  function fit() {
    map.closePopup();
    const bounds = markers.getBounds();
    if (bounds.isValid()) map.fitBounds(bounds, {
      paddingTopLeft: [45, 72], paddingBottomRight: [35, 45], maxZoom: 16, animate: false
    });
  }

  function refresh() {
    markers.clearLayers();
    results.replaceChildren();
    filters.forEach(button => button.setAttribute("aria-pressed", button.dataset.type === type));
    const query = input.value;
    for (const place of places) {
      if (type !== "All" && type !== place.type) continue;
      const sector = "Sector " + place.sector;
      if (!matches(place, query)) continue;
      const detail = [place.type, place.name === sector ? "" : sector, place.note].filter(Boolean).join(" · ");
      const label = html`<strong>${place.name}</strong><small>${detail}</small>`.s;
      const marker = placeMarker(place).bindPopup(label, { maxWidth: 210, autoPanPaddingTopLeft: [15, 65] });
      markers.addLayer(marker);
      const row = document.createElement("button");
      row.className = place.type;
      row.innerHTML = label;
      row.onclick = () => {
        map.setView(place.point, 17, { animate: false });
        marker.openPopup();
      };
      results.append(row);
    }
    const count = results.childElementCount;
    find("[role=status]").textContent = count ? count + (count === 1 ? " location" : " locations") : "No locations found. Try another name or sector.";
    results.scrollTop = 0;
    fit();
  }
  filters.forEach(button => button.onclick = () => {
    type = button.dataset.type;
    refresh();
  });
  input.oninput = refresh;
  find("#fit").onclick = fit;
  const expand = find("#expand");
  const stage = find(".geo-stage");
  function sync() {
    expand.textContent = document.fullscreenElement === stage || stage.classList.contains("expanded")
      ? "Exit fullscreen" : "Fullscreen";
  }
  expand.onclick = async () => {
    if (document.fullscreenElement === stage) return document.exitFullscreen();
    if (!stage.classList.contains("expanded") && document.fullscreenEnabled) {
      try { await stage.requestFullscreen(); return; } catch { /* Use viewport fallback. */ }
    }
    stage.classList.toggle("expanded");
    sync();
  };
  function escape(event) {
    if (event.key === "Escape") { stage.classList.remove("expanded"); sync(); }
  }
  document.addEventListener("fullscreenchange", sync);
  document.addEventListener("keydown", escape);
  const observer = new ResizeObserver(() => {
    map.invalidateSize();
    if (!find(".leaflet-popup")) fit();
  });
  observer.observe(canvas);
  refresh();
  return () => {
    observer.disconnect();
    document.removeEventListener("fullscreenchange", sync);
    document.removeEventListener("keydown", escape);
    map.remove();
  };
}
