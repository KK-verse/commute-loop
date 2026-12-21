// Disposable local test site only. Register fresh, regular accounts for the PGL routes.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL;
assert(process.env.MATCHING_DEMO==="true" && ["localhost","127.0.0.1"].includes(new URL(base).hostname));
const errors = [];
async function account(browser,n,role) {
  const p = await browser.newPage({ignoreHTTPSErrors:true,viewport:{width:n===4?390:1200,height:890}});
  p.setDefaultTimeout(40000);
  p.on("pageerror",e=>errors.push(e.message));
  await p.route("**/*",r=>new URL(r.request().url()).origin===base ? r.continue() : r.abort());
  await p.goto(base+"/login");
  await p.evaluate(async({n,role})=>{
    const {api,session}=await import("/js/api.js");
    const phone="9000000"+String(n).padStart(3,"0");
    const purpose=role?"register":"login";
    const {test_otp:otp}=await api("/auth/request-otp",{method:"POST",body:{phone,purpose}});
    const {user,token}=await api("/auth/"+purpose,{method:"POST",body:{phone,otp,role,full_name:n===1?"PGL":"PGL"+n}});
    session.set(token,user);
  },{n,role});
  return p;
}
const request=(p,path,method="GET",body)=>p.evaluate(async args=>
  (await import("/js/api.js")).api(args.path,args),{path,method,body});
async function book(p,from,to) {
  await p.goto(base+"/app/book");
  for(const [field,value] of [["Residential",from],["Corporate",to]]) {
    await p.fill("#"+field,value);
    await p.press("#"+field,"Enter");
  }
  await p.fill("[name=arrival]","09:00");
  await p.getByText("Review commute",{exact:false}).first().click();
  await p.click("#confirm");
  await p.waitForURL(/app\/commute/);
}
(async()=>{
  const b=await chromium.launch();
  try {
    const [a,d,demo,...riders]=await Promise.all([account(b,0),account(b,4,"driver"),account(b,401),
      ...[1,2,3].map(n=>account(b,n,"commuter"))]);
    assert.equal(b.contexts().length,6);
    const profile={full_name:"PGL4",city:"Noida",licence_number:"UP16PGL00004",
      vehicle:{registration_number:"UP16PG0004",category:"taxi",model:"Test taxi",permitted_passenger_capacity:3},
      morning_start:"07:30",morning_end:"10:00",available_days:[0,1,2,3,4],service_areas:["Sector 150"]};
    await request(d,"/driver/onboarding","PUT",profile);
    const driver=(await request(a,"/admin/drivers")).find(x=>x.name==="PGL4");
    await request(a,"/admin/drivers/"+driver.id+"/verification","POST",{decision:"approved"});
    await d.goto(base+"/driver");
    await d.waitForSelector(".ride-pool");
    await Promise.all([book(riders[0],"Sector 44","BITS Tower"),book(riders[1],"Sector 104","Windsor IT Park"),
                       book(riders[2],"Sector 93A","Windsor IT Park")]);
    await d.locator("#ride-options").getByText(/neither endpoint/).waitFor();
    profile.service_areas=["BITS Tower","Windsor IT Park","Sector 44","Sector 104","Sector 93A"];
    await request(d,"/driver/onboarding","PUT",profile);
    await d.waitForSelector("#take-group");
    const slot={day:await d.inputValue("#ride-day"),direction:"morning"};
    const search=(p,extra={})=>request(p,"/driver/groups/search","POST",{...slot,...extra});
    const data=await search(d);
    assert.equal(data.candidates.length,3);
    assert(data.candidates.every(x=>x.name.startsWith("PGL")));
    assert(!(await search(demo)).candidates.some(x=>x.name.startsWith("PGL")));
    const trips=data.candidates.map(x=>x.trip);
    await assert.rejects(search(demo,{trips}),/changed/);
    const log=(label,o)=>console.log(label,o?.riders.map(x=>[x.name,x.share,x.extra_s]),o?.gross,o?.score,o?.distance_m,o?.driving_s,o?.revisions);
    log("Recommended",data.options[0]);
    await d.click("#choose-riders");
    for(const box of await d.locator(".ride-candidates input").all()) await box.check();
    await d.locator("#selection-cost").filter({hasText:"gross"}).waitFor();
    const response=d.waitForResponse(r=>r.url().endsWith("/groups/search"));
    await d.click("#recalculate");
    const pick=(await (await response).json()).options[0];
    log("Manual",pick);
    assert.equal(data.options[0].riders.length,2);
    assert.equal(pick.riders.length,3);
    assert(Object.keys(pick.revisions).length);
    assert.equal(pick.riders.reduce((s,x)=>s+x.share,0),pick.gross);
    await d.waitForSelector('.ride-map path[stroke="#155de1"]');
    assert.equal(await d.locator(".ride-sequence li").count(),6);
    assert(await d.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    if(data.options[0]?.riders.length===2) await d.waitForSelector(".ride-compare");
    await a.goto(base+"/admin/matches");
    await d.click("#propose-group");
    await d.getByText("Awaiting admin review",{exact:true}).waitFor();
    await a.click("article:has([data-ride]) [data-m=approve]");
    await a.getByText("Awaiting rider responses",{exact:true}).waitFor();
    for(const p of riders){
      await p.goto(base+"/app/match");
      console.log("Consent",await p.innerText("[data-a='1']"));
      if(process.env.DECLINE_REVISED==="1" && (await p.innerText("[data-a='1']")).includes("revised")) {
        await p.click("[data-a='0']");
        await p.click("[role=dialog] [data-r='1']");
        await d.waitForSelector("#take-group");
        assert(!(await search(d)).active);
        assert.deepEqual(errors,[]);
        console.log("PASS declined revised terms, driver returned to recommendations");
        return;
      }
      await p.click("[data-a='1']");
      await p.getByText("You accepted",{exact:true}).waitFor();
    }
    await d.locator("#ride-options").getByText("Confirmed",{exact:true}).waitFor();
    assert.deepEqual(errors,[]);
    console.log("PASS registration, coverage, isolation, preview, approval, live confirmation");
  } catch(e) {
    for(const c of b.contexts()) for(const p of c.pages()) console.log(p.url(),(await p.innerText("body")).slice(-235));
    throw e;
  } finally {await b.close()}
})();
