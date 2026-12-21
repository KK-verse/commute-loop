"""Exercise the hosted demo against an empty disposable loopback PostgreSQL database only."""
import os
import secrets
import sys
from pathlib import Path
from datetime import timedelta
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from fastapi.testclient import TestClient

url = make_url(os.environ["DATABASE_URL"])
if url.host != "127.0.0.1" or not url.database.startswith("fixture_"):
    raise SystemExit("Provide a temporary fixture_ database on loopback.")
probe = create_engine(url.set(drivername="postgresql+psycopg2"))
if inspect(probe).get_table_names():
    raise SystemExit("Refusing to run on a populated database")
probe.dispose()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(APP_ENV="test", OTP_TEST_MODE="false", DEMO_MODE="false",
                  ADMIN_PHONE="9000000000", ROUTING_URL="http://127.0.0.1:5005")
from app import config
config.HOSTED = config.CLOUD_DEMO = config.ALLOW_SIMULATION = True
config.DEMO_KEYS = {role: secrets.token_hex(32) for role in ("commuter","driver","admin")}
from app.main import app
from app.database import engine, Base, init_db
from app.demo import seed_pool
from sqlalchemy.orm import Session
from sqlalchemy import select

# Only a new in-memory SQLite fixture can be the source. Never accept a file path.
source=create_engine("sqlite://")
Base.metadata.create_all(source)
with Session(source) as seed:
    seed_pool(seed)
init_db()
with source.connect() as src, engine.begin() as dest:
    for table in Base.metadata.sorted_tables:
        if table.name in ("auth_sessions","otp_codes"):
            continue
        rows=[dict(r) for r in src.execute(select(table)).mappings()]
        if rows:
            dest.execute(table.insert(), rows)
            assert len(dest.execute(select(table)).all())==len(rows)
source.dispose()
from app.routers import execution
from app.services import today_ist
from app.worker import run_once

def login(account):
    role = account if account in ("admin", "driver") else "commuter"
    res = c.post("/api/auth/invitation", json=dict(account=account, key=config.DEMO_KEYS[role]))
    assert res.is_success
    return {"Authorization": "Bearer " + res.json()["token"]}

def api(actor, path, body=None):
    r = c.request("GET" if body is None else "POST", "/api/"+path, headers=actor, json=body)
    assert r.is_success, (path,r.status_code)
    return r.json()

def act(action, actor=None, **kw):
    return api(actor or driver, ride+"/actions", dict(action=action, version=api(driver,ride)["version"],**kw))

import time as clock
from sqlalchemy import event
from sqlalchemy.exc import OperationalError


def wait_ready():
    for _ in range(120):
        if c.get("/api/ready").status_code == 200:
            return
        clock.sleep(.1)
    raise AssertionError("Readiness did not recover")


def unavailable(*args):
    raise OperationalError("fixture", {}, Exception("test outage"))


engine.dispose()
event.listen(engine, "do_connect", unavailable)
with TestClient(app) as c:
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/ready").status_code == 503
    assert c.get("/api/admin/overview").status_code == 503
    event.remove(engine, "do_connect", unavailable)
    wait_ready()
    # Force a stale pooled connection in this disposable cluster.
    with engine.connect() as conn:
        pid = conn.scalar(text("select pg_backend_pid()"))
    with probe.connect() as killer:
        assert killer.scalar(text("select pg_terminate_backend(:pid)"), {"pid":pid})
    wait_ready()
    session = login("admin")
    engine.dispose()
    event.listen(engine, "do_connect", unavailable)
    assert c.get("/api/ready").status_code == 503
    assert c.get("/api/health").is_success
    outage = c.get("/api/admin/overview", headers=session)
    assert outage.status_code == 503 and outage.headers["retry-after"] == "5"
    event.remove(engine, "do_connect", unavailable)
    wait_ready()
    assert c.get("/api/admin/overview", headers=session).is_success
    router = config.ROUTING_URL
    config.ROUTING_URL = "http://127.0.0.1:1"
    assert c.get("/api/ready").status_code == 503
    assert c.get("/api/health").is_success
    config.ROUTING_URL = router
    wait_ready()
    print("PASS startup outage, stale connection, runtime outage, router outage and recovery")
    for path in ("/driver", "/recovery.js", "/js/main.js", "/js/views/driver.js", "/js/views/groups.js"):
        response = c.get(path)
        assert response.is_success and response.headers["cache-control"] == "no-cache"
    assert api({}, "ready")["status"]=="ready"
    assert not api({}, "config")["otp_test_mode"]
    assert c.post("/api/auth/request-otp",json={}).status_code==403
    assert c.post("/api/auth/invitation",json=dict(account="admin",key=config.DEMO_KEYS["commuter"])).status_code==401
    driver,admin=login("driver"),login("admin")
    assert len(api(admin,"admin/commute-requests"))==6
    assert c.get("/api/admin/overview",headers=driver).status_code==403
    day=today_ist()+timedelta(days=1)
    while day.weekday()>4:
        day+=timedelta(days=1)
    slot=dict(day=str(day),direction="morning")
    group=api(driver,"driver/groups/search",slot)["options"][0]
    gid=api(driver,"driver/groups/accept",dict(**slot,trips=group["trips"],fingerprint=group["fingerprint"]))["group_id"]
    api(admin,"admin/matches/"+gid+"/decision",{"decision":"approve"})
    riders={}
    for person in group["riders"]:
        rider=login(person["name"].split()[0])
        riders[person["trip"]]=rider
        api(rider,"commuter/proposals/"+gid+"/respond",dict(accept=True))
    assert len(riders)==3
    ride="rides/"+gid
    now=execution.time()
    execution.time=lambda:now
    assert c.post("/api/"+ride+"/actions",headers=driver,json=dict(action="ready",mode="gps",version=0)).status_code==403
    act("ready",mode="simulation")
    act("start")
    for i,stop in enumerate(group["stops"]):
        if i:
            act("navigate")
        now+=120
        act("arrive")
        if stop["type"]=="pickup":
            act("board",riders[stop["trip"]])
        act(stop["type"])
    assert api(driver,"driver/groups/search",dict(slot,direction="evening"))["options"]
    assert act("complete")["phase"]=="completed"
    from app.pilot import OFFICES, PICKUPS, address

    def location(p):
        return dict(label=p["name"], address=address(p), latitude=p["point"][0],
                    longitude=p["point"][1], confirmed=True)

    homes = {"Aarav":"Sector 93A","Diya":"Sector 104","Ishaan":"Sector 107"}
    future = day + timedelta(days=3 if day.weekday()==4 else 1)
    later = dict(slot, day=str(future))
    before = api(driver,"revision")
    for name, home in homes.items():
        body = dict(full_name=name+" (demo)", city="Noida", home=location(PICKUPS[home]),
                    office=location(OFFICES["Windsor Grand"]), arrival_time="09:00", departure_time="18:00",
                    working_days=list(range(5)), preferred_vehicle="taxi", max_extra_minutes=15)
        assert c.put("/api/commuter/onboarding",headers=login(name),json=body).is_success
    assert api(driver,"revision") != before
    assert api(driver,"driver/groups/search",slot)["execution"]=="completed"
    assert api(driver,"driver/groups/search",later)["diagnostics"]["outside"]==3
    from app.models import DriverProfile
    with Session(engine) as db:
        profile = db.scalars(select(DriverProfile)).one()
        profile.service_areas = profile.service_areas + [{"name":h} for h in homes.values()]
        db.commit()
    refreshed = api(driver,"driver/groups/search",later)
    assert refreshed["options"] and len(refreshed["candidates"])==6
    print("Future groups after coverage update",refreshed["count"])
    assert len(api(admin,"admin/commute-requests")) == 6
    assert run_once()==0
engine.dispose()
with TestClient(app) as c:
    wait_ready()
    assert api(driver,ride)["phase"]=="completed"
    assert api(driver,"driver/dashboard")["reserved"][0]["status"]=="completed"
    latest = api(driver,"driver/groups/search",later)
    assert latest["candidates"] == refreshed["candidates"]
    assert latest["options"][0]["fingerprint"] == refreshed["options"][0]["fingerprint"]
    for row in latest["candidates"]:
        name = row["name"].split()[0]
        if name in homes:
            assert (row["origin"],row["destination"],row["time"]) == (homes[name],"Windsor Grand","09:00")
    assert api(driver,"driver/earnings")[0]["gross"]==sum(p["share"] for p in group["riders"])
    assert run_once()==0
    with engine.connect() as db:
        for query in ("select postgis_version()", "select count(geog) from saved_locations",
                      "select count(geog) from route_stops","select count(*) from trip_instances"):
            print(query,db.scalar(text(query)))
        assert not db.execute(text("select plan_id, travel_date from trip_instances group by 1,2 having count(*)>1")).first()
    print("PASS invitation isolation, road matching, consent, simulation, PostgreSQL persistence and fare totals")
    from concurrent.futures import ThreadPoolExecutor
    option = latest["options"][0]
    second = api(driver,"driver/groups/accept",dict(**later,trips=option["trips"],fingerprint=option["fingerprint"]))["group_id"]
    api(admin,"admin/matches/"+second+"/decision",{"decision":"approve"})
    actor = login(option["riders"][0]["name"].split()[0])
    def race(cancel):
        if cancel:
            return c.post("/api/driver/groups/"+second+"/withdraw",headers=driver,json={"reason":"Fixture"}).status_code
        return c.post("/api/commuter/proposals/"+second+"/respond",headers=actor,json={"accept":True}).status_code
    with ThreadPoolExecutor(2) as pool:
        cancel, accept = pool.map(race, (True,False))
    assert cancel==200 and accept in (200,404)
    assert race(True)==409 and race(False)==404
    assert api(admin,"admin/overview")["latest_driver_cancellation"]
    assert api(driver,"driver/groups/search",later)["options"]
    assert len(api(driver,"driver/earnings"))==1
engine.dispose()
with TestClient(app) as c:
    wait_ready()
    assert api(admin,"admin/driver-cancellations")[0]["group"] == second
    assert api(driver,ride)["phase"]=="completed"
    assert not api(actor,"commuter/dashboard")["invitations"]
    print("PASS PostgreSQL cancel/accept race, rematching and history across restart")
