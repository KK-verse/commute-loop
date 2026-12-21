// A disposable loopback gateway simulates an outage before the app can respond.
const {chromium}=require("playwright");
const {createServer}=require("node:http");
const {readFileSync}=require("node:fs");
const assert=require("node:assert/strict");
const worker=readFileSync(require("node:path").join(__dirname,"../recovery.js"));
let down=false, writes=0, probes=0;
const server=createServer((req,res)=>{
  if(req.url==="/recovery.js"){
    res.setHeader("Content-Type","application/javascript");
    return res.end(worker);
  }
  if(req.method==="POST")writes++;
  if(req.url==="/api/ready"){
    probes++;
    down=false;
    return res.end('{"status":"ready"}');
  }
  if(down){res.statusCode=502;return res.end("Bad Gateway");}
  res.setHeader("Content-Type","text/html");
  res.end("<h1>Online</h1>");
});
(async()=>{
  const b=await chromium.launch();
  try{
    await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
    const p=await b.newPage();
    const origin="http://127.0.0.1:"+server.address().port;
    await p.goto(origin);
    await p.evaluate(async()=>{await navigator.serviceWorker.register("/recovery.js");await navigator.serviceWorker.ready;});
    await p.waitForFunction(()=>navigator.serviceWorker.controller);
    down=true;
    await p.goto(origin+"/driver");
    await p.getByText("Reconnecting…").waitFor();
    assert.equal(await p.evaluate(async()=>(await fetch("/api/example",{method:"POST"})).status),502);
    await p.getByText("Online").waitFor({timeout:12000});
    assert.equal(p.url(),origin+"/driver");
    assert.equal(probes,1);
    assert.equal(writes,1);
    assert.deepEqual(await p.evaluate(()=>caches.keys()),[]);
    console.log("PASS gateway fallback, automatic recovery, no cached records or replayed writes");
  } finally {await b.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
