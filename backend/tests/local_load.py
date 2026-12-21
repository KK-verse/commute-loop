"""Bounded localhost-only workload. One fresh process and disposable database per stage."""
from contextlib import closing
import os, sys, tempfile, threading, time, asyncio, ctypes, statistics, math, socket, sqlite3, json
from datetime import timedelta
from pathlib import Path
from collections import Counter
import uvicorn, httpx

n=int(sys.argv[1])
assert n in (10,25,50,100,250,500,1000)
asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
tmp=tempfile.TemporaryDirectory()
file=Path(tmp.name)/"synthetic.db"
os.environ.update(APP_ENV="test",DATABASE_URL="sqlite:///"+file.as_posix(),DEMO_MODE="true",MATCHING_DEMO="true",
    OTP_TEST_MODE="true",ADMIN_PHONE="9000000000",ROUTING_URL="http://127.0.0.1:5005",ROUTING_PROVIDER="osrm")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.main import app
from app.database import SessionLocal, engine
from app.models import User,Role,CommuterProfile
from app.security import issue_token
from app.routers import execution
from app.services import today_ist
from app.pilot import PICKUPS,OFFICES,address
from sqlalchemy import event

def resource():
    mem=(ctypes.c_ulonglong*8)()
    mem[0]=64
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        raise RuntimeError("Cannot monitor memory")
    values=[ctypes.c_ulonglong() for _ in range(3)]
    if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in values)):
        raise RuntimeError("Cannot monitor CPU")
    return mem[2]/1048576,(mem[1]-mem[2])/1048576,values[0].value,values[1].value+values[2].value

def cpu(a,b):
    return round(100*(1-(b[2]-a[2])/max(1,b[3]-a[3])),1)

sock=socket.socket()
sock.bind(("127.0.0.1",0))
base="http://127.0.0.1:"+str(sock.getsockname()[1])
server=uvicorn.Server(uvicorn.Config(app,access_log=False,log_level="critical"))
def serve():
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as loop:
        loop.run(server.serve(sockets=[sock]))

sql=Counter()
@event.listens_for(engine,"before_cursor_execute")
def count(conn,cursor,statement,*args):
    sql["statements"]+=1
@event.listens_for(engine,"handle_error")
def failure(ctx):
    sql["locks"]+=int("locked" in str(ctx.original_exception).lower())

def location(p):
    return dict(label=p["name"],address=address(p),latitude=p["point"][0],longitude=p["point"][1],confirmed=True)
home=location(PICKUPS["Sector 143"])
office=location(OFFICES["Windsor Grand"])
booking=dict(full_name="Synthetic Rider",city="Noida",home=home,office=office,arrival_time="09:00",
             departure_time="18:00",working_days=list(range(5)),preferred_vehicle="taxi",max_extra_minutes=15)
route=dict(origin=home,destination=office,pickup_zone=home["label"])
days=[today_ist()+timedelta(days=i) for i in range(1,15) if (today_ist()+timedelta(days=i)).weekday()<5]
execution.today_ist=lambda:days[0]  # GPS test clock, never used outside this process
def slot(i):
    return dict(direction="morning",day=str(days[i]))

def setup():
    with SessionLocal() as db:
        def token(user):
            return {"Authorization":"Bearer "+issue_token(db,user)[0]}
        def demo(suffix):
            return token(db.query(User).filter_by(phone="+919000000"+suffix).one())
        people=[]
        for i in range(n):
            u=User(phone="+9187700"+str(i).zfill(5),full_name="Synthetic Rider",role=Role.commuter,phone_verified=True)
            db.add(u); db.flush()
            db.add(CommuterProfile(user_id=u.id,city="Noida"))
            people.append(token(u))
        return demo("401"),demo("000"),{name:demo(s) for name,s in zip(("Aarav","Diya","Ishaan","Kavya"),("301","302","303","304"))},people

def pct(values,q=.5):
    return round(sorted(values)[max(0,math.ceil(q*len(values))-1)],1) if values else None

async def main():
    driver,admin,riders,people=setup()
    async with httpx.AsyncClient(base_url=base,trust_env=False,timeout=12,limits=httpx.Limits(max_connections=n+5,max_keepalive_connections=n+5)) as c:
        obs=[]
        async def req(tag,h,path,body=None,method=None):
            t=time.perf_counter()
            try:
                r=await c.request(method or ("POST" if body else "GET"),"/api"+path,headers=h,json=body)
                obs.append((tag,1000*(time.perf_counter()-t),r.status_code))
                if r.is_success:return r.json()
            except httpx.HTTPError:
                obs.append((tag,1000*(time.perf_counter()-t),0))
            return {}
        async def approve(i):
            opt=(await req("match",driver,"/driver/groups/search",slot(i)))["options"][0]
            gid=(await req("select",driver,"/driver/groups/accept",dict(**slot(i),trips=opt["trips"],fingerprint=opt["fingerprint"])))["group_id"]
            await req("review",admin,"/admin/matches/"+gid+"/decision",dict(decision="approve"))
            for rider in opt["riders"]:
                res=await req("approval",riders[rider["name"].split()[0]],"/commuter/proposals/"+gid+"/respond",dict(accept=True))
            assert res["group_status"]=="confirmed"
            return "/rides/"+gid
        ride=await approve(0)
        await req("ready",driver,ride+"/actions",dict(action="ready",mode="gps",version=0))
        assert (await req("start",driver,ride+"/actions",dict(action="start",version=1)))["phase"]=="en_route"
        async def book(i,j):
            return await req("save",people[i],"/commuter/onboarding",dict(booking,arrival_time="09:0"+str(j)),"PUT")
        for i in range(n):await book(i,0)
        assert all(x[2]==200 for x in obs)
        raw=[]
        for _ in range(5):
            before=time.perf_counter()
            r=await c.get("http://127.0.0.1:5005/route/v1/driving/77.408515,28.508028;77.34028,28.54222?overview=full&geometries=geojson")
            assert r.json()["code"]=="Ok"
            raw.append((time.perf_counter()-before)*1000)
        print("OSRM direct ms",pct(raw),flush=True)
        sync=[]
        async def worker(kind,i):
            if kind=="mixed":
                if i==0:
                    await approve(1)
                    return
                if i==1:
                    await req("route",people[i],"/maps/route",route)
                    await req("match",driver,"/driver/groups/search",slot(2))
                    return
                if i==2:
                    rev=await req("rev",admin,"/revision?locations=true")
                    watch=asyncio.create_task(req("longpoll",admin,"/revision?locations=true&after="+rev))
                    await asyncio.sleep(.1)
                    t=time.perf_counter()
                    await req("gps",driver,ride+"/location",dict(lat=28.522,lng=77.361,accuracy=9,timestamp=time.time()),"PUT")
                    await watch
                    assert (await req("tracking",riders["Aarav"],ride))["fix"]["accuracy"]==9
                    sync.append(round((time.perf_counter()-t)*1000,1))
                    await req("step",driver,ride+"/actions",dict(action="arrive",version=2))
                    return
            for j in range(1,4):
                if kind=="write" or kind=="mixed" and i%4==0:
                    if j==2:
                        await req("profile",people[i],"/commuter/profile",dict(full_name="Synthetic Rider",preferred_vehicle="taxi"),"PUT")
                    else:await book(i,j)
                elif i%10==0:
                    await req("driver",driver,"/driver/dashboard")
                elif i%10==1:
                    await req("admin",admin,"/admin/overview")
                else:
                    await req("read",people[i],["","/commuter/dashboard","/commuter/trips","/commuter/savings"][j])
        stop=False
        for kind in ("read","write","mixed"):
            first=resource()
            if first[0]<1450:print("STOP low free memory",first[0]);break
            obs.clear();sql.clear()
            start=time.perf_counter()
            peak=first[1]; high=0;unsafe=False
            tasks=asyncio.gather(*(worker(kind,i) for i in range(n)),return_exceptions=True)
            prev=first
            while not tasks.done():
                await asyncio.wait([tasks],timeout=.3)
                m=resource()
                peak=max(peak,m[1]); high=high+1 if cpu(prev,m)>94 else 0;prev=m
                if m[0]<1100 or high>=10:
                    unsafe=True
                    tasks.cancel()
                    break
            if unsafe:print("STOP resource guard",flush=True);break
            elapsed=time.perf_counter()-start
            errs=[type(x).__name__ for x in tasks.result() if isinstance(x,Exception)]
            values=[v for _,v,_ in obs]
            failures=Counter((k,z) for k,_,z in obs if z!=200)
            with closing(sqlite3.connect(file)) as conn:
                assert not conn.execute("pragma foreign_key_check").fetchall()
                assert not conn.execute("select commuter_id from trip_instances group by commuter_id,travel_date,direction having count(*)>1").fetchall()
                assert not conn.execute("select match_group_id from fare_calculations group by match_group_id having round(sum(share_inr)-max(total_fare_inr),2)!=0").fetchall()
            print(n,kind,round(elapsed,2),len(values),round(len(values)/elapsed,2),[pct(values,q) for q in (.5,.95,.99)],cpu(first,resource()),round(peak),dict(sql),dict(failures),errs[:2],
                {k:pct([v for tag,v,_ in obs if tag==k]) for k in ("match","route","gps","step","save","read")},sync,flush=True)
            stop |= bool(errs or failures or sql["locks"] or pct(values,.95)>2000)
            if errs or failures or sql["locks"]:break
        if stop: print("STOP latency or errors")

if resource()[0]<1450:raise SystemExit("Insufficient memory for safe stage")
t=threading.Thread(target=serve,daemon=True)
t.start()
while not server.started and t.is_alive():time.sleep(.1)
try:
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:runner.run(main())
finally:
    server.should_exit=True
    t.join(25)
    engine.dispose()
    tmp.cleanup()
