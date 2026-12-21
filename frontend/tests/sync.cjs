// Only run on a disposable test database with DEMO_MODE, MATCHING_DEMO and OTP_TEST_MODE.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL;
assert(base && ["localhost","127.0.0.1"].includes(new URL(base).hostname) && process.env.MATCHING_DEMO === "true");
const errors = [];
const path = '.ride-map .leaflet-overlay-pane path[stroke="#155de1"]';

async function login(browser, suffix, width=1360, context=browser) {
  const p = await context.newPage({ viewport:{width,height:900}, ignoreHTTPSErrors:process.env.LOCAL_HTTPS_TEST==="1",
    isMobile:width<600, hasTouch:width<600 });
  p.setDefaultTimeout(35000);
  p.on("pageerror", e=>{ console.error(e.message); errors.push(e.message); });
  await p.route("https://**/*", r=>{
    const url = new URL(r.request().url());
    if (url.origin===base) return r.continue();
    if (url.hostname==="tile.openstreetmap.org") return r.fulfill({ contentType:"image/svg+xml",
      body:'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>' });
    if (!url.hostname.startsWith("fonts.")) errors.push(url.hostname);
    return r.abort();
  });
  if (suffix==="401") {
    await p.route("**/api/config",route=>route.fulfill({status:502,body:"Bad Gateway"}),{times:1});
  }
  await p.goto(base+"/login");
  if (suffix==="401") await p.getByText(/Reconnecting/).waitFor();
  await p.fill("[name=phone]", "9000000"+suffix);
  await p.click("#f-phone button");
  await p.fill("[name=otp]", await p.innerText(".otp-test code"));
  await p.click("#f-code .btn.block");
  await p.waitForURL(/\/(driver|app|admin)$/);
  return p;
}


(async()=>{
  const browser=await chromium.launch();
  try {
    const d=await login(browser,"401");
    await d.waitForSelector("#take-group");
    const old=await d.getAttribute("[data-ride]","data-ride");
    const a=await login(browser,"000");
    await a.goto(base+"/admin/requests");
    await a.locator("tr").filter({hasText:"Aarav"}).filter({hasText:"Sector 143"}).waitFor();
    const p=await login(browser,"301");
    await p.goto(base+"/app/book");
    await p.waitForSelector(".road-metrics");
    const ms=()=>Date.now();
    for (const [field,value] of [["Residential","Sector 137"],["Corporate","HCLTech Corporate Campus"]]) {
      await p.fill("#"+field,value);
      const route=p.waitForResponse(r=>r.url().endsWith("/maps/route") && r.ok());
      const t=ms();
      await p.press("#"+field,"Enter");
      const r=await (await route).json();
      await p.getByText((r.distance_meters/1000).toFixed(2)+" km · ~"+Math.round(r.duration_seconds/60)+" min",{exact:true}).waitFor();
      console.log(field,"to route visible",ms()-t);
    }
    await p.fill("[name=arrival]","09:01");
    await p.getByText("Review commute",{exact:false}).first().click();
    await p.waitForSelector("#confirm");
    let saveStart, searchStart;
    p.on("request",r=>{if(r.url().endsWith("/commuter/onboarding")) saveStart=ms();});
    d.on("request",r=>{if(r.url().endsWith("/groups/search")) searchStart=ms();});
    const saved=p.waitForResponse(r=>r.url().endsWith("/commuter/onboarding"));
    await p.click("#confirm");
    const res=await saved;
    assert(res.ok());
    const t=ms();
    console.log("save request",t-saveStart);
    await Promise.all([
      d.waitForFunction(previous=>document.querySelector("[data-ride]") && document.querySelector("[data-ride]").dataset.ride!==previous,old)
        .then(()=>console.log("driver auto refresh",ms()-t,"search to visible",ms()-searchStart)),
      a.locator("tr").filter({hasText:"Aarav"}).filter({hasText:"Sector 137"}).filter({hasText:"HCLTech"}).waitFor()
        .then(()=>console.log("admin auto refresh",ms()-t))
    ]);
    // Keep the picker open while another session changes a dated trip.
    await d.click("#choose-riders");
    const checked=()=>d.locator(".ride-candidates input:checked").evaluateAll(nodes=>nodes.map(x=>x.value).sort());
    const selection=await checked();
    const update=res.request().postDataJSON();
    update.arrival_time="09:02";
    await p.evaluate(async body=>(await import("/js/api.js")).api("/commuter/onboarding",{method:"PUT",body}),update);
    const changed=ms();
    await d.locator(".ride-candidates label").filter({hasText:"Aarav"}).filter({hasText:"9:02"}).waitFor({timeout:8000});
    console.log("open picker refresh",ms()-changed);
    assert.deepEqual(await checked(),selection);
    await d.click("#all-groups");
    await d.waitForSelector("#take-group");
    const name=(await d.innerText(".shared-heading h3")).split(" · ")[0];
    const r= name==="Aarav" ? p : await login(browser,({Diya:"302",Ishaan:"303",Kavya:"304"})[name]);
    await r.goto(base+"/app");
    await r.waitForSelector(".week");
    const accepted=d.waitForResponse(r=>r.url().endsWith("/groups/accept"));
    await d.click("#take-group");
    assert((await accepted).ok());
    const t2=ms();
    await r.getByText(/awaiting administrator approval/i).waitFor();
    console.log("accept to commuter",ms()-t2);
    // Deliberate shared-context regression check, separate from the role workflow above.
    const ctx=await browser.newContext({ignoreHTTPSErrors:true});
    const one=await login(browser,"302",1360,ctx);
    const two=await login(browser,"000",1360,ctx);
    await one.reload();
    await one.waitForSelector(".week");
    assert.equal(await one.evaluate(()=>JSON.parse(sessionStorage.cl_user).role),"commuter");
    assert.equal(await two.evaluate(()=>JSON.parse(sessionStorage.cl_user).role),"admin");
    assert.equal(await two.evaluate(()=>localStorage.cl_token),undefined);
    await two.click("#logout");
    await two.waitForURL(base+"/");
    await one.reload();
    await one.waitForSelector(".week");
    assert.deepEqual(errors,[]);
    console.log("PASS shared-browser tab isolation, logout, cross-context synchronization");
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
