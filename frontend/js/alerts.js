import { api, session } from "./api.js";
import { html } from "./ui.js";

let owner, panel, timer, checking = false;
const allowed = () => owner && session.user?.id === owner && !document.hidden &&
  !location.pathname.endsWith("/live") && !document.querySelector("dialog[open],[role=dialog],.leaflet-dragging");

function display(n, role) {
  const admin = role === "admin";
  const target = admin ? (n.kind === "proposal" ? "/admin/matches" : n.kind === "rematch" ? "/admin/trips" : "/admin/reassignment")
    : role === "driver" ? "/driver" : "/app";
  panel?.remove();
  clearTimeout(timer);
  panel = document.createElement("aside");
  panel.setAttribute("role","status");
  panel.className = "card stack";
  panel.style.cssText = "position:fixed;right:12px;top:12px;z-index:2100;max-width:min(350px,calc(100vw - 24px));padding:15px;box-shadow:0 8px 32px #0c21392b;gap:6px";
  panel.innerHTML = html`<div class="row spread"><strong>${n.title}</strong>
    <button class="btn ghost sm" aria-label="Dismiss notification">×</button></div>
    <p class="small" style="overflow-wrap:anywhere">${n.body}</p><a href="${target}" class="link" data-link>${admin?"Review":n.kind==="invitation"?"Review invitation":n.kind==="verification"?"View status":"View ride"}</a>`.s;
  panel.querySelector("button").onclick = () => panel.remove();
  panel.querySelector("a").onclick = () => {
    panel.remove();
    api("/notifications/"+n.id+"/read",{method:"POST"}).catch(()=>{});
  };
  document.body.append(panel);
  timer = setTimeout(()=>panel.remove(),8000);
}

async function check() {
  if (!allowed() || checking) return;
  checking = true;
  try {
    const rows = await api("/notifications/pending");
    // Deliver in order so a final confirmation supersedes individual responses.
    for (const n of rows.reverse()) {
      if (!allowed()) break;
      const claim = await api("/notifications/"+n.id+"/delivered",{method:"POST"});
      if (claim.show && allowed()) display(n,session.user.role);
    }
  } catch { /* Retry on the next visible refresh. */ }
  finally { checking = false; }
}

export function alerts(user,path) {
  if (owner !== user?.id || path.endsWith("/live")) panel?.remove();
  owner = user?.id;
  check();
}
document.addEventListener("visibilitychange",check);
setInterval(check,5000);
