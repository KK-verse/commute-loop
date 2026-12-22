import { api, session } from "../api.js";
import { $, $$, DAYS, html, logo } from "../ui.js";
import { getPilot } from "../noida.js";

const chipDays = (name, sel) => html`<div class="chips" role="group" aria-label="Travel days">${DAYS.map((d, i) => html`<label class="chip"><input type="checkbox" name="${name}" value="${i}" ${sel.includes(i) ? "checked" : ""}><span>${d}</span></label>`)}</div>`;

function wizard(root, { title, intro, steps, state, submit, edit }) {
  let i = 0;
  let stepCleanup = null;
  const paint = (error = "") => {
    stepCleanup?.();
    stepCleanup = null;
    const s = steps[i];
    root.innerHTML = html`<main class="wizard" id="main">
      <div class="row spread">${logo()}${edit ? html`<a class="link small" href="${state._back}" data-link>Cancel</a>` : ""}</div>
      <h1 style="margin-top:26px;font-size:clamp(1.6rem,3.4vw,2.1rem)">${edit ? "Edit your details" : title}</h1>
      <p class="muted" style="margin-top:6px">${edit ? "Changes apply to future trips." : intro}</p>
      <div class="steps" role="img" aria-label="Step ${i + 1} of ${steps.length}">${steps.map((_, k) => html`<i class="${k < i ? "on" : k === i ? "now" : ""}"></i>`)}</div>
      <form id="wf" class="card stack" novalidate><h2 style="font-size:1.35rem">${s.title}</h2>${s.sub ? html`<p class="muted small" style="margin-top:-6px">${s.sub}</p>` : ""}${s.render(state)}
        ${error ? html`<div class="notice red" role="alert">${error}</div>` : ""}
        <div class="row spread" style="padding-top:8px">${i ? html`<button type="button" class="btn ghost" id="back">Back</button>` : html`<span></span>`}
        <button class="btn" id="next">${i === steps.length - 1 ? (edit ? "Save changes" : "Save and continue") : "Next"}</button></div></form></main>`.s;
    const form = $("#wf");
    stepCleanup = s.wire?.(form, state) || null;
    $("#back")?.addEventListener("click", () => { s.collect(form, state, true); i--; paint(); });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = s.collect(form, state);
      if (err) { paint(err); return; }
      if (i < steps.length - 1) { i++; paint(); return; }
      const btn = $("#next"); btn.disabled = true; btn.textContent = "Saving…";
      try { await submit(state); } catch (ex) { paint(ex.message); }
    });
    window.scrollTo(0, 0);
    $("#wf input, #wf select")?.focus({ preventScroll: true });
  };
  paint();
}

async function driverFlow(root, me, config, onDone, edit) {
  const { places } = await getPilot(config);
  const p = edit ? await api("/driver/profile").catch(() => ({})) : {};
  const v = p.vehicle || {};
  const s = { _back: "/driver/profile", full_name: p.full_name || me.full_name, email: p.email || "", city: "Noida", licence_number: p.licence_number || "", licence_expiry: p.licence_expiry || "",
    reg: v.registration_number || "", category: v.category || "auto", model: v.model || "", capacity: v.permitted_passenger_capacity ?? "", ins_provider: v.insurance_provider || "", ins_policy: v.insurance_policy_number || "",
    ins_expiry: v.insurance_expiry || "", permit: v.permit_number || "", areas: p.service_areas || [], days: p.available_days?.length ? p.available_days : [0, 1, 2, 3, 4],
    ms: p.morning_start || "07:30", me: p.morning_end || "10:00", es: p.evening_start || "17:30", ee: p.evening_end || "20:00" };
  const steps = [
    { title: "About you", render: (s) => html`<label class="field"><span class="lbl">Full name</span><input type="text" name="name" required value="${s.full_name}"></label>
      <label class="field"><span class="lbl">Email (optional)</span><input type="email" name="email" value="${s.email}"></label>
      <label class="field"><span class="lbl">City</span><input name="city" value="Noida" readonly></label>`,
      collect: (f, s, soft) => { s.full_name = f.name.value.trim(); s.email = f.email.value.trim(); s.city = f.city.value; if (!soft && s.full_name.length < 2) return "Enter your full name."; } },
    { title: "Driving licence", sub: config.cloud_demo ? "Use fictional details only. Document uploads are disabled for this prototype." : "We check your licence before any assignment.",
      render: (s) => html`<label class="field"><span class="lbl">Licence number</span><input type="text" name="lic" required minlength="6" value="${s.licence_number}" autocapitalize="characters"></label>
        <label class="field"><span class="lbl">Licence expiry date</span><input type="date" name="exp" value="${s.licence_expiry}"></label>`,
      collect: (f, s, soft) => { s.licence_number = f.lic.value.trim(); s.licence_expiry = f.exp.value; if (!soft && s.licence_number.length < 6) return "Enter your licence number."; } },
    { title: "Your vehicle", sub: "Capacity must match the passenger seats on your registration certificate or permit. An admin verifies it.",
      render: (s) => html`<div class="grid2"><label class="field"><span class="lbl">Registration number</span><input type="text" name="reg" required value="${s.reg}" placeholder="UP16AB1234" autocapitalize="characters"></label>
        <label class="field"><span class="lbl">Vehicle type</span><select name="cat">${[["auto", "Auto-rickshaw"], ["taxi", "Taxi"], ["bike", "Bike"]].map(([x, l]) => html`<option value="${x}" ${s.category === x ? "selected" : ""}>${l}</option>`)}</select></label></div>
        <div class="grid2"><label class="field"><span class="lbl">Model</span><input type="text" name="model" value="${s.model}"></label>
        <label class="field"><span class="lbl">Legal passenger capacity</span><input type="number" name="cap" min="1" max="6" required value="${s.capacity}"><span class="hint">Passenger seats only, not counting you.</span></label></div>
        <div class="grid2"><label class="field"><span class="lbl">Insurance provider</span><input type="text" name="insp" value="${s.ins_provider}"></label>
        <label class="field"><span class="lbl">Policy number</span><input type="text" name="insn" value="${s.ins_policy}"></label></div>
        <div class="grid2"><label class="field"><span class="lbl">Insurance valid until</span><input type="date" name="inse" value="${s.ins_expiry}"></label>
        <label class="field"><span class="lbl">Permit number</span><input type="text" name="permit" value="${s.permit}"></label></div>`,
      collect: (f, s, soft) => { Object.assign(s, { reg: f.reg.value.trim(), category: f.cat.value, model: f.model.value.trim(), capacity: f.cap.value, ins_provider: f.insp.value.trim(), ins_policy: f.insn.value.trim(), ins_expiry: f.inse.value, permit: f.permit.value.trim() });
        if (soft) return; if (s.reg.length < 6) return "Enter the vehicle registration number."; if (!s.capacity || +s.capacity < 1) return "Enter the legal passenger capacity."; } },
    { title: "Where and when you drive", sub: "Add the areas you serve and the windows you can take commute rides.",
      render: (s) => html`<div class="field"><span class="lbl">Noida service areas</span><div class="chips">
        ${places.map(p => html`<label class="chip"><input name="areas" type="checkbox" value="${p.name}" ${s.areas.includes(p.name) ? "checked" : ""}><span>${p.name}</span></label>`)}
        </div></div>
        <div><span class="lbl" style="font-weight:600;font-size:.9rem;display:block;margin-bottom:8px">Days you're available</span>${chipDays("days", s.days)}</div>
        <div class="grid2"><label class="field"><span class="lbl">Morning from</span><input type="time" name="ms" value="${s.ms}"></label><label class="field"><span class="lbl">Morning until</span><input type="time" name="me" value="${s.me}"></label></div>
        <div class="grid2"><label class="field"><span class="lbl">Evening from</span><input type="time" name="es" value="${s.es}"></label><label class="field"><span class="lbl">Evening until</span><input type="time" name="ee" value="${s.ee}"></label></div>`,
      collect: (f, s, soft) => { s.areas = $$("input[name=areas]:checked", f).map(c => c.value); s.days = $$("input[name=days]:checked", f).map((c) => +c.value); Object.assign(s, { ms: f.ms.value, me: f.me.value, es: f.es.value, ee: f.ee.value });
        if (soft) return; if (!s.areas.length) return "Add at least one service area."; if (!s.days.length) return "Choose the days you're available."; } },
  ];
  wizard(root, { title: "Register as a driver", intro: "An administrator must review your licence and vehicle details before you can receive assignments.", steps, state: s, edit,
    submit: async (s) => {
      await api("/driver/onboarding", { method: "PUT", body: { full_name: s.full_name, email: s.email || null, city: s.city, licence_number: s.licence_number, licence_expiry: s.licence_expiry || null,
        vehicle: { registration_number: s.reg, category: s.category, model: s.model || null, permitted_passenger_capacity: +s.capacity, insurance_provider: s.ins_provider || null, insurance_policy_number: s.ins_policy || null, insurance_expiry: s.ins_expiry || null, permit_number: s.permit || null },
        service_areas: s.areas, available_days: s.days, morning_start: s.ms || null, morning_end: s.me || null, evening_start: s.es || null, evening_end: s.ee || null } });
      const u = await api("/auth/me"); session.setUser(u); onDone(u);
    } });
}

export function onboarding(root, me, config, onDone) {
  const edit = new URLSearchParams(location.search).get("edit") === "1";
  driverFlow(root, me, config, onDone, edit).catch(error => {
    root.innerHTML = html`<main class="page"><p role="alert">${error.message}</p><a href="/onboarding">Retry</a></main>`.s;
  });
}
