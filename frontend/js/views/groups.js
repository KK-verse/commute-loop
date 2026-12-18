import { api } from "../api.js";
import { $, $$, confirmDialog, fmtDate, fmtTime, html, toast } from "../ui.js";
import { mountRideMaps, sharedRide } from "../shared-ride.js";

function dates(d) {
  return Array.from({length:15}, (_,i) => {
    const day = new Date(d.today_ist+"T00:00:00Z");
    day.setUTCDate(day.getUTCDate()+i);
    return { day:day.toISOString().slice(0,10), available:d.days.includes((day.getUTCDay()+6)%7) };
  });
}

export function groupFinder(d, config) {
  const days = dates(d);
  const first = days.slice(1).find(day => day.available)?.day;
  const places = (config.pilot?.places || []).map(p => html`<option>${p.name}</option>`);
  return html`<section class="card group-finder">
    <div class="row spread wrap"><h2>Shared rides</h2>
      <div class="group-filters">
        <select id="ride-day" aria-label="Travel date">${days.map(({day, available}) => html`<option value="${day}" ${day===first ? "selected" : ""} ${available ? "" : "disabled"}>${fmtDate(day)}${available ? "" : " · Off"}</option>`)}</select>
        <div class="ride-toggle">${["morning","evening"].map(v => html`<button data-shift="${v}" aria-pressed="${String(v==="morning")}">${v === "morning" ? "Morning" : "Evening"}</button>`)}</div>
      </div>
    </div>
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
  const error = e => render(html`<div class="notice red"><span>${e.message}</span><button class="btn ghost sm" id="retry-groups">Try again</button></div>`);
  const btn = (id, label) => html`<button class="btn ghost sm" id="${id}">${label}</button>`;

  function show(data, index=0, custom=false) {
    if (data.active) {
      render(html`${sharedRide(data.active)}<div class="row wrap ride-actions">${btn("refresh-groups","Refresh status")}${btn("withdraw-group","Withdraw ride")}</div>`,data.active);
      $("#withdraw-group",panel).onclick = async () => {
        if (await confirmDialog({title:"Withdraw this ride?",body:"All commuters on this ride will return to matching.", confirmText:"Withdraw",danger:true}))
          write(data.active.group_id+"/withdraw", {});
      };
      return;
    }
    const item = data.options[index];
    const full = catalogue || data;
    const message = data.limit < 2 ? "Shared rides need at least two approved passenger seats." :
      data.dismissed ? "You declined the remaining group choices for this shift." :
      data.rejected["incompatible times"] && custom ? "The office times are too far apart." :
      data.rejected.detour && custom ? "This group exceeds a rider’s detour limit." :
      "No shared route fits the available riders, hours and detour limits. Try another shift or change your selection.";
    render(html`<div class="row spread wrap group-tools">
        <strong>${item ? (custom ? "Your selection" : index ? "Alternative group" : "Recommended group") : "No feasible group"}</strong>
        <div class="row wrap">${!custom && data.options.length>1 ? html`<select id="ride-alternatives" aria-label="View alternative feasible groups">
          ${data.options.map((o,i) => html`<option value="${i}" ${i===index ? "selected" : ""}>${i ? "Option "+(i+1) : "Recommended"} · ${o.riders.length} seats · ${o.score.toFixed(1)}</option>`)}</select>` : ""}
          ${custom ? btn("all-groups","All groups") : ""}
          ${full.candidates.length>=2 && data.limit>=2 ? btn("choose-riders","Choose riders") : ""}
        </div>
      </div>
      ${item ? html`${sharedRide(item)}
        <div class="ride-actions row wrap">
          <button class="btn" id="take-group">${!custom && !index ? "Accept recommended group" : "Accept this group"}</button>
          ${btn("dismiss-group","Reject group")}
          <span class="muted small">Admin review and rider approval follow.</span>
        </div>` : html`<p class="muted">${message}</p>`}
      <div class="ride-pool small muted">${full.candidates.length} candidates · ${full.count} feasible groups${full.count>10 ? " · Top 10 shown" : ""} · Ranked by seats filled, then match score. ${btn("refresh-groups","Refresh")}</div>`,item);
    const other = $("#ride-alternatives",panel);
    if (other) other.onchange = () => show(data,Number(other.value));
    const choose = $("#choose-riders",panel);
    if (choose) choose.onclick = () => edit(full, item?.trips || []);
    if (item) {
      const args = {...filters(),trips:item.trips};
      $("#take-group",panel).onclick = () => write("accept",{...args,fingerprint:item.fingerprint});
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
      <div class="row wrap"><button class="btn" id="recalculate">Check route</button>${btn("all-groups","Cancel")}<strong id="seat-count"></strong></div>`);
    const boxes = $$("[name=ride-person]",panel);
    const selected = () => boxes.filter(b => b.checked).map(b=>b.value);
    function update() {
      const count = selected().length;
      $("#seat-count",panel).textContent = count+" / "+data.capacity+" seats";
      $("#recalculate",panel).disabled = count < 2 || count > data.limit;
      for (const b of boxes) b.disabled = !b.checked && count >= data.limit;
    }
    boxes.forEach(b=>b.onchange=update);
    update();
    $("#recalculate",panel).onclick = () => search(selected());
  }

  async function write(action,body) {
    if (writing) return;
    writing = true;
    root.inert = true;
    try {
      await api("/driver/groups/"+action,{method:"POST",body});
      toast(action==="accept" ? "Group reserved for admin review." : action==="dismiss" ? "Group declined." : "Ride withdrawn.");
      if (root.isConnected) search();
    } catch(e) { error(e); }
    finally { writing = false; root.inert = false; }
  }

  async function search(trips=[]) {
    const request = ++version;
    controller?.abort();
    controller = new AbortController();
    render(html`<div class="ride-loading" role="status">Checking schedules and road routes…</div>`);
    try {
      const data = await api("/driver/groups/search",{method:"POST", body:{...filters(),trips}, signal:controller.signal});
      if (request !== version) return;
      if (!trips.length) catalogue = data;
      show(data,0,Boolean(trips.length));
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
    if (e.target.id==="all-groups") show(catalogue);
  };
  root.addEventListener("recheck", () => search());
  search();
  return () => { version++; controller?.abort(); cleanup?.(); };
}
