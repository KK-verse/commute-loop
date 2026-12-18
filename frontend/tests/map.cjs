const {chromium}=require("playwright");
const assert=require("node:assert/strict");
(async()=>{
  const browser=await chromium.launch();
  const base=process.env.BASE_URL || "http://127.0.0.1:8000";
  try {
    for(const width of [1280,375,320]){
      const page=await browser.newPage({viewport:{width,height:810},
        ignoreHTTPSErrors: process.env.LOCAL_HTTPS_TEST==="1" && new URL(base).hostname==="127.0.0.1"});
      const errors=[];
      page.setDefaultTimeout(3500);
      page.on("pageerror",e=>errors.push(e.message));
      await page.route("https://**/*",r=>new URL(r.request().url()).origin===base ? r.continue() : r.abort());
      await page.route("https://tiles.example.org/**",r=>r.fulfill({contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"/>'}));
      await page.route("**/api/config",async r=>r.fulfill({json:{...await (await r.fetch()).json(),tiles:{url:"https://tiles.example.org/{z}/{x}/{y}.png",credit:"Test tiles"}}}));
      await page.goto(base+"/map");
      const pins=page.locator(".geo-pin");
      async function check(n){
        await page.waitForTimeout(120);
        assert.equal(await pins.count(),n);
        assert.equal(await page.locator(".geo-results button").count(),n);
        assert(await page.evaluate(()=>{
          const rect=document.querySelector(".geo-map").getBoundingClientRect();
          return document.documentElement.scrollWidth<=innerWidth && [...document.querySelectorAll(".geo-pin")].every(pin=>{
            const p=pin.getBoundingClientRect();
            return p.left>=rect.left && p.right<=rect.right && p.top>=rect.top && p.bottom<=rect.bottom;
          });
        }),"fit and overflow at "+width);
      }
      await page.waitForSelector(".leaflet-tile-loaded");
      await check(22);
      assert.match(await page.innerText(".leaflet-control-attribution"),/Test tiles.*OpenStreetMap/);
      for(const [type,count,color] of [["Residential",13,"rgb(9, 131, 76)"],["Corporate",9,"rgb(23, 100, 218)"]]){
        await page.click("[data-type="+type+"]");
        await check(count);
        assert.equal(await pins.first().evaluate(el=>getComputedStyle(el).backgroundColor),color);
      }
      await page.fill("input","Raipur");
      await check(0);
      await page.click("[data-type=All]");
      await check(1);
      await pins.first().click();
      assert.match(await page.innerText(".leaflet-popup"),/Raipur Khadar/);
      await page.fill("input","sector-125");
      await check(3);
      await page.click(".geo-results button");
      await page.locator(".leaflet-popup").filter({hasText:"Windsor IT Park"}).waitFor();
      await page.click("#fit");
      await check(3);
      const pos=()=>pins.first().evaluate(el=>el.style.transform);
      const start=await pos();
      await page.click(".leaflet-control-zoom-in");
      assert.notEqual(await pos(),start);
      await page.click(".leaflet-control-zoom-out");
      await page.click("#fit");
      await page.fill("input","");
      if(width===1280){
        for(const row of await page.locator(".geo-results button").all()){
          const name=await row.locator("strong").innerText();
          await row.click();
          await page.locator(".leaflet-popup").getByText(name,{exact:true}).waitFor();
        }
        await page.click("#fit");
      }
      if(width===320) await page.evaluate(()=>Object.defineProperty(document,"fullscreenEnabled",{value:false}));
      await page.click("#expand");
      await page.getByText("Exit fullscreen").waitFor();
      await check(22);
      await page.click("#expand");
      await check(22);
      await page.click(".geo header a");
      await page.click('a[href="/map"]');
      await page.waitForSelector(".geo-pin");
      await check(22);
      assert.deepEqual(errors,[]);
      console.log(width,"passed");
      await page.close();
    }
  }finally{await browser.close()}
})()
