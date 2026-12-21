import { cash } from "./finance.js";
import { api } from "../api.js";
import { $, $$, cancelRideDialog, confirmDialog, fmtDate, fmtTime, html, toast } from "../ui.js";
import { mountRideMaps, sharedRide } from "../shared-ride.js";

function dates(d) {
  return Array.from({length:15}, (_,i) => {
    const day = new Date(d.today_ist+"T00:00:00Z");
    day.setUTCDate(day.getUTCDate()+i);
    return { day:day.toISOString().slice(0,10), available:d.days.includes((day.getUTCDay()+6)%7) };
  });
}

function comparison(best, pick) {
  if (!best || best.fingerprint === pick.fingerprint) return "";
  const min = s => (s/60).toFixed(1)+" min";
  const savings = o => o.riders.reduce((sum,r)=>sum+r.saving,0);
  const rows = [
    ["Passengers",o=>o.riders.length], ["Match / 100",o=>o.score.toFixed(1)],
    ["Road distance",o=>(o.distance_m/1000).toFixed(2)+" km"], ["Driving",o=>min(o.driving_s)],
    ["Overlap",o=>Math.round(o.components.R*100)+"%"],
    ["Max detour",o=>min(Math.max(...o.riders.map(r=>r.extra_s)))],
    ["Fares",o=>o.riders.map(r=>html`<div>${r.name} ${cash(r.share)}</div>`)],
    ["Gross earnings",o=>cash(o.gross)], ["Rider savings",o=>cash(savings(o))]
  ];
  const reasons = [
    best.riders.length > pick.riders.length && "more occupied seats",
    best.score > pick.score && "higher compatibility",
    best.components.R > pick.components.R && "more route overlap",
    best.driving_s < pick.driving_s && "less driving time",
    savings(best) > savings(pick) && "higher combined rider savings"
  ].filter(Boolean);
  return html`<section class="ride-compare">
    <h3>Compare rides</h3>
    <p>${reasons.length ? "The recommendation offers "+reasons.join(", ")+". " : ""}Ranking prioritizes seats filled, then compatibility within the original limits.</p>
    <table><thead><tr><th>Measure</th><th>Recommended</th><th>Selected</th></tr></thead>
    <tbody>${rows.map(([label,value])=>html`<tr><th>${label}</th><td>${value(best)}</td><td>${value(pick)}</td></tr>`)}</tbody></table>
  </section>`;
}

function explanation(data) {
  const d = data.diagnostics || {}, r = data.rejected;
  const reasons = [
    d.shift_over && "This shift has ended.",
    data.limit < 2 && "Shared rides need at least two approved passenger seats.",
    data.dismissed && "You declined the remaining groups.",
    (d.assigned || r.conflict) && "Existing assignments reserve riders or overlap this trip.",
    (d.days || d.other_days) && "Some recurring schedules do not include this shift. Check another date.",
    d.vehicle && "Some trips require a different vehicle type.",
    d.pickup && "A residential pickup is outside the supported Noida zones.",
    d.office && "A destination is outside the supported corporate sites.",
    d.outside && "Some trips have neither endpoint in your coverage.",
    (r["driver window"] || r["time window"]) && "The journey or rider times may fall outside the available hours.",
    r["incompatible times"] && "Office times exceed the "+d.spread+" min recommendation window.",
    r.detour && "Some routes exceed passenger detour limits.",
    r["distance saving"] && "Some routes fall below the distance savings target.",
    r["road access"] && "OSRM could not connect the required stops by road.",
    !data.candidates.length && "No available commuters for this date, shift, vehicle and coverage.",
    data.candidates.length===1 && "A shared ride needs at least two available commuters."
  ].filter(Boolean);
  return reasons.join(" ") || "Try a different shift or selection.";
}

export function groupFinder(d, config, demo) {
  const days = dates(d);
  const closed = new Set((d.reserved || []).filter(r => r.direction === "morning" &&
    ["completed","partial","cancelled","interrupted"].includes(r.status)).map(r => r.day));
  const future = days.slice(1).filter(d => d.available);
  const first = future.find(d => !closed.has(d.day))?.day || future[0]?.day;
  const places = (config.pilot?.places || []).map(p => html`<option>${p.name}</option>`);
  return html`<section class="card group-finder">
    <div class="row spread wrap"><div><h2>Shared rides</h2><small class="muted">${location.host}</small></div>
      <div class="group-filters">
        <select id="ride-day" aria-label="Travel date">${days.map(({day, available}) => html`<option value="${day}" ${day===first ? "selected" : ""} ${available ? "" : "disabled"}>${fmtDate(day)}${available ? "" : " · Off"}</option>`)}</select>
        <div class="ride-toggle">${["morning","evening"].map(v => html`<button data-shift="${v}" aria-pressed="${String(v==="morning")}">${v === "morning" ? "Morning" : "Evening"}</button>`)}</div>
      </div>
    </div>
    <p class="small muted">${demo ? "Demo Account · Only simulated commuters appear here. Use a regular driver account to match with registered commuters." : "Regular Account · Only regular commuters appear here. Demo rides are separate."}</p>
    ${days.some(day=>day.available) ? "" : html`<p class="ride-note">No scheduled days. <a class="link" data-link href="/driver/availability">Update availability</a></p>`}
    <details class="ride-anchors"><summary>Include your drive to and from the group</summary>
      <div class="row wrap"><label>Driver start<select id="ride-start"><option value="">First pickup</option>${places}</select></label>
      <label>Driver finish<select id="ride-end"><option value="">Last drop-off</option>${places}</select></label></div></details>
    <div id="ride-options" aria-live="polite"></div>
  </section>`;
}

export function mountFinder(host, config) {
  const root = $(".group-finder",host);
  if (!root) return;
  const panel = $("#ride-options",root);
  let version=0, controller, cleanup, direction="morning", catalogue, writing=false;
  function filters() {
    return {day: $("#ride-day",root).value, direction, start: $("#ride-start",root).value || null,
            end: $("#ride-end",root).value || null};
  }
  function render(markup, item) {
    cleanup?.();
    cleanup = null;
    panel.innerHTML = markup.s;
    if (item) cleanup = mountRideMaps(panel, [item], config.tiles);
  }
  const error = e => render(html`<div class="notice red"><span>${e.message} <a class="link" data-link href="/driver/availability">Check availability</a></span><button class="btn ghost sm" id="retry-groups">Try again</button></div>`);
  const btn = (id, label) => html`<button class="btn ghost sm" id="${id}">${label}</button>`;

  function show(data, index=0, custom=false) {
    const locked = html`<p class="ride-note">This date and direction already have a ride. Select another day or switch direction to find new opportunities.</p>`;
    if (data.active) {
      if(data.execution) {
        render(html`${locked}<p class="ride-note">Trip status · ${data.execution.replaceAll("_"," ")}</p>
          <a class="btn" href="/driver/live" data-link>Open live trips</a>${data.execution==="ready" ? btn("withdraw-group","Cancel Ride") : ""}`);
        if (data.execution==="ready") $("#withdraw-group",panel).onclick = () => cancel(data.active.group_id);
        return;
      }
      render(html`<h3>${data.active.status==="confirmed" ? "Confirmed assignment" : "Pending proposal"}</h3>${locked}${sharedRide(data.active)}<div class="row wrap ride-actions">${btn("refresh-groups","Refresh status")}${data.active.status==="confirmed"?html`<a class="btn" data-link href="/driver/live">Open live trips</a>`:""}<button class="btn danger" id="withdraw-group">Cancel Ride</button></div>`,data.active);
      $("#withdraw-group",panel).onclick = () => cancel(data.active.group_id);
      return;
    }
    const item = data.options[index];
    const full = catalogue || data;
    const info = data.diagnostics || {};
    const revised = Boolean(item && Object.keys(item.revisions || {}).length);
    const manual = custom || index > 0;
    const message = explanation(data);
    render(html`<h3>Available opportunities · ${fmtDate(filters().day)} · ${direction}</h3>
      ${!custom && info.areas ? html`<p class="small muted">${data.candidates.length} candidates · ${info.outside} outside your service areas. Pickup or drop-off must be in ${info.areas.join(", ") || "a configured service area"}. <a class="link" data-link href="/onboarding?edit=1">Edit service coverage</a></p>` : ""}
      ${item && !custom && (info.vehicle || info.assigned || info.days || info.pickup || info.office) ? html`<p class="small muted">${explanation(data)}</p>` : ""}
      <div class="row spread wrap group-tools">
        <strong>${item ? (revised ? "Revised approval required" : manual ? "Valid selection" : "Recommended group") : custom ? "Invalid group" : "No recommended group"}</strong>
        <div class="row wrap">${!custom && data.options.length>1 ? html`<select id="ride-alternatives" aria-label="View alternative feasible groups">
          ${data.options.map((o,i) => html`<option value="${i}" ${i===index ? "selected" : ""}>${i ? "Option "+(i+1) : "Recommended"} · ${o.riders.length} seats · ${o.score.toFixed(1)} · ${o.riders.map(r=>r.name.split(" ")[0]).join(", ")}</option>`)}</select>` : ""}
          ${custom ? btn("all-groups",full.options.length ? "Back to recommendation" : "All riders") : ""}
          ${full.candidates.length>=2 && data.limit>=2 ? btn("choose-riders","Choose Different Riders") : ""}
        </div>
      </div>
      ${item ? html`${sharedRide(item)}
        ${item.manual_only ? html`<p class="ride-note">Outside the recommendation criteria. ${data.rejected["distance saving"] ? "Less distance saved than the ranking target." : ""} ${data.rejected["incompatible times"] ? "The office times are too far apart." : ""} Review the route and fares before proceeding.</p>` : ""}
        ${manual ? comparison(full.options[0],item) : ""}
        <div class="ride-actions row wrap">
          <button class="btn" id="${revised ? "propose-group" : "take-group"}">${revised ? "Propose Revised Terms" : manual ? "Proceed with Selected Group" : "Accept Recommended Ride"}</button>
          ${btn("dismiss-group","Reject Group")}
          <span class="muted small">Admin review and rider approval follow.</span>
        </div>` : html`<p class="muted">${message}</p>
          <p class="small"><a class="link" data-link href="/driver/availability">Update availability</a>${full.candidates.length>=2 ? " · Choose riders to preview another combination." : ""}</p>`}
      <div class="ride-pool small muted">${full.candidates.length} candidates · ${full.count} feasible groups${full.count>10 ? " · Top 10 shown" : ""} · Ranked by seats filled, then match score. ${btn("refresh-groups","Refresh")}</div>`,item);
    const other = $("#ride-alternatives",panel);
    if (other) other.onchange = () => show(data,Number(other.value));
    const choose = $("#choose-riders",panel);
    if (choose) choose.onclick = () => edit(full, item?.trips || []);
    if (item) {
      const args = {...filters(),trips:item.trips};
      $(revised ? "#propose-group" : "#take-group",panel).onclick = () =>
        write("accept",{...args,fingerprint:item.fingerprint,propose_revisions:revised});
      $("#dismiss-group",panel).onclick = async () => {
        if (await confirmDialog({title:"Reject this group?",body:"This combination will stay hidden for this date and direction. The riders remain available to other groups.",confirmText:"Reject group",danger:true}))
          write("dismiss",args);
      };
    }
  }

  function edit(data, chosen) {
    render(html`<h3>Choose your riders</h3><p class="small muted">Select 2–${data.limit} commuters. Every combination is checked on the road network before acceptance.</p>
      <div class="ride-candidates">${data.candidates.map(c=>html`<label>
        <input type="checkbox" name="ride-person" value="${c.trip}" ${chosen.includes(c.trip) ? "checked" : ""}>
        <div><strong>${c.name}</strong><p>${c.origin} → ${c.destination}</p>
        <span>${direction==="morning" ? "Arrive by" : "Leave from"} ${fmtTime(c.time)} · Up to ${c.extra} min extra</span></div>
      </label>`)}</div>
      <div class="row wrap"><button class="btn" id="recalculate">Check Route</button>${btn("all-groups","Cancel")}<strong id="seat-count"></strong></div>
      <p class="small muted" id="selection-cost" role="status"></p>`);
    const boxes = $$("[name=ride-person]",panel);
    const selected = () => boxes.filter(b => b.checked).map(b=>b.value);
    const cost = $("#selection-cost",panel);
    let timer, preview;
    function cancel() {
      clearTimeout(timer);
      preview?.abort();
      cost.textContent = "";
    }
    cleanup = cancel;
    async function estimate(trips) {
      const {signal} = preview = new AbortController();
      cost.textContent = "Checking shared route…";
      try {
        const result = await api("/driver/groups/search",{method:"POST",body:{...filters(),trips},signal});
        if (signal.aborted) return;
        const o = result.options?.[0];
        cost.textContent = result.active ? "You already have a ride in this shift." : !o ? explanation(result) :
          `${(o.distance_m/1000).toFixed(2)} km · ${(o.driving_s/60).toFixed(1)} min · ${cash(o.gross)} gross · ${o.score.toFixed(1)}/100 · ${o.riders.map(r=>r.name+" "+cash(r.share)).join(" · ")}${Object.keys(o.revisions || {}).length ? " · Revised approval required" : ""}`;
      } catch(e) { if (!signal.aborted) cost.textContent=e.message; }
    }
    function update() {
      cancel();
      const count = selected().length;
      $("#seat-count",panel).textContent = count+" / "+data.capacity+" seats";
      $("#recalculate",panel).disabled = count < 2 || count > data.limit;
      for (const b of boxes) b.disabled = !b.checked && count >= data.limit;
    }
    boxes.forEach(b=>b.onchange=()=>{
      update();
      if (!$("#recalculate",panel).disabled) timer = setTimeout(()=>estimate(selected()),650);
    });
    update();
    $("#recalculate",panel).onclick = () => search(selected());
  }

  async function cancel(id) {
    const reason = await cancelRideDialog();
    if (reason) await write(id+"/withdraw",{reason});
  }

  async function write(action,body) {
    if (writing) return;
    writing = true;
    root.inert = true;
    try {
      await api("/driver/groups/"+action,{method:"POST",body});
      toast(action==="accept" ? "Group reserved for admin review." : action==="dismiss" ? "Group declined." : "Ride cancelled. Passengers are back in matching.");
      if (root.isConnected) search();
    } catch(e) { error(e); }
    finally { writing = false; root.inert = false; }
  }

  async function search(trips=[], choosing=null) {
    if (!filters().day) return;
    const request = ++version;
    controller?.abort();
    controller = new AbortController();
    render(html`<div class="ride-loading" role="status">Checking schedules and road routes…</div>`);
    try {
      const data = await api("/driver/groups/search",{method:"POST", body:{...filters(),trips}, signal:controller.signal});
      if (request !== version) return;
      if (!trips.length) catalogue = data;
      if (choosing && !data.active && data.candidates.length >= 2 && data.limit >= 2) {
        edit(data, choosing.slice(0,data.limit));
      } else show(data,0,Boolean(trips.length));
    } catch(e) { if (request === version) error(e); }
  }
  for (const el of $$("select",root)) el.onchange = () => search();
  for (const b of $$("[data-shift]",root)) b.onclick = () => {
    direction = b.dataset.shift;
    for (const el of $$("[data-shift]",root)) el.setAttribute("aria-pressed",el.dataset.shift===direction);
    search();
  };
  panel.onclick = e => {
    if (["retry-groups","refresh-groups"].includes(e.target.id)) search();
    if (e.target.id==="all-groups") search();
  };
  root.addEventListener("recheck", () => {
    const selected = $(".ride-candidates",panel) ?
      $$("input:checked",panel).map(box => box.value) : null;
    search([], selected);
  });
  search();
  return () => { version++; controller?.abort(); cleanup?.(); };
}
