// Only run on a disposable test database with DEMO_MODE, MATCHING_DEMO and OTP_TEST_MODE.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL;
assert(base && ["localhost","127.0.0.1"].includes(new URL(base).hostname) && process.env.MATCHING_DEMO === "true");
const errors = [];
const path = '.ride-map .leaflet-overlay-pane path[stroke="#155de1"]';

async function login(browser, suffix, width=1360) {
  const p = await browser.newPage({ viewport:{width,height:900}, ignoreHTTPSErrors:process.env.LOCAL_HTTPS_TEST==="1",
    isMobile:width<600, hasTouch:width<600 });
  p.setDefaultTimeout(16000);
  p.on("pageerror", e=>{ console.error(e.message); errors.push(e.message); });
  await p.route("https://**/*", r=>{
    const url = new URL(r.request().url());
    if (url.origin===base) return r.continue();
    if (url.hostname==="tile.openstreetmap.org") return r.fulfill({ contentType:"image/svg+xml",
      body:'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>' });
    if (!url.hostname.startsWith("fonts.")) errors.push(url.hostname);
    return r.abort();
  });
  await p.goto(base+"/login");
  await p.fill("[name=phone]", "9000000"+suffix);
  await p.click("#f-phone button");
  await p.fill("[name=otp]", await p.innerText(".otp-test code"));
  await p.click("#f-code .btn.block");
  await p.waitForURL(/\/(driver|app|admin)$/);
  return p;
}

async function verify(p) {
  await p.waitForSelector(path);
  assert.equal(await p.locator(".ride-sequence li").first().isVisible(),true);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1),true);
  assert.ok(await p.locator(".ride-pin").count()>=3);
}

(async()=>{
  const browser = await chromium.launch();
  try {
    const booking = await login(browser,"301",390);
    await booking.goto(base+"/app/book");
    for(const [field,value] of [["Residential","Sector 143"],["Corporate","Windsor Grand"]]){
      await booking.fill("#"+field,value);
      await booking.press("#"+field,"Enter");
    }
    await booking.locator(".road-cost").filter({hasText:"241.72"}).waitFor();
    assert.match(await booking.innerText(".road-cost"),/Return.*₹/);
    await booking.getByText("Review commute",{exact:false}).first().click();
    await booking.click("#confirm");
    await booking.waitForURL(/app\/commute/);
    await booking.close();
    for (const width of [320,390,1360]) {
      const d=await login(browser,"401",width);
      await d.waitForSelector("#take-group");
      await verify(d);
      assert.match(await d.innerText(".shared-heading"),/Aarav/);
      assert.match(await d.innerText(".shared-heading"),/Diya/);
      assert.match(await d.innerText(".shared-heading"),/Ishaan/);
      assert.equal(await d.locator(".ride-sequence li").count(),6);
      assert.equal(await d.locator(".ride-pin").count(),5);
      const boxes = await d.locator(".ride-pin").evaluateAll(els=>els.map(el=>el.getBoundingClientRect().toJSON()));
      for (let i=0;i<boxes.length;i++) for (const other of boxes.slice(i+1)) {
        const b=boxes[i];
        assert.ok(b.right<=other.left || other.right<=b.left || b.bottom<=other.top || other.bottom<=b.top,
                  "Numbered route labels must not obscure each other");
      }
      await d.click("[data-stop='1']");
      await d.waitForSelector(".leaflet-popup-content");
      await d.click(".ride-reset");
      await d.click(".ride-breakdown summary");
      assert.equal(await d.locator(".ride-details").count(),3);
      if (width===320) {await d.close(); console.log("PASS 320px driver route"); continue;}
      assert.match(await d.innerText(".money-panel"),/308.25/);
      const first=await d.getAttribute("[data-ride]","data-ride");
      await d.selectOption("#ride-alternatives","1");
      assert.notEqual(await d.getAttribute("[data-ride]","data-ride"),first);
      await d.click("#choose-riders");
      assert.equal(await d.locator(".ride-candidates input").count(),6);
      assert.equal(await d.locator(".ride-candidates input:disabled").count(),3);
      async function pick(names) {
        for (const box of await d.locator(".ride-candidates input").all()) {
          if (await box.isChecked()) await box.uncheck();
        }
        for (const name of names) await d.locator(".ride-candidates label").filter({hasText:name}).locator("input").check();
        await d.click("#recalculate");
      }
      await pick(["Aarav","Meera"]);
      await d.getByText("The office times are too far apart.",{exact:false}).waitFor();
      await d.waitForSelector("#propose-group");
      await verify(d);
      await d.waitForSelector(".ride-compare");
      assert.match(await d.locator(".ride-note").first().innerText(),/Revised terms/);
      assert.equal(await d.locator("#take-group").count(),0);
      await d.click("#choose-riders");
      await pick(["Diya","Aarav"]);
      await d.waitForSelector("#take-group");
      await verify(d);
      assert.match(await d.innerText(".shared-heading"),/2\/3 seats/);
      assert.doesNotMatch(await d.innerText(".money-panel"),/308.25/);
      if (width===390) {
        assert.equal(await d.innerText("#take-group"),"Proceed with Selected Group");
        await d.click("#take-group");
        await d.getByText("Awaiting admin review",{exact:true}).waitFor();
        await d.click("#withdraw-group");
        await d.click("[role=dialog] [data-r='1']");
        await d.waitForSelector("#take-group");
        console.log("PASS lower-ranked pair reserved and withdrawn");
      } else {
        await d.click("#all-groups");
        await d.waitForSelector("#take-group");
      }
      await d.click("[data-shift=evening]");
      await d.waitForSelector("#take-group");
      assert.match(await d.innerText(".shared-heading"),/Homebound/);
      if (width===390) {
        await d.click("#dismiss-group");
        await d.click("[role=dialog] [data-r='1']");
        await d.waitForFunction(()=>document.querySelector(".ride-pool")?.textContent.includes("9 feasible"));
        await d.close();
        console.log("PASS mobile alternatives, manual modification, revised preview, evening rejection");
        continue;
      }
      await d.route("**/api/driver/groups/search",r=>r.fulfill({status:503,json:{detail:"Routing offline"}}),{times:1});
      await d.click("[data-shift=morning]");
      await d.waitForSelector("#retry-groups");
      assert.equal(await d.locator(path).count(),0);
      await d.click("#retry-groups");
      await d.waitForSelector("#take-group");
      await d.click("#take-group");
      await d.getByText("Awaiting admin review",{exact:true}).waitFor();
      const a=await login(browser,"000");
      await a.goto(base+"/admin/matches");
      await verify(a);
      await a.click("article:has([data-ride]) [data-m=approve]");
      await a.getByText("Awaiting rider responses",{exact:true}).waitFor();
      await a.goto(base+"/admin/reports");
      await a.selectOption("[name=dataset]","true");
      await a.click("#impact button");
      await a.getByText(/Synthetic demo ·/).waitFor();
      let last;
      for (const suffix of ["301","302","303"]) {
        const r=await login(browser,suffix,390);
        await verify(r);
        await r.click("a[href='/app/match']:has-text('Review shared rides')");
        await r.waitForSelector("[data-a='1']");
        await verify(r);
        assert.match(await r.innerText(".money-panel"),/Proposed fare.*₹/);
        if(suffix==="303") last=Date.now();
        await r.click("[data-a='1']");
        await r.getByText("You accepted",{exact:true}).waitFor();
        if (suffix==="303") {
          console.log("confirmation to commuter",Date.now()-last);
          await a.getByText("₹343.91",{exact:true}).waitFor();
          assert.match(await a.innerText("main"),/100%/);
          await r.goto(base+"/app/fares");
          await r.getByText("Projected savings").waitFor();
          assert.match(await r.innerText("main"),/124.12/);
          assert(await r.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
          await r.goto(base+"/app");
          await r.getByText(/Agreed fare/).waitFor();
          await r.getByText(/Assigned driver · Nikhil/).waitFor();
        }
        await r.close();
      }
      await a.setViewportSize({width:390,height:850});
      assert(await a.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
      await a.click("details.card summary");
      await a.fill("#rates [name=base]","45");
      const changed=a.waitForResponse(x=>x.url().endsWith("/admin/pricing") && x.request().method()==="PUT");
      await a.click("#rates button");
      assert.equal((await changed).status(),200);
      await a.waitForSelector("#rates [name=base]",{state:"attached"});
      await a.waitForFunction(()=>document.querySelector('#rates [name=base]')?.value==="45");
      await d.goto(base+"/driver/earnings");
      await d.getByText(/Gross ₹308.25/).waitFor();
      await d.goto(base+"/driver");
      await d.waitForSelector("#refresh-groups");
      await d.click("#refresh-groups");
      await d.locator("#ride-options").getByText("Confirmed",{exact:true}).waitFor();
      await d.goto(base+"/driver/route");
      await verify(d);
      console.log("PASS desktop, outage retry, driver reservation, admin review, three mobile approvals, confirmed route");
    }
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
})().catch(e=>{console.error(e); process.exitCode=1;});
