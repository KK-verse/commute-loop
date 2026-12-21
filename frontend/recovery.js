// Network only. No cached pages, credentials or queued writes.
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.mode !== "navigate" || req.method !== "GET" || req.destination !== "document") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin ||
      !/^\/(?:$|(?:app|driver|admin|login|register|onboarding|map)(?:\/|$))/.test(url.pathname)) return;
  event.respondWith(navigate(req));
});

async function navigate(request) {
  try {
    const response = await fetch(request);
    if (![502,503,504].includes(response.status)) return response;
  } catch {
    // An offline navigation can also recover once the connection is back.
  }
  return new Response(`<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Reconnecting · CommuteLoop</title>
    <style>body{background:#f4f8fa;color:#132d47;font:17px/1.55 system-ui;margin:12vh auto;padding:24px;max-width:32rem}
    strong{color:#087765}button{background:#125cce;color:white;border:0;border-radius:10px;padding:12px 20px;font:inherit}</style>
    <strong>CommuteLoop</strong><h1>Reconnecting…</h1>
    <p role="status">The service may be waking up or your connection may be offline. We'll check again shortly.</p>
    <button>Try again now</button>
    <script>
      document.querySelector("button").onclick=()=>location.reload();
      let remaining=6;
      async function check(){
        try {
          const r=await fetch("/api/ready",{cache:"no-store",credentials:"omit",signal:AbortSignal.timeout(8000)});
          if(r.ok && (await r.json()).status==="ready"){location.reload();return;}
        } catch {}
        if(--remaining) setTimeout(check,5000);
        else {
          document.querySelector("h1").textContent="Still unavailable";
          document.querySelector("p").textContent="Automatic checks have stopped. Check your connection or try again later.";
        }
      }
      setTimeout(check,5000);
    </script></html>`,{status:503,headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store"}});
}
