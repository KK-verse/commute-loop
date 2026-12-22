import { alerts } from "./alerts.js";
import { api, session, setUnauthorizedHandler, updates } from "./api.js";
import { $, html, icon, logo, toast } from "./ui.js";
import { landing, mountLanding } from "./views/landing.js";
import { authView } from "./views/auth.js";
import { getPilot } from "./noida.js";
import { onboarding } from "./views/onboarding.js";
import { commuterRoutes, commuterNav } from "./views/commuter.js";
import { driverRoutes, driverNav } from "./views/driver.js?v=rides-ecb5dec";
import { adminRoutes, adminNav } from "./views/admin.js";

import {live as liveTrips} from "./views/live.js";
const app = $("#app");
const HOME = { commuter: "/app", driver: "/driver", admin: "/admin" };
const NAVS = { commuter: commuterNav, driver: driverNav, admin: adminNav };
const ROLE_TABLES = { commuter: commuterRoutes, driver: driverRoutes, admin: adminRoutes };
for (const [role,home] of Object.entries(HOME)) {
  const href=home+"/live";
  NAVS[role].splice(1,0,{href,label:"Live trips",icon:"route"});
  ROLE_TABLES[role][href]=liveTrips;
}
export const config = { demo_mode: false, otp_test_mode: false, routing_is_simulated: true, maps: {} };

export function go(path, replace = false) {
  history[replace ? "replaceState" : "pushState"]({}, "", path);
  render();
}
setUnauthorizedHandler(() => { toast("Your session ended. Sign in again."); go("/login", true); });

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank") return;
  e.preventDefault();
  closeSheet();
  go(a.getAttribute("href"));
});
window.addEventListener("popstate", () => render());

function closeSheet() { document.querySelector(".sheet-back[data-nav]")?.remove(); }

function shell(role, active, user, content) {
  const nav = NAVS[role];
  const scope = role === "admin" ? "" : html`<span class="badge ${user.is_demo ? "orange" : "green"}">${user.is_demo ? "Demo Account" : "Regular Account"}</span>`;
  const link = (n) => html`<a href="${n.href}" data-link ${n.href === active ? html`aria-current="page"` : ""}>${icon(n.icon)}<span>${n.label}</span></a>`;
  const primary = nav.filter((n) => n.primary);
  const hasMore = nav.length > primary.length;
  const moreActive = !primary.some((n) => n.href === active);
  return html`<div class="shell">
    <aside class="side" aria-label="Main">
      ${logo(HOME[role])}
      <nav class="nav">${nav.map(link)}</nav>
      <div class="me">
        <div class="small muted" style="padding:0 12px 10px"><strong style="color:var(--navy)">${user.full_name}</strong><br>${user.role === "admin" ? "Administrator" : user.role === "driver" ? "Driver" : "Commuter"} ${scope}</div>
        <button class="btn ghost sm block" id="logout">${icon("logout")} Sign out</button>
      </div>
    </aside>
    <div class="main">
      <div class="topbar">${logo(HOME[role])}${scope}<button class="btn ghost sm" id="logout2" aria-label="Sign out">${icon("logout")}</button></div>
      <main id="main" class="page" tabindex="-1">${content}</main>
    </div>
    <nav class="bottom" aria-label="Main">
      ${primary.map((n) => html`<a href="${n.href}" data-link ${n.href === active ? html`aria-current="page"` : ""}>${icon(n.icon)}<span>${n.short || n.label}</span></a>`)}
      ${hasMore ? html`<button id="more" ${moreActive ? html`aria-current="page"` : ""}>${icon("more")}<span>More</span></button>` : ""}
    </nav>
  </div>`;
}

function openMore(role, active) {
  closeSheet();
  const back = document.createElement("div");
  back.className = "sheet-back"; back.dataset.nav = "1";
  back.innerHTML = `<div class="sheet" role="dialog" aria-label="All pages"><nav class="nav">${NAVS[role].map((n) =>
    html`<a href="${n.href}" data-link ${n.href === active ? html`aria-current="page"` : ""}>${icon(n.icon)}<span>${n.label}</span></a>`.s).join("")}</nav></div>`;
  back.addEventListener("click", (e) => { if (e.target === back) closeSheet(); });
  document.body.append(back);
}

async function logout() {
  try { await api("/auth/logout", { method: "POST" }); } catch {}
  session.clear();
  toast("You're signed out.");
  go("/", true);
}

function match(table, path) {
  if (table[path]) return table[path];
  return null;
}

const livePages = new Set(["/app/fares","/driver/earnings","/admin/reports","/driver","/driver/trips","/driver/route","/driver/requests",
  "/admin","/admin/vehicles","/admin/reassignment","/admin/requests","/admin/matches","/admin/trips","/admin/drivers","/admin/commuters",
  "/app","/app/match","/app/trips"]);
function watchPage(initial, generation) {
  let timer, controller;
  const blocked = () => document.hidden || document.querySelector('[role="dialog"],.group-finder[inert],details[open] #rates,#access[open]');
  async function check() {
    clearTimeout(timer);
    controller?.abort();
    if (generation !== renderToken || document.hidden) return;
    if (blocked()) { timer=setTimeout(check,1000); return; }
    controller = new AbortController();
    const {signal} = controller;
    let delay = 250;
    try {
      const next = await api("/revision?after="+(initial || ""), {signal});
      if (signal.aborted || generation !== renderToken || next === initial || blocked()) return;
      initial = next;
      alerts(session.user,location.pathname);
      const finder = document.querySelector(".group-finder");
      if (finder) finder.dispatchEvent(new Event("recheck"));
      else render();
    } catch { delay = 5000; }
    finally {
      if (!signal.aborted && generation === renderToken) timer=setTimeout(check,delay);
    }
  }
  check();
  window.addEventListener("focus", check);
  document.addEventListener("visibilitychange", check);
  updates?.addEventListener("message", check);
  return () => {
    clearTimeout(timer);
    controller?.abort();
    window.removeEventListener("focus",check);
    document.removeEventListener("visibilitychange",check);
    updates?.removeEventListener("message",check);
  };
}

let renderToken = 0;
let disposeLanding = null;
let disposeRoute = null;
async function render(retry=0) {
  disposeLanding?.();
  disposeLanding = null;
  disposeRoute?.();
  disposeRoute = null;
  const my = ++renderToken;
  const path = location.pathname.replace(/\/+$/, "") || "/";
  const user = session.user;
  alerts(user, path);
  window.scrollTo(0, 0);

  if (path === "/map") {
    document.title = "Noida map · CommuteLoop";
    const { mountMap } = await import("./views/noida-map.js");
    try {
      const pilot = await getPilot(config);
      if (my === renderToken) disposeRoute = mountMap(app, config.tiles, pilot);
    } catch (e) {
      if (my === renderToken) app.innerHTML = html`<main class="page"><p role="alert">${e.message}</p><a href="/map">Retry</a></main>`.s;
    }
    return;
  }
  if (path === "/") {
    app.innerHTML = landing(user, config).s;
    disposeLanding = mountLanding(app);
    document.title = "CommuteLoop · Your route. Your routine. One shared ride.";
    return;
  }
  if (path === "/login" || path === "/register") {
    if (user && session.token) { go(HOME[user.role], true); return; }
    authView(app, path === "/register" ? "register" : "login", config, (u) => {
      toast(`Welcome, ${u.full_name.split(" ")[0]}.`);
      go(u.onboarding_complete || u.role !== "driver" ? HOME[u.role] : "/onboarding", true);
    });
    return;
  }
  if (!user || !session.token) { go("/login", true); return; }

  // Fresh server view of the account (role and onboarding can change server-side).
  let me;
  try { me = await api("/auth/me"); }
  catch (e) {
    if (my === renderToken) app.innerHTML = html`<main class="page"><p role="alert">${e.message}</p><a href="${path}">Retry</a></main>`.s;
    if (e.status===503 && retry<6) setTimeout(()=>{ if (my===renderToken) render(retry+1); },5000);
    return;
  }
  if (my !== renderToken) return;
  session.setUser(me);

  if (path === "/onboarding") {
    if (me.role === "admin") { go(HOME.admin, true); return; }
    if (me.role === "commuter") { go("/app/book", true); return; }
    onboarding(app, me, config, (u) => { toast("Saved."); go(HOME[u.role], true); });
    return;
  }
  const area = path.split("/")[1];
  if (!["app", "driver", "admin"].includes(area)) { app.innerHTML = notFound().s; return; }
  if (HOME[me.role].slice(1) !== area) {
    toast("That area is for a different account type. Taking you to yours.", true);
    go(HOME[me.role], true); return;
  }
  if (me.role === "driver" && !me.onboarding_complete) { go("/onboarding", true); return; }
  if (me.role === "commuter" && !me.onboarding_complete && !["/app", "/app/book", "/app/safety", "/app/profile"].includes(path)) {
    go("/app/book", true);
    return;
  }

  const route = match(ROLE_TABLES[me.role], path);
  if (!route) { app.innerHTML = shell(me.role, path, me, html`<div class="empty"><h3>We can't find that page</h3><a class="btn" href="${HOME[me.role]}" data-link>Back to home</a></div>`).s; wire(me.role, path); return; }
  app.innerHTML = shell(me.role, path, me, html`<div class="empty muted">Loading…</div>`).s;
  wire(me.role, path);
  try {
    const live = livePages.has(path);
    const revision = live ? await api("/revision").catch(()=>null) : null;
    if (my !== renderToken) return;
    const out = await route(me, config);
    if (my !== renderToken) return;
    const host = $("#main");
    const showLink = [HOME[me.role], HOME[me.role]+"/trips","/driver/route"].includes(path);
    host.innerHTML = (showLink ? html`<div class="trip-shortcut"><a data-link href="${HOME[me.role]}/live">Live trips →</a></div>`.s : "") + out.html.s;
    const cleanup = out.mount?.(host, () => render(), go);
    const stop = live ? watchPage(revision,my) : null;
    disposeRoute = () => { stop?.(); if (typeof cleanup === "function") cleanup(); };
    document.title = `${out.title || "CommuteLoop"} · CommuteLoop`;
  } catch (e) {
    if (my !== renderToken) return;
    $("#main").innerHTML = html`<div class="notice red">${e.message}</div><p style="margin-top:16px"><button class="btn ghost sm" id="retry">Try again</button></p>`.s;
    $("#retry")?.addEventListener("click", () => render());
  }
}

function wire(role, path) {
  $("#logout")?.addEventListener("click", logout);
  $("#logout2")?.addEventListener("click", logout);
  $("#more")?.addEventListener("click", () => openMore(role, path));
}

const notFound = () => html`<div class="wrap" style="padding:80px 24px;text-align:center">${logo()}<h1 style="margin-top:36px">We can't find that page</h1><p class="muted" style="margin:12px 0 24px">The link may be old or mistyped.</p><a class="btn" href="/" data-link>Go to the home page</a></div>`;

(async () => {
  for (let attempt=0; ; attempt++) {
    try { Object.assign(config, await api("/config")); break; }
    catch (e) {
      const retry = attempt<6 && (e.status===503 || e.status===0);
      app.innerHTML = html`<main class="page" role="status">${e.message}
        ${retry ? "Reconnecting…" : html`<a href="">Retry</a>`}</main>`.s;
      if (!retry) return;
      await new Promise(resolve=>setTimeout(resolve,5000));
    }
  }
  if (config.cloud_demo && "serviceWorker" in navigator) {
    navigator.serviceWorker.register("/recovery.js", {updateViaCache:"none"}).catch(()=>{});
  }
  render();
})();
