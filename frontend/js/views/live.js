import {api} from "../api.js";
import {html, $, fmtDate, toast, cancelRideDialog, confirmDialog} from "../ui.js";
import {cash} from "./finance.js";
import {createMap} from "../maps.js";
import * as L from "../vendor/leaflet.js";

const terminal = phase => ["completed","partial","cancelled","interrupted"].includes(phase);
const driving = phase => ["en_route","in_progress"].includes(phase);
const words = x => x.replaceAll("_"," ");
const clock = t => new Date(t*1000).toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"});
const km = v => (v/1000).toFixed(2)+" km";
const button = (action,label,kind="") => html`<button type="button" class="btn ${kind}" data-step="${action}">${label}</button>`;

function controls(r,role) {
  const p=r.phase, sim=r.mode==="simulation", stop=r.stops.find(x=>x.number===r.index+1);
  if(terminal(p) || role==="admin") return "";
  if(role==="commuter") return p==="arrived" && stop?.type==="pickup" && r.people[0].status==="waiting"
    ? button("board","I'm in the vehicle") : "";
  const person=r.people.find(x=>x.trip===stop?.trip);
  let primary="";
  if(p==="scheduled") primary=html`${r.can_simulate ? button("simulation","Prepare simulation") : ""}${r.simulation_only ? "" : button("gps","Driver ready · GPS","navy")}`;
  if(p==="ready") primary=button("start",sim?"Start simulation":"Start trip");
  if(p==="at_stop") primary=button("navigate","Navigate to next stop");
  if(driving(p)) primary=button("arrive","Mark arrived");
  if(p==="arrived") primary=stop.type==="dropoff"?button("dropoff","Confirm drop-off"):
    person.status==="verified"?button("pickup","Confirm pickup"):
    html`<strong>Waiting for ${person.name} to confirm boarding</strong>
      ${button("no_show","No-show","ghost")}${button("cancel_seat","Cancel passenger","ghost")}`;
  if(p==="finish") primary=button("complete","Complete trip");
  return html`<div class="trip-controls">
    <p class="small muted">Only use these controls when safely stopped. ${sim || r.can_simulate && !r.mode?"Demo boarding uses the signed-in passenger account. No SMS is sent.":""}</p>
    <div class="row wrap">${primary}</div>
    ${sim && (driving(p)||p==="ready") ? html`<div class="row wrap">
      <label>Simulation speed <select id="sim-speed">${[1,10,30,60,120].map(v=>html`<option value="${v}" ${r.speed===v?"selected":""}>${v}×</option>`)}</select></label>
      ${driving(p)?button(r.moving?"pause":"resume",r.moving?"Pause":"Resume","ghost"):""}</div>`:""}
    ${r.mode==="gps" && r.started ? html`<div class="row wrap"><button id="share-gps" class="btn navy">Share GPS</button>
      <span class="small muted">Foreground only. Keep the page open. Background tracking is unreliable.</span></div>`:""}
    <div class="row wrap">${sim && r.started?button("reset","Reset simulation","ghost"):""}
      ${r.started?button("interrupt","Interrupt ride","ghost"):button("cancel","Cancel Ride","ghost")}</div>
  </div>`;
}

function status(r,role) {
  const mine=r.people[0];
  if(role==="commuter"){
    if(["cancelled","no_show","interrupted"].includes(mine.status)) return "Your ride · "+words(mine.status);
    if(mine.status==="delivered") return r.ended?"Your commute is complete":"You have reached your destination";
    if(mine.status==="onboard") return "Your journey is in progress";
    if(r.phase==="arrived" && r.stops.some(x=>x.number===r.index+1)) return mine.status==="verified"?"Boarding confirmed · Waiting for driver":"Your driver has arrived";
    if(r.started) return "Your driver is approaching your pickup";
  }
  return ({ready:"Driver preparing",scheduled:"Scheduled",en_route:"En route to pickup",arrived:"Arrived at stop",
    at_stop:"Ready for the next stop",in_progress:"Journey in progress",finish:"All stops visited",partial:"Partially completed"})[r.phase] || words(r.phase);
}

function card(r,role){
  return html`<div class="row wrap spread"><div><span class="badge ${r.mode==="simulation"?"orange":"green"}">${r.mode==="simulation"?"Simulated tracking":r.mode==="gps"?"GPS mode":"Scheduled"} · ${r.demo?"Demo":"Regular"}</span>
    <h2 id="trip-state" data-phase="${r.phase}">${status(r,role)}</h2></div>
    <div>${r.driver} · ${r.vehicle} · ${r.plate}<p class="small muted">Driver ${r.driver_status} · Vehicle ${r.vehicle_status}</p></div></div>
    <div class="trip-metrics">
      <div><small>Departure · IST</small><b>${r.departure}</b></div><div><small>Planned OSRM</small><b>${km(r.meters)}</b></div>
      <div><small>Est. driving</small><b>${(r.seconds/60).toFixed(1)} min</b></div>
      <div><small>${role==="commuter"?"Your fare":r.ended?"Completed gross":"Expected gross"}</small><b>${cash(r.gross)}</b></div>
      <div><small>On board</small><b>${r.occupied} / ${r.capacity}</b></div>
    </div>
    ${r.started?html`<p class="small">Started ${clock(r.started)} IST ${r.ended?" · Ended "+clock(r.ended)+" IST · Observed duration "+Math.round(r.ended-r.started)+" s":""}</p>`:""}
    ${r.reason?html`<p>${r.reason}</p>`:""}<div class="trip-people">${r.people.map(x=>html`<div><strong>${x.name}</strong> · ${x.pickup} · ${words(x.status)} · ${cash(x.share)} agreed
      ${x.picked?" · Picked up "+clock(x.picked):""}${x.dropped?" · Dropped off "+clock(x.dropped):""}</div>`)}</div>`;
}

function road(host,r,tiles){
  const map=createMap($("#trip-map",host),tiles);
  const points=r.coordinates.map(([lng,lat])=>L.latLng(lat,lng));
  const line=L.polyline(points,{color:"#175adc",weight:5}).addTo(map);
  map.fitBounds(line.getBounds(),{padding:[30,30],maxZoom:16});
  const cumulative=[0];
  for(let i=1;i<points.length;i++) cumulative.push(cumulative[i-1]+points[i].distanceTo(points[i-1]));
  const scale=cumulative.at(-1)/r.meters;
  r.stops.forEach(x=>{
    const cls=x.number<=r.index?"past":x.number===r.index+1?"next":"";
    L.marker([x.lat,x.lng],{icon:L.divIcon({className:"trip-pin "+cls,html:String(x.number),iconSize:[26,26]})}).addTo(map);
  });
  let vehicle,frame,previous=0;
  function draw(t){
    if(t-previous<45) { frame=requestAnimationFrame(draw); return; }
    previous=t;
    const s=r.current;
    const now=s.now+(performance.now()-s.received)/1000;
    const label=$("#trip-progress",host);
    let pos,angle=0,meters=s.position, note="";
    if(s.mode==="simulation" && s.started && !s.ended && meters!=null){
      if(s.moving) meters=Math.min(s.target,meters+(now-s.now)*s.speed*Math.max(1,s.meters/Math.max(1,s.seconds)));
      const m=meters*scale;
      let i=1;
      while(i<points.length-1 && cumulative[i]<=m) i++;
      const a=points[i-1],b=points[i],f=Math.min(1,(m-cumulative[i-1])/(cumulative[i]-cumulative[i-1]||1));
      pos=[a.lat+(b.lat-a.lat)*f,a.lng+(b.lng-a.lng)*f];
      angle=Math.atan2(b.lng-a.lng,b.lat-a.lat)*180/Math.PI;
      const arrive=$('[data-step="arrive"]',host);
      if(arrive) arrive.disabled=meters<s.target-.1;
      note="Simulated · "+km(Math.max(0,s.meters-meters))+" remaining";
    } else if(s.mode==="gps" && s.started && !s.ended) {
      const fix=s.fix;
      note=fix?"±"+Math.ceil(fix.accuracy)+" m · "+clock(fix.timestamp)+" IST":"GPS unavailable";
      if(fix && (s.stale || now-fix.timestamp>30)) note="Stale GPS · "+note;
      else if(fix){
        pos=[fix.lat,fix.lng];
        let best=Infinity;
        points.forEach((p,i)=>{const d=p.distanceTo(pos);if(d<best){best=d;meters=cumulative[i]/scale;}});
        if(best<200) note+=" · ~"+km(Math.max(0,s.meters-meters))+" remaining";
        else {note+=" · Away from planned route"; meters=null;}
      }
    }
    if(pos){
      if(!vehicle) vehicle=L.marker(pos,{zIndexOffset:900,icon:L.divIcon({className:"trip-car",iconSize:[36,36],
        html:'<svg viewBox="0 0 36 36"><path fill="white" d="M18 5 29 30 18 25 7 30Z"/></svg>'})}).addTo(map);
      vehicle.setLatLng(pos);
      vehicle.getElement().firstChild.style.transform="rotate("+angle+"deg)";
      const next=s.stops.find(x=>x.number>s.index);
      if(next && meters!=null){
        const eta=Math.max(0,next.target-meters)*s.seconds/s.meters;
        note+=" · Stop "+next.number+" in ~"+Math.ceil(eta/60)+" min (planned)";
      }
    } else if(vehicle) {vehicle.remove();vehicle=null;}
    label.textContent=note||"Planned route · No measured distance";
    frame=requestAnimationFrame(draw);
  }
  frame=requestAnimationFrame(draw);
  return ()=>{cancelAnimationFrame(frame);map.remove();};
}

export async function live(me,config){
  const admin=me.role==="admin";
  return {title:"Live trips",html:html`<header><h1>Live trips</h1><p>Confirmed journeys · Noida · IST</p></header>
    <section class="card stack trip-board">
      <div class="row wrap">${admin?html`<label>Scope <select id="ride-scope"><option value="false">Regular accounts</option><option value="true">Demo accounts</option></select></label>`:""}
      <label>Journey <select id="journeys"></select></label></div>
      <div id="trip-error" role="alert"></div>
      <div id="running" hidden>
        <div id="trip-info"></div>
        <div class="trip-grid"><div><div id="trip-map"></div><div hidden class="geo-alert">Tiles unavailable. Use the stop list.</div>
        <p id="trip-progress"></p></div><div><div id="trip-next"></div><div id="trip-tools"></div></div></div>
        <p id="gps-error" role="status"></p>
        <p class="small muted">Only delivered journeys earn their agreed fare. Missed or cancelled seats are never redistributed. No payments are collected.</p>
      </div>
    </section>`,
    mount(host){
      const get=q=>$(q,host), select=get("#journeys"), scope=get("#ride-scope");
      let active,sequence=0,watch=null,cleanup,stopped=false,busy=false,last=0,writing=false,revision="";
      const controller=new AbortController(), signal=controller.signal;
      const suffix=()=>"?demo="+(scope?.value||"false");
      const error=m=>{get("#trip-error").textContent=m;};
      const gps=m=>{get("#gps-error").textContent=m;};
      function stopGPS(){
        if(watch!==null) {
          navigator.geolocation.clearWatch(watch);
          watch=null;
          if(active) api("/rides/"+active.id+"/location",{method:"PUT",body:null}).catch(()=>{});
        }
      }
      function clear(){
        stopGPS(); cleanup?.(); active=null; cleanup=null;
        get("#running").hidden=true; gps("");
      }
      function share(){
        const path="/rides/"+active.id+"/location";
        if(watch!==null){stopGPS();gps("GPS disabled");refresh();return;}
        if(!navigator.geolocation){gps("GPS unavailable on this device");return;}
        const id=active.id;
        gps("Waiting for browser permission…");
        watch=navigator.geolocation.watchPosition(async fix=>{
          if(stopped || id!==active?.id || watch===null || writing || Date.now()-last<5000)return;
          if(fix.coords.accuracy>100){gps("Unreliable GPS reading · accuracy over 100 m");return;}
          writing=true;last=Date.now();
          try {
            await api(path,{method:"PUT",body:{lat:fix.coords.latitude,lng:fix.coords.longitude,accuracy:fix.coords.accuracy,timestamp:fix.timestamp/1000}});
            gps("GPS sharing enabled");
          } catch(e){gps(e.message);}
          finally {writing=false;}
        },e=>{
          stopGPS();gps(e.code===1?"GPS permission denied. Sharing stopped.":"Location interrupted. Try sharing again.");
          refresh();
        },{enableHighAccuracy:true,maximumAge:0,timeout:15000});
        get("#share-gps").textContent="Stop sharing GPS";
      }
      function display(r){
        r.received=performance.now();
        const changed=!active || active.id!==r.id;
        if(changed) clear();
        if(r.ended)stopGPS();
        get("#running").hidden=false;
        get("#trip-info").innerHTML=card(r,me.role).s;
        get("#trip-next").innerHTML=html`<ol class="trip-stops">${r.stops.map(x=>html`<li class="${x.number<=r.index?"past":x.number===r.index+1?"next":""}">
          <b>${x.number}</b><span>${x.type} · ${x.name}<br><strong>${x.label}</strong></span><time>${x.eta}</time></li>`)}</ol>`.s;
        const markup=controls(r,me.role);
        get("#trip-tools").innerHTML=markup.s||"";
        const gpsButton=get("#share-gps");
        if(gpsButton){gpsButton.onclick=share;if(watch!==null)gpsButton.textContent="Stop sharing GPS";}
        const speed=get("#sim-speed");
        if(speed && r.phase!=="ready")speed.onchange=()=>send("speed");
        if(!active || active.index!==r.index || active.phase!==r.phase){
          cleanup?.();
          const state={...r,current:r};
          cleanup=road(host,state,config.tiles);
          active=state;
        } else {active.current=r;Object.assign(active,r);}
      }
      async function refresh(){
        const seq=++sequence;
        try {
          const list=await api("/rides"+suffix(),{signal});
          if(stopped||seq!==sequence)return;
          const id=list.find(x=>x.id===select.value)?.id||list.find(x=>!terminal(x.phase))?.id||list[0]?.id;
          select.innerHTML=html`${list.map(x=>html`<option value="${x.id}">${fmtDate(x.day)} · ${x.direction} · ${x.driver} · ${words(x.phase)}</option>`)}`.s;
          if(!id){clear();error("No confirmed journeys in this scope yet.");return;}
          select.value=id;
          const r=await api("/rides/"+id+suffix(),{signal});
          if(!stopped&&seq===sequence){error("");display(r);}
        }catch(e){if(!stopped&&seq===sequence){clear();error(e.message);}}
      }
      async function send(step){
        if(!active||busy)return;
        const r=active, version=r.version;
        const body={action:step,version,speed:Number(get("#sim-speed")?.value||30)};
        if(["gps","simulation"].includes(step))Object.assign(body,{action:"ready",mode:step});
        busy=true;
        try {
          if(step==="cancel"){
            const reason=await cancelRideDialog();
            if(!reason)return;
            body.reason=reason;
          }
          if(["no_show","cancel_seat","interrupt","reset","board"].includes(step) &&
            !await confirmDialog({title:words(step)+"?",body:step==="board"?"Confirm only when inside the assigned vehicle.":"This changes only this dated ride. Check the selected passenger and stop.",confirmText:"Confirm"}))return;
          await api("/rides/"+r.id+"/actions",{method:"POST",body});
        }catch(e){toast(e.message,true);}
        finally{busy=false;if(!stopped)await refresh();}
      }
      get("#trip-tools").onclick=e=>{if(e.target.dataset.step)send(e.target.dataset.step);};
      if(scope)scope.onchange=()=>{clear();select.innerHTML="";refresh();};
      select.onchange=()=>{clear();refresh();};
      async function follow(){
        while(!stopped){
          try{
            const v=await api("/revision?locations=true&after="+revision,{signal});
            if(stopped)return;
            if(v!==revision||!active){revision=v;await refresh();}
          }catch{if(!stopped){error("Connection interrupted. Retrying…");revision="";await new Promise(resolve=>setTimeout(resolve,3000));}}
        }
      }
      follow();
      window.addEventListener("pagehide",stopGPS);
      return ()=>{stopped=true;controller.abort();window.removeEventListener("pagehide",stopGPS);clear();};
    }};
}
