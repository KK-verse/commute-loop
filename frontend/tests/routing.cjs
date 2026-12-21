// Requires a disposable local FastAPI database with demo OTP and a running private OSRM.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL || "http://127.0.0.1:8000";
assert(["localhost", "127.0.0.1"].includes(new URL(base).hostname));
const pairs = [
  ["Sector 107", "Windsor Grand"],
  ["Sector 137", "HCLTech Corporate Campus"],
  ["Sector 93A", "Candor TechSpace"],
  ["Sector 104", "Advant Navis Business Park"]
];

async function test(browser, width) {
  const p = await browser.newPage({
    viewport: { width, height: 850 }, isMobile: width < 600, hasTouch: width < 600,
    ignoreHTTPSErrors: process.env.LOCAL_HTTPS_TEST === "1"
  });
  const errors = [];
  const calls = [];
  p.on("pageerror", e => errors.push(e.message));
  p.setDefaultTimeout(7000);
  await p.route("https://**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === base) return route.continue();
    if (url.hostname === "tile.openstreetmap.org") {
      return route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>' });
    }
    if (!url.hostname.startsWith("fonts.")) errors.push(url.hostname);
    return route.abort();
  });
  p.on("request", r => { if (r.url().endsWith("/api/maps/route")) calls.push(r.postDataJSON()); });
  await p.goto(base + "/login");
  await p.fill("[name=phone]", "9000000101");
  await p.click("#f-phone button");
  await p.fill("[name=otp]", await p.innerText(".otp-test code"));
  await p.click("#f-code .btn.block");
  await p.click("main a[href='/app/book']");
  const path = p.locator('.leaflet-overlay-pane path[stroke="#155de1"]');
  const nextRoute = () => p.waitForResponse(r => r.url().endsWith("/api/maps/route"));
  async function pick(id, name) {
    await p.fill("#" + id, name);
    await p.press("#" + id, "Enter");
    assert.equal(await p.inputValue("#" + id), name);
  }
  async function verify(promise, direction) {
    const response = await promise;
    assert.equal(response.status(), 200, await response.text());
    assert.match(response.headers()["cache-control"], /no-store/);
    const payload = await response.json();
    const route = payload.direction === direction ? payload : payload.opposite;
    const cost = payload.pricing[direction].cost;
    const rate = payload.pricing.rates;
    assert.equal(cost,Math.max(rate.minimum,Math.round(rate.base+rate.extra+
      route.distance_meters*rate.km/1000+route.duration_seconds*rate.minute/60)));
    assert.equal(payload.pricing.daily, payload.pricing.outbound.cost + payload.pricing.return.cost);
    assert.equal(payload.pricing.monthly,payload.pricing.daily*payload.pricing.days);
    assert.equal(route.source, "osrm");
    assert.equal(route.direction, direction);
    assert.equal(route.traffic_aware, false);
    assert(route.geometry.coordinates.length > 15);
    const label = (route.distance_meters / 1000).toFixed(2) + " km · ~" + Math.round(route.duration_seconds / 60) + " min";
    await p.getByText(label, { exact:true }).waitFor();
    await path.waitFor();
    assert.equal(await path.count(), 1);
    assert(await path.evaluate(el => el.parentElement.lastElementChild === el &&
      getComputedStyle(el).stroke === "rgb(21, 93, 225)"), "blue line must be above the white casing");
    assert.match(await p.innerText(".road-detail"), /No live traffic/);
    assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const rect = await path.boundingBox();
    const canvas = await p.locator(".book-canvas").boundingBox();
    assert(rect.width > 10 && rect.height > 10);
    assert(rect.x >= canvas.x && rect.y >= canvas.y && rect.x + rect.width <= canvas.x + canvas.width &&
      rect.y + rect.height <= canvas.y + canvas.height, "whole polyline must fit");
    return route;
  }
  await path.waitFor();
  for (const [home, office] of pairs) {
    await p.click('[data-drive=outbound]');
    const before = calls.length;
    const forward = nextRoute();
    await pick("Residential", home);
    assert.equal(await path.count(), 0);
    await pick("Corporate", office);
    const result = await verify(forward, "outbound");
    assert.equal(calls.length, before + 1);
    assert.equal(await p.innerText(".road-pair"), home + " → " + office);
    const back = forward;
    await p.click('[data-drive=return]');
    const reversed = await verify(back, "return");
    assert.equal(calls.length, before + 1);
    assert.equal(await p.innerText(".road-pair"), office + " → " + home);
    assert.notDeepEqual(reversed.geometry.coordinates, [...result.geometry.coordinates].reverse());
    console.log(width, home, office, result.distance_meters, result.duration_seconds, reversed.distance_meters, reversed.duration_seconds);
  }
  const cached = calls.length;
  await p.click('[data-drive=outbound]');
  await path.waitFor();
  assert.equal(calls.length, cached);
  await p.click(".book-form button:not([type])");
  const saved = nextRoute();
  await p.click("#confirm");
  await p.waitForURL("**/app/commute");
  await verify(saved, "outbound");
  const homeward = saved;
  await p.click('[data-drive=return]');
  await verify(homeward, "return");
  await p.click("main a[href='/app/book']");
  await path.waitFor();

  // Simulate a late response even if a browser transport ignores AbortSignal.
  await p.evaluate(() => {
    const fetch = window.fetch;
    window.fetch = async (url, options) => {
      if (url !== "/api/maps/route" || JSON.parse(options.body).pickup_zone !== "Sector 107") return fetch(url, options);
      const response = await fetch(url, { ...options, signal: undefined });
      await new Promise(resolve => window.releaseResponse = resolve);
      return response;
    };
  });
  await pick("Residential", "Sector 107");
  await p.waitForFunction(() => !!window.releaseResponse);
  const changed = nextRoute();
  await pick("Residential", "Sector 137");
  const latest = await verify(changed, "outbound");
  await p.evaluate(() => window.releaseResponse());
  await p.waitForTimeout(150);
  assert.match(await p.innerText(".road-metrics"), new RegExp((latest.distance_meters / 1000).toFixed(2)));
  assert.match(await p.innerText(".road-pair"), /Sector 137/);

  await p.route("**/api/maps/route", r => r.fulfill({status:503,json:{detail:"Road routing is unavailable."}}), {times:1});
  await pick("Corporate", "Windsor Grand");
  await p.getByText("Retry route").waitFor();
  assert.equal(await path.count(), 0);
  assert(!/km|min/.test(await p.innerText(".road-metrics")));
  assert.equal(await p.innerText(".road-cost"),"");
  const retried = nextRoute();
  await p.click(".road-retry");
  await verify(retried, "outbound");
  await p.click("#adjust");
  assert.equal(await path.count(), 0);
  await p.getByText(/OSM residential area/).waitFor();
  await p.waitForFunction(() => {
    const el=document.querySelector(".book-canvas"), rect=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(rect.right-16,rect.top+20));
  });
  const box = await p.locator(".book-canvas").boundingBox();
  await p.mouse.click(box.x + box.width - 16, box.y + 20);
  await p.getByText(/Outside this zone/).waitFor();
  await pick("Residential", "Sector 104");
  await p.click("#adjust");
  await p.getByText(/pilot radius/).waitFor();
  assert.deepEqual(errors, []);
  await p.close();
  console.log(width, "directions, saved view, fit, cache, stale response, retry and zone validation passed");
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [1380, 390]) await test(browser, width);
  } finally { await browser.close(); }
})();
