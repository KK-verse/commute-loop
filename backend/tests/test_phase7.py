"""Defensive regression checks on the isolated fixture only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone, timedelta
import pytest
from test_pool_api import client, login, call, results, choice, pytestmark
from test_execution import ride


def test_otp_limits(client, monkeypatch):
    from app import config
    from app.models import OtpCode
    c = client
    phone = "9000000301"
    def request():
        return c.post("/api/auth/request-otp",json=dict(phone=phone,purpose="login"))
    def use(code):
        return c.post("/api/auth/login",json=dict(phone=phone,otp=code)).status_code
    first = request().json()["test_otp"]
    with c.database() as db:
        db.query(OtpCode).update({OtpCode.expires_at:datetime.now(timezone.utc)-timedelta(minutes=1)})
        db.commit()
    assert use(first)==400
    code = request().json()["test_otp"]
    bad = str((int(code)+1)%1000000).zfill(6)
    for _ in range(config.OTP_MAX_ATTEMPTS):
        assert use(bad)==400
    assert use(code)==429
    request()
    code = request().json()["test_otp"]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(use,[code,code]))==[200,400]
    assert use(code)==400
    with c.database() as db:
        assert not db.query(OtpCode).filter_by(consumed=False).count()
    assert request().status_code==200 and request().status_code==429
    monkeypatch.setattr(config,"HOSTED",True)
    phone="9000000302"
    assert request().status_code==503


def test_boundaries(client):
    c=client
    actor=login(c,"301")
    other=login(c,"301")
    for who in [actor,c.driver]:
        assert c.get("/api/admin/overview",headers=who).status_code==403
        assert c.put("/api/admin/pricing",headers=who,json={}).status_code==403
    assert c.post("/api/auth/logout",headers=actor).is_success
    assert c.get("/api/auth/me",headers=actor).status_code==401
    for who in [other,c.driver]:
        assert c.get("/api/auth/me",headers=who).status_code==200
    r=c.post("/api/auth/register",json=dict(role="admin",otp="123456",full_name="private-marker",phone="8888801234"))
    assert r.status_code==422 and "private-marker" not in r.text
    assert "no-store" in r.headers["cache-control"]
    assert c.post("/api/auth/login",content=b"a"*131073).status_code==413
    assert c.post("/api/auth/login",headers={"sec-fetch-site":"cross-site"}).status_code==403


def test_parallel_consent(client):
    from app.models import FareCalculation, DriverAssignment, MatchGroup
    c=client
    o=results(c)["options"][0]
    gid=call(c,"accept",**choice(o)).json()["group_id"]
    path=f"/api/admin/matches/{gid}/decision"
    assert c.post(path,headers=login(c,"000"),json=dict(decision="approve")).is_success
    people=[login(c,i) for i in ("301","302","303")]
    def confirm(who):
        return c.post(f"/api/commuter/proposals/{gid}/respond",headers=who,json=dict(accept=True)).status_code
    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(confirm,people))==[200]*3
    assert confirm(people[0]) in (404,409)
    with c.database() as db:
        assert db.get(MatchGroup,gid).status.value=="confirmed"
        assert db.query(FareCalculation).filter_by(match_group_id=gid).count()==3
        assert db.query(DriverAssignment).filter_by(match_group_id=gid).count()==1


def test_location_race(ride,monkeypatch):
    from app.routers import execution
    c,url,auth,o,admin,act=ride
    monkeypatch.setattr(execution,"today_ist",lambda:date.fromisoformat(c.shift["day"]))
    act("ready",mode="gps")
    act("start")
    fix=dict(lat=28.52,lng=77.36,accuracy=10,timestamp=execution.time())
    def send():
        return c.put(url+"/location",headers=c.driver,json=fix).status_code
    assert send()==200
    fix["timestamp"]+=.1
    assert send()==429
    fix["timestamp"]+=1
    with ThreadPoolExecutor(2) as pool:
        resp=pool.submit(send)
        act("interrupt")
        assert resp.result() in (200,409)
    assert send()==409
    assert c.get(url,headers=c.driver).json()["fix"] is None


def test_migration_failure(tmp_path):
    import sqlite3
    from contextlib import closing
    from consolidate import merge
    for name in ("five-fare-preview.db","ride-sandbox.db"):
        with closing(sqlite3.connect(tmp_path/name)) as db:
            db.execute("create table t(id integer primary key)")
    target=tmp_path/"target.db"
    with pytest.raises(sqlite3.OperationalError):
        merge(tmp_path,target)
    assert not target.exists()
    target.write_bytes(b"existing")
    with pytest.raises(ValueError):
        merge(tmp_path,target)
    assert target.read_bytes()==b"existing"



def test_licence_review_and_upload(client,monkeypatch,tmp_path):
    from app import config
    c=client
    monkeypatch.setattr(config,"DOCUMENT_STORAGE_DIR",tmp_path/"files")
    resp=c.post("/api/driver/documents",headers=c.driver,data={"doc_type":"licence"},
                files={"file":("fixture.pdf",b"invalid content","application/pdf")})
    assert resp.status_code==422 and not (tmp_path/"files").exists()
    profile=c.get("/api/driver/profile",headers=c.driver).json()
    assert profile["verification_status"]=="approved"
    profile["licence_number"]="FIXTURE98765"
    result=c.put("/api/driver/onboarding",headers=c.driver,json=profile)
    assert result.status_code==200
    assert result.json()["verification_status"]=="pending"
    assert result.json()["vehicle"]["eligibility_status"]=="pending"
    assert call(c).status_code==403


def test_concurrent_booking(client):
    from app.models import TripInstance,CommuteRequest,User
    from app.pilot import PICKUPS,OFFICES,address
    c=client
    who=login(c,"301")
    def place(p):
        return dict(label=p["name"],address=address(p),latitude=p["point"][0],
                    longitude=p["point"][1],confirmed=True)
    booking=dict(full_name="Test Rider",city="Noida",home=place(PICKUPS["Sector 143"]),
                 office=place(OFFICES["Windsor Grand"]),arrival_time="09:00",
                 departure_time="18:00",working_days=list(range(5)),preferred_vehicle="taxi",max_extra_minutes=15)
    def submit(_):
        return c.put("/api/commuter/onboarding",headers=who,json=booking).status_code
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(submit,range(2)))==[200,200]
    with c.database() as db:
        uid=db.query(User).filter_by(phone="+919000000301").one().id
        assert db.query(CommuteRequest).filter_by(commuter_id=uid,status="active").count()==1
        trips=db.query(TripInstance).filter_by(commuter_id=uid).all()
        assert trips and len(trips)==len({(t.travel_date,t.direction) for t in trips})
