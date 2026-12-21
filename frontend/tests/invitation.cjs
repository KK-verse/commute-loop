// Test fixture provides random ephemeral keys. Never print credentials or session data.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const base = process.env.BASE_URL;
assert(new URL(base).hostname === "127.0.0.1" && process.env.LOCAL_HTTPS_TEST === "1");
(async()=>{
  const browser=await chromium.launch();
  const errors=[];
  try {
    for(const [account,role,path] of [["Aarav","commuter","app"],["driver","driver","driver"],["admin","admin","admin"]]){
      const p=await browser.newPage({ignoreHTTPSErrors:true,viewport:{width:role==="commuter"?390:1280,height:850}});
      p.on("pageerror",e=>errors.push(e.name));
      await p.route("**/*",r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
      await p.goto(base+"/login");
      await p.selectOption("#invite [name=account]",account);
      await p.fill("#invite [name=key]",process.env[role+"_TEST_KEY"]);
      await p.click("#invite button");
      await p.waitForURL(base+"/"+path);
      await p.waitForSelector("#logout, #logout2",{state:"attached"});
      const me=await p.evaluate(async()=> (await import("/js/api.js")).api("/auth/me").then(x=>x.role));
      assert.equal(me,role);
      console.log("PASS invitation dashboard",role);
    }
    assert.equal(browser.contexts().length,3);
    assert.deepEqual(errors,[]);
  } finally {await browser.close()}
})().catch(e=>{ console.error(e.name,e.message.split("\n")[0]); process.exitCode=1; });
