"""Drive genuine OSRM groups through isolated approval, boarding and completion."""
import pytest
from sqlalchemy import select
from test_pool_api import client, call, choice, login, results, pytestmark


def confirmed(c,day=None):
    if day:
        c.shift["day"] = day
    o = results(c)["options"][0]
    gid = call(c,"accept",**choice(o)).json()["group_id"]
    admin = login(c,"000")
    assert c.post(f"/api/admin/matches/{gid}/decision",headers=admin,json={"decision":"approve"}).is_success
    auth = {}
    for r in o["riders"]:
        auth[r["trip"]] = login(c,{"Aarav":"301","Diya":"302","Ishaan":"303"}[r["name"].split()[0]])
        assert c.post(f"/api/commuter/proposals/{gid}/respond",headers=auth[r["trip"]],json={"accept":True}).is_success
    return "/api/rides/"+gid, auth, o, admin


@pytest.fixture()
def ride(client, monkeypatch):
    from app import config
    monkeypatch.setattr(config,"ALLOW_SIMULATION",True)
    c=client
    url,auth,o,admin=confirmed(c)
    def command(action,who=None,code=200,**opts):
        v=c.get(url,headers=c.driver).json()["version"]
        res=c.post(url+"/actions",headers=who or c.driver,json={"version":v,"action":action,**opts})
        assert res.status_code==code,(action,res.text[:150])
        return res.json()
    return c,url,auth,o,admin,command


@pytest.mark.parametrize("absence", [None,"no_show","cancel_seat"])
def test_boarding_and_completion(ride,monkeypatch,absence):
    from app.routers import execution
    from app.models import TripInstance,TripStatus
    c,url,auth,o,admin,act=ride
    now=execution.time()
    monkeypatch.setattr(execution,"time",lambda:now)
    unrelated=login(c,"305")
    assert c.get(url,headers=unrelated).status_code==404
    assert c.get(url,headers=login(c,"201")).status_code==404
    assert c.get(url,headers=admin).status_code==404
    assert c.get(url+"?demo=true",headers=admin).status_code==200
    assert c.get(url,headers=c.driver).json()["phase"]=="scheduled"
    assert len(c.get(url,headers=next(iter(auth.values()))).json()["stops"])==2
    act("complete",code=409)
    act("ready",next(iter(auth.values())),403,mode="simulation")
    act("ready",mode="simulation")
    act("start")
    act("pause")
    act("resume")
    act("reset")
    act("start")
    act("dropoff",code=409)
    act("complete",code=409)
    missing = o["stops"][0]["trip"] if absence else None
    delivered=[]
    for i,stop in enumerate(o["stops"]):
        tid=stop["trip"]
        if tid==missing and stop["type"]=="dropoff":
            continue
        if i:
            act("navigate")
        now+=120
        act("arrive")
        if stop["type"]=="pickup":
            if tid==missing:
                act(absence)
                continue
            act("pickup",code=409)
            act("board",next(v for k,v in auth.items() if k!=tid),409)
            act("board",auth[tid])
            act("board",auth[tid],409)
            act("pickup")
        else:
            act("dropoff")
            delivered.append(tid)
    assert act("complete")["phase"]==("partial" if missing else "completed")
    act("complete",code=409)
    act("reset",code=409)
    assert call(c,url.split("/")[-1]+"/withdraw").status_code==409
    gross=sum(r["share"] for r in o["riders"] if r["trip"] in delivered)
    rows=c.get("/api/driver/earnings",headers=c.driver).json()
    assert len(rows)==1 and rows[0]["gross"]==gross and rows[0]["simulated"]
    for r in o["riders"]:
        assert c.get("/api/commuter/savings",headers=auth[r["trip"]]).json()["completed"]==(
            r["saving"] if r["trip"] in delivered else 0)
    report=c.get("/api/admin/impact?demo=true&day="+c.shift["day"],headers=admin).json()
    assert report["completed"]["matches"]==0
    assert report["partial" if missing else "simulated"]["gross"]==gross
    with c.database() as db:
        t=db.get(TripInstance,delivered[0])
        assert t.status==TripStatus.completed
        assert db.scalar(select(TripInstance.id).where(TripInstance.plan_id==t.plan_id,
                         TripInstance.travel_date>t.travel_date,TripInstance.status==TripStatus.matching))


def test_gps_and_interruption(ride,monkeypatch):
    from app.routers import execution
    from datetime import date
    c,url,auth,o,admin,act=ride
    monkeypatch.setattr(execution,"today_ist",lambda:date.fromisoformat(c.shift["day"]))
    act("ready",mode="gps")
    fix=dict(lat=28.52,lng=77.36,accuracy=10,timestamp=execution.time())
    def put(who=c.driver,**opts):
        return c.put(url+"/location",headers=who,json={**fix,**opts}).status_code
    assert put()==409
    act("start")
    assert put(next(iter(auth.values())))==403
    assert put(lat=999)==422 and put(accuracy=200)==422 and put(timestamp=fix["timestamp"]-60)==409
    assert put()==200
    assert put()==409
    assert c.get(url,headers=next(iter(auth.values()))).json()["fix"]["accuracy"]==10
    with monkeypatch.context() as clock:
        clock.setattr(execution,"time",lambda:fix["timestamp"]+35)
        stale=c.get(url,headers=next(iter(auth.values()))).json()
        assert stale["stale"] and "lat" not in stale["fix"]
    assert c.put(url+"/location",headers=c.driver).is_success
    assert c.get(url,headers=c.driver).json()["fix"] is None
    act("interrupt")
    assert put()==409


def test_cancel_and_simulation_gate(ride,monkeypatch):
    from app import config
    c,url,auth,o,admin,act=ride
    monkeypatch.setattr(config,"ALLOW_SIMULATION",False)
    act("ready",mode="simulation",code=409)
    act("cancel")
    act("start",code=409)
    assert not c.get("/api/driver/earnings",headers=c.driver).json()



def test_second_active_assignment_blocked(ride):
    from datetime import date,timedelta
    c,url,auth,o,admin,act=ride
    other=date.fromisoformat(c.shift["day"])+timedelta(days=1)
    while other.weekday()>=5:
        other+=timedelta(days=1)
    other_url,_,_,_=confirmed(c,str(other))
    act("ready",mode="simulation")
    act("start")
    assert c.post(other_url+"/actions",headers=c.driver,json=dict(action="ready",version=0,mode="simulation")).status_code==409
    assert c.get(other_url,headers=c.driver).json()["phase"]=="scheduled"
