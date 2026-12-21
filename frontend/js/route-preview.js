import {cash} from "./views/finance.js";
import * as L from "./vendor/leaflet.js";
import { api } from "./api.js";
import { html } from "./ui.js";

export const routePanel = html`<section class="road-preview" aria-label="Driving route" hidden>
  <div class="road-top">
    <strong class="road-metrics"></strong>
    <div class="road-switch" role="group" aria-label="Travel direction">
      <button type="button" data-drive="outbound" aria-pressed="true">To office</button>
      <button type="button" data-drive="return" aria-pressed="false">Return</button>
    </div>
  </div>
  <div class="road-pair"></div>
  <div class="road-cost"></div>
  <div class="road-detail" role="status"></div>
  <button type="button" class="road-retry" hidden>Retry route</button>
</section>`;

const coordinates = ([latitude, longitude]) => ({ latitude, longitude });

// One controller per mounted view. Its two-direction cache never leaves the page.
export function routePreview(host, map, routing) {
  const panel = host.querySelector(".road-preview");
  const names = panel.querySelector(".road-pair");
  const metrics = panel.querySelector(".road-metrics");
  const detail = panel.querySelector(".road-detail");
  const cost = panel.querySelector(".road-cost");
  const retry = panel.querySelector(".road-retry");
  const buttons = panel.querySelectorAll("[data-drive]");
  let pair, key, line, direction = "outbound", timer, controller, generation = 0;
  let approvedHost = null;
  const cache = new Map();

  function cancel() {
    generation++;
    clearTimeout(timer);
    controller?.abort();
    line?.remove();
    line = null;
    cost.textContent = metrics.textContent = detail.textContent = "";
    retry.hidden = true;
    panel.classList.remove("road-error");
  }

  function fit() {
    if (!pair) return;
    const bounds = L.latLngBounds([pair.from, pair.to]);
    if (line) bounds.extend(line.getBounds());
    map.fitBounds(bounds, { padding: [38, 46], maxZoom: 16, animate: false });
  }

  function draw(result) {
    const km = (result.distance_meters / 1000).toFixed(2);
    const minutes = Math.max(1, Math.round(result.duration_seconds / 60));
    const casing = L.geoJSON(result.geometry, { interactive: false, style: {
      color: "#fff", weight: 9, opacity: 0.9, smoothFactor: 0
    }});
    const paths = L.geoJSON(result.geometry, { interactive: false, style: {
      color: "#155de1", weight: 5, opacity: 0.96, lineJoin: "round", lineCap: "round", smoothFactor: 0
    }});
    line = L.featureGroup([casing, paths]).addTo(map);
    paths.bringToFront();
    metrics.textContent = km + " km · ~" + minutes + " min";
    const p = result.pricing;
    if (p) {
      const label = x => x ? (x.m/1000).toFixed(2)+" km · "+Math.round(x.s/60)+" min · "+cash(x.cost) : "Unavailable";
      cost.innerHTML = html`<b>Demo solo fares</b>
        <div>Outbound · ${label(p.outbound)}</div><div>Return · ${label(p.return)}</div>
        ${p.daily!=null ? html`<strong>${cash(p.daily)} / day · ${cash(p.monthly)} / ${p.month} (${p.days} scheduled days)</strong>` : ""}
        <details><summary>Pricing assumptions</summary>Base ${cash(p.rates.base)}, ${cash(p.rates.km)}/km, ${cash(p.rates.minute)}/min,
        minimum ${cash(p.rates.minimum)}, extra ${cash(p.rates.extra)}. Full calendar month at the chosen weekdays.</details>`.s;
    }
    const [start, end] = result.road_offsets_m;
    const provider = result.source === "osrm" ? "OSRM" : "GraphHopper";
    detail.textContent = provider + " · Recommended drive · No live traffic" +
      (Math.max(start, end) >= 30 ? " · Road offsets " + start + " m / " + end + " m" : "");
    fit();
  }

  async function request(version) {
    const abort = new AbortController();
    controller = abort;
    const timeout = setTimeout(() => abort.abort(), 17000);
    try {
      const result = await api("/maps/route", {
        method: "POST", signal: abort.signal,
        body: {
          origin: coordinates(pair.from), destination: coordinates(pair.to),
          pickup_zone: pair.home, fare_days:pair.days, direction, approved_host: approvedHost
        }
      });
      if (version !== generation) return;
      if (result?.direction !== direction || result.geometry?.type !== "LineString" ||
          !result.geometry.coordinates?.length || !(result.distance_meters > 0 && result.duration_seconds > 0)) {
        throw new Error("Incomplete driving route. Please retry.");
      }
      draw(result);
      cache.set(direction, result);
      if (result.opposite) cache.set(result.opposite.direction, {...result.opposite,pricing:result.pricing});
    } catch (error) {
      if (version !== generation) return;
      line?.remove();
      line = null;
      panel.classList.add("road-error");
      metrics.textContent = "Route unavailable";
      detail.textContent = abort.signal.aborted ? "Check your connection and retry." : error.message;
      retry.textContent = "Retry route";
      retry.hidden = false;
    } finally {
      clearTimeout(timeout);
    }
  }

  function refresh() {
    cancel();
    for (const button of buttons) button.setAttribute("aria-pressed", button.dataset.drive === direction);
    names.textContent = direction === "outbound" ? pair.home + " → " + pair.office : pair.office + " → " + pair.home;
    fit();
    if (!routing?.enabled) {
      metrics.textContent = "Routing off";
      detail.textContent = "Road routing is disabled on this server.";
      return;
    }
    if (routing.external_host && approvedHost !== routing.external_host) {
      metrics.textContent = "Route preview";
      detail.textContent = "Share these two coordinates with " + routing.external_host + " for directions on this page?";
      retry.textContent = "Allow routing";
      retry.hidden = false;
      return;
    }
    if (cache.has(direction)) return draw(cache.get(direction));
    metrics.textContent = "Finding route…";
    detail.textContent = "Checking the driving network";
    const version = generation;
    timer = setTimeout(() => request(version), 350);
  }

  for (const button of buttons) button.onclick = () => {
    if (button.dataset.drive === direction) return;
    direction = button.dataset.drive;
    refresh();
  };
  retry.onclick = () => { approvedHost = routing?.external_host; refresh(); };

  return {
    set(next) {
      const id = JSON.stringify(next);
      if (id === key) return;
      key = id;
      pair = next;
      cache.clear();
      panel.hidden = !pair;
      if (pair) refresh();
      else cancel();
    },
    fit,
    dispose() { cancel(); cache.clear(); }
  };
}
