import { api } from "../api.js";
import { dayList, fmtTime, html, toast, confirmDialog } from "../ui.js";
import { getPilot, savedPoint } from "../noida.js";
import { createMap, placeMarker } from "../maps.js";
import { routePanel, routePreview } from "../route-preview.js";

export async function commute(me, config) {
  const [p, { places }] = await Promise.all([api("/commuter/profile"), getPilot(config)]);
  if (!p.home || !p.office) return {
    title: "My Commute",
    html: html`<div class="card empty"><h2>No Noida commute yet</h2><a class="btn" href="/app/book" data-link>Book a commute</a></div>`
  };
  const plan = "/commuter/plans/"+p.request_id;
  const { trips, version } = await api(plan+"/changes");
  const available = trips.filter(t=>!t.skipped);
  const booked = available.filter(t=>t.booked);
  const label = t => t.day+" · "+t.direction+" · "+t.time+(t.booked?" · reserved":"");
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
          <a class="btn" href="/app/book" data-link>Edit Commute</a>
          <small>Changes apply to unassigned journeys. Existing reservations keep their dates, stops and fares.</small>
          ${available.length ? html`<label class="field">Upcoming journey (IST)
            <select id="shift">${available.map(t=>html`<option value="${t.id}">${label(t)}</option>`)}</select></label>
            <button class="btn ghost" data-change="skip">Skip a Day</button>
            <small>Skip the selected direction once. Restore it in Upcoming Trips to request a new match.</small>
            <button class="btn ghost" data-change="cancel">Cancel Individual Ride</button>
            <small>Remove only this journey permanently. Other dates stay scheduled.</small>` : ""}
          <button class="btn danger" data-change="recurring">Cancel Recurring Commute</button>
          <small>Stop both directions and release all future reservations. Completed and active rides stay intact.</small>
          <a class="link" href="/app/schedule" data-link>View schedule</a>
        </div>
        <div class="saved-map">
          <div class="book-legend"><span class="Residential">Pickup</span><span class="Corporate">Office</span></div>
          <div class="book-canvas" aria-label="Saved Noida commute"></div>
          <div class="geo-alert" role="alert" hidden>Map tiles unavailable. Check your connection.</div>
          ${routePanel}
        </div>
      </div>`,
    mount(host, rerender) {
      for (const button of host.querySelectorAll("[data-change]")) button.onclick = async () => {
        const action = button.dataset.change;
        const all = action === "recurring";
        const trip = available.find(t=>t.id===host.querySelector("#shift")?.value);
        const detail = all
          ? `End both directions and all future repeats? ${available.length} upcoming journeys, including ${booked.length} reservations, will be cancelled. ${booked.map(label).join(", ")} Completed and in-progress trips stay unchanged.`
          : label(trip) + (action==="skip" ? ". You can request a new match later." : ". This cancellation cannot be undone.") + " Other journeys stay scheduled.";
        if (!await confirmDialog({title:button.textContent+"?",confirmText:all?"End commute":"Confirm",danger:true,
          body:detail+((all?booked.length:trip.booked)?" Shared reservations will be released for rematching.":"")})) return;
        button.disabled = true;
        try {
          const url = all ? plan+"/cancel?version="+version : "/commuter/trips/"+trip.id+"/"+action+"?version="+version;
          await api(url,{method:"POST",body:{}});
          toast(all?"Commute ended. You can book a new plan.":action==="skip"?"Journey skipped.":"Ride cancelled.");
        } catch(err) { toast(err.message,true); }
        rerender();
      }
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
