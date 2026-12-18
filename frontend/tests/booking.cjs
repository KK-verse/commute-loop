// Run only on a disposable local database with OTP_TEST_MODE and DEMO_MODE enabled.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL || "http://127.0.0.1:8000";
assert(["localhost", "127.0.0.1"].includes(new URL(base).hostname));
const errors = [];

async function open(browser, width, geo) {
  const context = await browser.newContext({
    ignoreHTTPSErrors: process.env.LOCAL_HTTPS_TEST === "1",
    viewport: { width, height: 850 }, hasTouch: width < 600, isMobile: width < 600,
    geolocation: geo || undefined, permissions: geo ? ["geolocation"] : []
  });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  page.on("pageerror", e => errors.push(e.message));
  await page.route("https://**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === base) return route.continue();
    if (url.hostname === "tile.openstreetmap.org") {
      return route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>' });
    }
    if (!url.hostname.startsWith("fonts.")) errors.push(url.hostname);
    return route.abort();
  });
  return page;
}

async function signIn(page, phone, register = false) {
  await page.goto(base + (register ? "/register" : "/login"));
  if (register) await page.fill("[name=name]", "Pilot Rider");
  await page.fill("[name=phone]", phone);
  await page.click("#f-phone button");
  await page.fill("[name=otp]", await page.innerText(".otp-test code"));
  await page.click("#f-code .btn.block");
}

async function get(page, path) {
  return page.evaluate(async url => {
    const r = await fetch("/api" + url, { headers: { Authorization: "Bearer " + sessionStorage.cl_token } });
    if (!r.ok) throw Error("API " + r.status + " " + url);
    return r.json();
  }, path);
}

async function layout(page) {
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "page overflow");
  assert(!/bengaluru|bangalore|delhi|dwarka|gurugram|hyderabad|whitefield/i.test(await page.innerText("body")));
}

async function journey(browser, width, useGps) {
  const geo = { latitude: 28.5523, longitude: 77.3605, accuracy: 18 };
  const page = await open(browser, width, useGps ? geo : null);
  const phone = "98" + String(Date.now()).slice(-8);
  await signIn(page, phone, true);
  await page.waitForURL("**/app");
  assert(await page.evaluate(() => window.isSecureContext));
  await page.click("main a[href='/app/book']");
  await page.waitForSelector(".geo-pin");
  assert.equal(await page.locator(".Residential.geo-pin").count(), 13);
  assert.equal(await page.locator(".Corporate.geo-pin").count(), 9);
  await layout(page);
  if (useGps) {
    await page.click("#locate");
    await page.getByText(/Nearest pickup: Sector 46/).waitFor();
    assert.match(await page.innerText(".leaflet-tooltip-pane"), /±18 m/);
    await page.click("#show-all");
  } else {
    await page.click("#locate");
    await page.getByText(/permission denied/i).waitFor();
    assert.equal(await page.inputValue("#Residential"), "");
    await page.locator('[title="Sector 46"]').click();
    await page.click("#adjust");
    const pin = await page.locator(".chosen.Residential").boundingBox();
    await page.mouse.move(pin.x + 9, pin.y + 9);
    await page.mouse.down();
    await page.mouse.move(pin.x + 28, pin.y + 14, { steps: 8 });
    await page.mouse.up();
    await page.getByText("Adjusted pickup in Sector 46.").waitFor();
  }
  assert.equal(await page.inputValue("#Residential"), "Sector 46");
  if (useGps) {
    await page.tap("#Corporate");
    await page.fill("#Corporate", "wind");
    await page.getByRole("option", {name: /Windsor Grand/}).tap();
  } else {
    await page.fill("#Corporate", "125");
    assert.equal(await page.locator("[role=option]:visible").count(), 3);
    await page.press("#Corporate", "Escape");
    await page.click("#show-all");
    await page.locator('[title="Windsor Grand"]').click();
  }
  assert.equal(await page.inputValue("#Corporate"), "Windsor Grand");
  assert.equal(await page.locator(".geo-pin.chosen").count(), 2);
  assert(await page.evaluate(() => {
    const map = document.querySelector(".book-canvas").getBoundingClientRect();
    return [...document.querySelectorAll(".geo-pin.chosen")].every(pin => {
      const r = pin.getBoundingClientRect();
      return r.left >= map.left && r.right <= map.right && r.top >= map.top && r.bottom <= map.bottom;
    });
  }));
  await page.fill("[name=arrival]", "09:25");
  await page.fill("[name=departure]", "08:15");
  await page.click(".book-form button:not([type])");
  assert.match(await page.innerText("form [role=alert]"), /later/);
  await page.fill("[name=departure]", "18:10");
  await page.uncheck('[name=day][value="1"]');
  await page.uncheck('[name=day][value="3"]');
  await page.click(".book-form button:not([type])");
  await page.waitForSelector("dialog[open]");
  assert.equal((await get(page, "/commuter/profile")).home, null);
  await page.click("#edit");
  await page.click(".book-form button:not([type])");
  await page.click("#confirm");
  await page.waitForURL("**/app/commute");
  await page.waitForSelector(".saved-map .geo-pin");
  await layout(page);
  await page.reload();
  await page.waitForSelector(".saved-map .geo-pin");
  const p = await get(page, "/commuter/profile");
  assert.equal(p.city, "Noida");
  assert.equal(p.office.label, "Windsor Grand");
  assert.equal(p.home.label, "Sector 46");
  assert.deepEqual(p.working_days, [0,2,4]);
  assert.equal(p.arrival_time, "09:25");
  assert.equal(p.departure_time, "18:10");
  assert(p.home.pickup_longitude && p.home.pickup_longitude !== p.home.longitude);
  if (useGps) {
    assert.equal(p.home.pickup_latitude, geo.latitude);
    assert.equal(p.home.accuracy_m, 18);
  }
  assert.equal((await get(page, "/commuter/schedule")).length, 2);
  assert((await get(page, "/commuter/trips")).length > 0);
  await page.click("main a[href='/app/book']");
  await page.waitForSelector(".booking");
  assert.equal(await page.inputValue("#Corporate"), "Windsor Grand");
  if (useGps) {
    await page.context().setGeolocation({ latitude: 26, longitude: 75, accuracy: 25 });
    await page.click("#locate");
    await page.getByText(/limited to selected Noida/).waitFor();
    assert.equal(await page.inputValue("#Residential"), "Sector 46");
    await page.context().setGeolocation({ ...geo, accuracy: 900 });
    await page.click("#locate");
    await page.getByText(/Check your position near/).waitFor();
    await page.tap("#adjust");
    await page.getByText(/Drag the pin or tap/).waitFor();
    const center = await page.locator(".chosen.Residential").boundingBox();
    await page.touchscreen.tap(center.x + 25, center.y + 9);
    await page.getByText("Adjusted pickup in Sector 46.").waitFor();
    await page.tap("#adjust");
    await page.getByText(/Drag the pin or tap/).waitFor();
    const adjusted = await page.locator(".chosen.Residential").boundingBox();
    await page.touchscreen.tap(adjusted.x + 58, adjusted.y + 9);
    await page.getByText(/Drag the pin or tap/).waitFor({ state: "hidden" });
  } else {
    await page.click("a[href='/app/profile']:visible");
    await page.fill("input[name=company_name]", "Pilot Company");
    await page.selectOption("[name=preferred_vehicle]", "taxi");
    await page.click("#profile-form .btn");
    await page.getByText("Profile saved.").waitFor();
    const updated = await get(page, "/commuter/profile");
    assert.equal(updated.preferred_vehicle, "taxi");
    assert.equal(updated.company_name, "Pilot Company");
    assert.equal(updated.home.pickup_longitude, p.home.pickup_longitude);
  }
  await page.context().close();
  console.log(width, "registration, dashboard, map selection, review, save, reload and edit passed");
}

(async () => {
  const browser = await chromium.launch();
  try {
    await journey(browser, 1380, false);
    await journey(browser, 390, true);
    const page = await open(browser, 320);
    await signIn(page, "9000000102");
    await page.waitForURL("**/app");
    await page.click('main a[href="/app/book"]');
    await page.waitForSelector(".booking");
    await layout(page);
    await page.evaluate(() => Object.defineProperty(navigator, "geolocation", {value: undefined}));
    await page.click("#locate");
    await page.getByText(/Location is unavailable/).waitFor();
    await page.fill("#Residential", "unknown");
    await page.getByText("No matching Noida locations").waitFor();
    await page.fill("#Residential", "raipur");
    await page.press("#Residential", "Enter");
    assert.equal(await page.inputValue("#Residential"), "Raipur Khadar");
    await page.click(".book-form button:not([type])");
    await page.waitForSelector("dialog[open]");
    await layout(page);
    await page.context().close();
    const admin = await open(browser, 1280);
    await signIn(admin, "9000000000");
    await admin.waitForURL("**/admin");
    await admin.click('a[href="/admin/requests"]');
    await admin.getByText("Pilot Rider").first().waitFor();
    assert.match(await admin.innerText("main"), /Windsor Grand/);
    await layout(admin);
    const driver = await open(browser, 1280);
    await signIn(driver, "9000000201");
    await driver.waitForURL("**/driver");
    await driver.click('a[href="/driver/profile"]');
    await driver.getByText("Noida", {exact:true}).first().waitFor();
    await layout(driver);
    await driver.click('a[href="/onboarding?edit=1"]');
    await driver.click("#next");
    await driver.click("#next");
    await driver.click("#next");
    await driver.check('input[name=areas][value="Sector 137"]');
    await driver.click("#next");
    await driver.waitForURL("**/driver");
    assert((await get(driver, "/driver/profile")).service_areas.includes("Sector 137"));
    assert.deepEqual(errors, []);
    console.log("320px, unavailable location, admin and driver passed");
  } finally { await browser.close(); }
})();
