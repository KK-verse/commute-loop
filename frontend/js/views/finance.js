import {api} from "../api.js";
import {html, inr, fmtDate, toast} from "../ui.js";

export const cash = p => p == null ? "—" : inr(p/100);
const num = x => Number(x.toFixed(2)).toLocaleString("en-IN");
const stats = items => html`<div class="stats money-stats">${items.map(([k,v])=>html`<div class="stat"><div class="v">${v}</div><div class="l">${k}</div></div>`)}</div>`;
const bars = (a,b,format) => html`<div class="money-bars">${[a,b].map((v,i)=>html`<div><span>${i?"Shared":"Solo"}</span><meter min="0" max="${Math.max(a,b,1)}" value="${v}"></meter><b>${format(v)}</b></div>`)}</div>`;

export function farePanel(o,myTrip) {
  if(o.gross==null) return "";
  const mine = o.riders.find(r=>r.trip===myTrip);
  const r=o.rates;
  return html`<div class="money-panel">
    <strong>${mine ? (o.status==="confirmed"?"Agreed fare":"Proposed fare") : "Expected gross earnings"} · ${cash(mine?mine.share:o.gross)}</strong>
    ${mine ? html`<p>Solo ${cash(mine.solo_paise)} · Savings ${cash(mine.saving)} ${mine.percent==null?"":"("+mine.percent+"%)"} · +${(mine.extra_s/60).toFixed(1)} min</p>` :
      html`<p>Individual fares · ${o.riders.map(p=>p.name.split(" ")[0]+" "+cash(p.share)).join(" · ")}</p>
      <p>${o.payout==null?"Gross before expenses": "Estimated payout "+cash(o.payout)+" before expenses"}</p>`}
    <details><summary>How the demo fare is split</summary>
      <p>${cash(r.base)} base · ${cash(r.km)}/km · ${cash(r.minute)}/driving min · ${cash(r.minimum)} minimum · ${cash(r.extra)} extra</p>
      <p>Riders split occupied legs equally. Everyone shares ${cash(o.joint)} for fixed costs, any minimum adjustment and empty driving.</p>
      ${o.segments.map((x,i)=>html`<div>${i+1} → ${i+2} · ${cash(x.cost)} · ${x.onboard} onboard</div>`)}
    </details><small>Illustrative rates · No money collected</small></div>`;
}

export async function savings(){
  const d=await api("/commuter/savings");
  return {title:"Fare and Savings",html:html`<header><h1>Fare and Savings</h1><p>Demo estimates based on your road journeys. Negative savings mean sharing costs more.</p></header>
    <div class="stack">
      ${d.directions.length?html`<div class="card stack"><h3>Projected savings</h3>
      ${stats([["Today",cash(d.projections.day)],["Rest of week",cash(d.projections.week)],["Rest of month",cash(d.projections.month)]])}
      <p class="small muted">Uses your next quoted ${d.directions.join(" and ")} ride on remaining scheduled days, including today. Completed and skipped dates are excluded per direction.</p></div>`:""}
      <div class="card"><h3>Completed trips · ${cash(d.completed)} saved</h3><p class="small muted">Estimated from completed ride records only. Demo account savings are illustrative. No payments collected.</p></div>
      ${d.rows.length?d.rows.map(r=>html`<article class="card stack"><div class="row spread wrap"><strong>${fmtDate(r.day)} · ${r.direction}</strong><span class="badge">${r.simulated?"Simulated · ":""}${r.stage} estimate</span></div>
        ${bars(r.solo,r.share,cash)}<strong>Savings ${cash(r.saving)} ${r.percent==null?"":"("+r.percent+"%)"}</strong></article>`):
        html`<div class="card">Your first shared road fare will appear here after admin review.</div>`}
    </div>`};
}

export async function earnings(){
  const rows=await api("/driver/earnings");
  return {title:"Earnings",html:html`<header><h1>Earnings</h1><p>Estimated gross fares before expenses. Demo account totals are illustrative. No actual payments or profit are recorded.</p></header>
    <div class="stack">${stats(["proposed","confirmed","completed"].map(stage=>[stage+" gross",cash(rows.filter(r=>r.stage===stage).reduce((sum,r)=>sum+r.gross,0))]))}
    ${rows.map(r=>html`<div class="card"><strong>${fmtDate(r.day)} · ${r.direction} · ${r.simulated?"Simulated · ":""}${r.stage}</strong><p>Gross ${cash(r.gross)} ${r.payout==null?"":" · Estimated payout "+cash(r.payout)}</p></div>`)}</div>`};
}

const labels={base:"Base ₹",km:"₹ per km",minute:"₹ per driving min",minimum:"Minimum ₹",extra:"Extra ₹",payout_percent:"Payout % (optional)",km_l:"Efficiency km/L",kg_l:"CO₂ kg/L"};
let unit="month", day="", demo=false;
const summary = (title,v) => html`<article class="card stack"><h3>${title}</h3>
  ${stats([["Shared rides",v.matches],["Passenger journeys",v.passengers],["Mean riders / journey",num(v.avg)],["Time-weighted on board",v.mean_onboard==null?"—":num(v.mean_onboard)],["Peak on board",v.peak||"—"],["Gross fares",cash(v.gross)],["Seat utilization",num(v.utilization)+"%"],["Vehicle trips avoided",v.avoided]])}
  ${bars(v.baseline,v.shared,x=>num(x)+" km")}
  ${stats([["Vehicle km saved",num(v.km)],["Fuel saved",num(v.litres)+" L"],["CO₂ avoided",num(v.kg)+" kg"],["Commuter savings",cash(v.saving)]])}
</article>`;

export async function reports(){
  const [d,rate]=await Promise.all([api("/admin/impact?unit="+unit+"&demo="+demo+(day?"&day="+day:"")),api("/admin/pricing")]);
  return {title:"Pilot impact",html:html`<header><h1>Noida pilot impact</h1><p>Estimated changes against one vehicle per solo trip. No citywide congestion or measured emissions claim.</p></header>
    <div class="stack">
    <form id="impact" class="card money-fields">
      <label>Records<select name="dataset"><option value="false">Regular accounts</option><option value="true" ${demo?"selected":""}>Demo accounts</option></select></label>
      <label>Period<select name="unit">${["day","week","month"].map(x=>html`<option ${unit===x?"selected":""}>${x}</option>`)}</select></label>
      <label>Included date<input type="date" required name="day" value="${d.day}"></label>
      <button class="btn">Apply filters</button>
    </form>
    <p>${demo?"Synthetic demo":"Regular accounts"} · ${d.start} to ${d.end} · ${d.commuters} registered commuters · ${d.drivers} approved drivers with scheduled days</p>
    <p class="muted small">Modeled at ${d.km_l} km/L and ${d.kg_l} kg CO₂/L for both scenarios. Includes specified driver approach and finish legs. Negative savings indicate increased consumption.</p>
    ${summary("Proposed rides · projected impact",d.proposed)}
    ${summary("Confirmed rides · potential impact",d.confirmed)}
    ${summary("Completed rides · estimated impact",d.completed)}
    ${demo?summary("Simulated completions · demonstration estimates only",d.simulated):""}
    ${d.partial.count ? html`<p>Partial rides · ${d.partial.passengers} delivered · ${cash(d.partial.gross)} gross. Excluded from vehicle savings estimates.</p>`:""}
    <details class="card"><summary>Demo pricing and environmental assumptions</summary>
      <p>New quotes use these rates. Reserved fares stay fixed. Impact factors apply to the selected report.</p>
      <form class="money-fields" id="rates">${Object.entries(labels).map(([k,l])=>html`<label>${l}<input name="${k}" type="number" min="0" step="${k==="payout_percent"?1:0.01}" ${k==="payout_percent"?"":"required"} value="${rate[k]==null?"":rate[k]/(l.includes("₹")?100:1)}"></label>`)}
      <button class="btn">Save assumptions</button></form></details></div>`,
    mount(host,rerender){
      host.querySelector("#impact").onsubmit=e=>{
        e.preventDefault();
        const f=new FormData(e.target);
        day=f.get("day"); unit=f.get("unit"); demo=f.get("dataset")==="true"; rerender();
      };
      host.querySelector("#rates").onsubmit=async e=>{
        e.preventDefault();
        const body={};
        for(const [k,v] of new FormData(e.target)) body[k]=v===""?null:labels[k].includes("₹")?Math.round(Number(v)*100):Number(v);
        try { await api("/admin/pricing",{method:"PUT",body}); toast("Demo assumptions updated."); rerender(); }
        catch(err){toast(err.message,true);}
      };
    }};
}
