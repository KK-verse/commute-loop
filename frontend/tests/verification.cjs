// Run with the temporary local HTTPS fixture only.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL;
assert(process.env.LOCAL_HTTPS_TEST === "1" && new URL(base).hostname === "127.0.0.1");
(async()=>{
  const browser=await chromium.launch();
  const errors=[];
  async function session(driver) {
    const p=await browser.newPage({ignoreHTTPSErrors:true,viewport:{width:driver?390:1300,height:850}});
    p.setDefaultTimeout(15000);
    p.on("pageerror",e=>errors.push(e.message));
    await p.route("**/*",r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
    await p.goto(base+(driver?"/register?role=driver":"/login"));
    if(driver) await p.fill("[name=name]","Verification Fixture");
    await p.fill("[name=phone]",driver?"8888801234":"9000000000");
    await p.click("#f-phone button");
    await p.fill("[name=otp]",await p.textContent(".otp-test code"));
    await p.click("#f-code .btn:not(.ghost)");
    await p.waitForURL(base+(driver?"/onboarding":"/admin"));
    return p;
  }
  try {
    const d=await session(true);
    await d.click("#next");
    await d.fill("[name=lic]","UP16FIX00012");
    await d.click("#next");
    await d.fill("[name=reg]","UP16FX1234");
    await d.selectOption("[name=cat]","taxi");
    await d.fill("[name=cap]","3");
    await d.click("#next");
    await d.locator("label.chip").filter({hasText:"Sector 143"}).first().click();
    await d.click("#next");
    await d.waitForURL(base+"/driver");
    const a=await session(false);
    await a.goto(base+"/admin/vehicles");
    const card=a.locator("article").filter({hasText:"Verification Fixture"});
    await card.locator("[data-v=approved]").click();
    await a.click("[role=dialog] [data-r='1']");
    await card.locator("[data-v=suspended]").waitFor();
    await d.reload();
    await d.waitForSelector("#ride-day");
    assert.deepEqual(errors,[]);
    console.log("PASS driver signup, service area, vehicle approval, driver availability");
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
