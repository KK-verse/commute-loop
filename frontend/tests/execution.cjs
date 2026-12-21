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
  p.setDefaultTimeout(45000);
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


const phase=(p,x)=>p.waitForSelector('#trip-state[data-phase="'+x+'"]');
const step=async(p,action,confirm=false)=>{
  const res=p.waitForResponse(r=>r.url().endsWith("/actions"));
  await p.click('[data-step="'+action+'"]');
  if(confirm)await p.click("[role=dialog] [data-r='1']");
  const response=await res;
  const body=await response.json();
  assert(response.ok(),JSON.stringify(body));
  await phase(p,body.phase);
};
const get=(p,url)=>p.evaluate(async path=>(await import("/js/api.js")).api(path),url);
(async()=>{
 const b=await chromium.launch();
 try{
  const [r1,r2,r3,a,d]=await Promise.all(["301","302","303","000","401"].map((s,i)=>login(b,s,i===1?375:1280)));
  const passengers={Aarav:r1,Diya:r2,Ishaan:r3};
  for(const [p,from,to] of [[r1,"Sector 143","Windsor Grand"],[r2,"Sector 137","HCLTech Corporate Campus"],[r3,"Sector 137","Windsor Grand"]]){
    await p.goto(base+"/app/book");
    for(const [id,value] of [["Residential",from],["Corporate",to]]){
      await p.fill("#"+id,value);await p.press("#"+id,"Enter");
    }
    await p.getByText("Review commute",{exact:false}).first().click();
    await p.click("#confirm");
    await p.waitForURL(/app\/commute/);
  }
  const riders=[r1,r2,r3];
  assert.equal(b.contexts().length,5);
  await Promise.all(riders.map(p=>p.goto(base+"/app")));
  await d.reload();
  const reserve=async()=>{
    await d.waitForSelector(path);
    const accepted=d.waitForResponse(r=>r.url().endsWith("/groups/accept"));
    await d.click("#take-group");
    assert((await accepted).ok());
    const reserved=Date.now();
    await Promise.all(riders.map(p=>p.getByText(/Awaiting administrator approval/).waitFor()));
    console.log("reserve to three Home dashboards",Date.now()-reserved);
    for(const p of riders) assert.equal(await p.locator("[data-a]").count(),0);
    await a.goto(base+"/admin/matches");
    const approved=a.waitForResponse(r=>r.url().endsWith("/decision"));
    await a.click("article:has([data-ride]) [data-m=approve]");
    assert((await approved).ok());
    const approvedAt=Date.now();
    await Promise.all(riders.map(p=>p.getByRole("button",{name:"Accept Ride",exact:true}).waitFor()));
    console.log("approval to three invitations",Date.now()-approvedAt);
    for(const p of riders){
      await p.getByText("Decline Ride",{exact:true}).waitFor();
      await p.waitForSelector(path);
      await p.click("[data-a='1']");
      if(p!==r3)await p.getByText("You accepted",{exact:true}).waitFor();
      if(p===r1)assert.equal((await get(d,"/driver/dashboard")).reserved[0].status,"approved");
    }
    await d.locator("#ride-options").getByText("Confirmed",{exact:true}).waitFor();
  };
  await reserve();
  if(!process.env.TEST_EXCEPTION && process.env.TEST_GPS!=="1"){
    await a.goto(base+"/admin/reassignment");
    await a.getByText("No driver cancellations").waitFor();
    await d.click("#withdraw-group");
    await d.fill("[role=dialog] input","Vehicle issue");
    const cancelled=d.waitForResponse(r=>r.url().endsWith("/withdraw"));
    await d.click("[role=dialog] [data-r='1']");
    assert((await cancelled).ok());
    const closed=Date.now();
    await Promise.all([...riders.map(p=>p.getByText(/Last cancellation/).waitFor()),
      a.getByText(/Vehicle issue/).waitFor(),d.waitForSelector("#take-group")]);
    console.log("cancel to three passengers, admin and new recommendations",Date.now()-closed);
    assert.equal((await get(d,"/driver/earnings")).length,0);
    await reserve();
  }
  await Promise.all([d,a,r1,r2,r3].map(async p=>{
    await p.goto(base+(p===a?"/admin":p===d?"/driver":"/app")+"/live");
    if(p===a)await p.selectOption("#ride-scope","true");
    await phase(p,"scheduled");
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  }));
  const url="/rides/"+await d.inputValue("#journeys");
  const scheduled=await get(d,url);
  console.log("Scheduled",scheduled.stops.length,scheduled.gross,scheduled.day);
  if(process.env.TEST_EXCEPTION==="cancel"){
    await step(d,"cancel",true);
    await Promise.all([r1,a].map(p=>phase(p,"cancelled")));
    assert.equal((await get(d,"/driver/earnings")).length,0);
    console.log("PASS driver cancellation reached rider and admin");
    return;
  }
  const absent=process.env.TEST_EXCEPTION==="no_show"?scheduled.stops[0].trip:null;
  const gps=process.env.TEST_GPS==="1";
  await step(d,gps?"gps":"simulation");
  if(!gps)await d.selectOption("#sim-speed","120");
  const t=Date.now();
  await Promise.all([step(d,"start").then(()=>console.log("start",Date.now()-t)),
     phase(a,"en_route").then(()=>console.log("admin",Date.now()-t)),
     phase(r1,"en_route").then(()=>console.log("rider",Date.now()-t))]);
  if(gps){
    await d.context().grantPermissions([]);
    await d.click("#share-gps");
    await d.getByText(/permission denied/i).waitFor();
    await d.context().grantPermissions(["geolocation"]);
    await d.context().setGeolocation({latitude:28.5026,longitude:77.4262,accuracy:10});
    const started=Date.now();
    const update=d.waitForResponse(r=>r.url().endsWith("/location")&&!!r.request().postData());
    await d.click("#share-gps");
    assert((await update).ok());console.log("GPS receipt",Date.now()-started);
    await r1.locator("#trip-progress").filter({hasText:"±10"}).waitFor();
    console.log("GPS to rider",Date.now()-started);
    await d.click("#share-gps");
    await r1.locator("#trip-progress").filter({hasText:"GPS unavailable"}).waitFor();
    await step(d,"interrupt",true);
    console.log("PASS mocked GPS permission denial, grant, stop and interruption");return;
  }
  for(const stop of scheduled.stops){
    if(stop.trip===absent && stop.type==="dropoff")continue;
    if(stop.number>1)await step(d,"navigate");
    if(stop.number===2){
      const watching=absent?r2:r1;
      await Promise.all([d,watching,a].map(p=>p.waitForSelector(".trip-car")));
      const vehicle=d.locator(".trip-car");
      const before=await vehicle.getAttribute("style");
      await d.waitForFunction(old=>document.querySelector(".trip-car")?.getAttribute("style")!==old,before);
      await step(d,"pause"); await d.waitForSelector("[data-step=resume]");await step(d,"resume");
    }
    await step(d,"arrive");
    const rider=passengers[stop.name.split(" ")[0]];
    if(stop.trip===absent){
      await step(d,"no_show",true);
      await rider.locator("#trip-state").filter({hasText:"no show"}).waitFor();
      await rider.locator(".trip-car").waitFor({state:"detached"});
      assert.equal((await get(rider,url)).position,null);
      continue;
    }
    if(stop.type==="pickup")await step(rider,"board",true);
    const action=stop.type==="pickup"?"pickup":"dropoff";
    await d.waitForSelector("[data-step="+action+"]");
    const start=Date.now();await step(d,action);console.log(action,Date.now()-start);
  }
  const start=Date.now();
  await step(d,"complete");console.log("completion",Date.now()-start);
  await Promise.all([a,r1,r2,r3].map(p=>phase(p,absent?"partial":"completed")));
  const [money,impact,savings,trips]=await Promise.all([get(d,"/driver/earnings"),get(a,"/admin/impact?demo=true&day="+scheduled.day),
      get(r1,"/commuter/savings"),get(r1,"/commuter/trips")]);
  console.log("completion to analytics",Date.now()-start,JSON.stringify(impact.simulated),money[0].gross,savings.completed);
  if(absent){
    assert.equal(impact.partial.passengers,2);
    assert.equal(impact.partial.gross,scheduled.gross-scheduled.people.find(x=>x.trip===absent).share);
    assert.equal(money[0].gross,impact.partial.gross);
    console.log("PASS no-show and partial delivery, gross",impact.partial.gross);
    return;
  }
  assert.equal(impact.simulated.gross,scheduled.gross);
  assert.equal(money[0].gross,scheduled.gross);
  assert.equal(impact.completed.matches,0);
  assert(trips.some(x=>x.date>scheduled.day&&x.status==="MATCHING"));
  assert.deepEqual(errors,[]);
  console.log("PASS full trip, approvals, animation, financials, isolation and recurrence");
 }catch(e){for(const c of b.contexts())for(const p of c.pages())console.log(p.url(),(await p.innerText("body")).slice(-250));throw e;}
 finally{await b.close();}
})();
