"""Integration tests use disposable SQLite, real Noida graph and the actual auth/approval APIs."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

pytestmark = pytest.mark.skipif(os.getenv("RUN_OSRM_TESTS") != "1", reason="Requires private OSRM on loopback")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app import main, database, config
    from app.services import today_ist
    engine = create_engine(f"sqlite:///{tmp_path}/pool.db", connect_args={"check_same_thread": False})
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in (database, main):
        monkeypatch.setattr(module, "SessionLocal", maker)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "_is_sqlite", True)
    for key, val in dict(DEMO_MODE=True, MATCHING_DEMO=True, OTP_TEST_MODE=True, ADMIN_PHONE="9000000000",
                         ROUTING_URL="http://127.0.0.1:5005", ROUTING_PROVIDER="osrm").items():
        monkeypatch.setattr(config, key, val)
    day = today_ist()+timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    with TestClient(main.app) as c:
        c.shift = {"day": str(day), "direction": "morning"}
        c.driver = login(c, "401")
        c.database = maker
        yield c
    engine.dispose()


def login(c, suffix):
    phone = "9000000"+suffix
    otp = c.post("/api/auth/request-otp", json={"phone": phone, "purpose": "login"}).json()["test_otp"]
    r = c.post("/api/auth/login", json={"phone": phone, "otp": otp})
    return {"Authorization": "Bearer "+r.json()["token"]}


def call(c, method="search", **kw):
    return c.post("/api/driver/groups/"+method, headers=c.driver, json={**c.shift, **kw})


def results(c, **kw):
    r = call(c, **kw)
    assert r.status_code == 200, r.text[:300]
    return r.json()


def choice(o):
    return {"trips": o["trips"], "fingerprint": o["fingerprint"]}


def test_real_ranking_and_limits(client):
    c = client
    data = results(c)
    assert len(data["candidates"]) == 6
    assert data["count"] >= 4
    o = data["options"][0]
    print(o["reason"], o["score"], o["distance_m"], o["duration_s"])
    assert {r["name"].split()[0] for r in o["riders"]} == {"Aarav", "Diya", "Ishaan"}
    assert len(set(r["destination"] for r in o["riders"])) == 2
    assert len(o["geometry"]["coordinates"]) > 80
    assert all(0 <= x <= 1 for x in o["components"].values())
    assert o["score"] == pytest.approx(100*sum(o["weights"][k]*v for k,v in o["components"].items()), abs=.01)
    ids = {r["name"].split()[0]: r["trip"] for r in data["candidates"]}
    assert results(c, trips=[ids["Meera"], ids["Diya"]])["rejected"]["incompatible times"]
    assert results(c, trips=[ids["Rohan"], ids["Aarav"]])["rejected"]["detour"]
    assert call(c, trips=list(ids.values())[:4]).status_code == 422
    assert call(c, trips=[ids["Aarav"]]*2).status_code == 422
    assert call(c, "accept", trips=o["trips"], fingerprint="x"*64).status_code == 409
    pm = results(c, direction="evening")["options"][0]
    assert pm["geometry"] != o["geometry"] and pm["stops"][0]["eta"] >= "18:00"
    assert results(c, trips=o["trips"], start="Sector 143", end="HCLTech Corporate Campus")[
        "options"][0]["stops"][-1]["type"] == "end"


def test_concurrent_accept_approval_confirmation_and_skip(client):
    from app.models import RideHold, TripInstance, TripStatus
    c = client
    o = results(c)["options"][0]
    with ThreadPoolExecutor(max_workers=2) as executor:
        res = list(executor.map(lambda _: call(c, "accept", **choice(o)), range(2)))
    assert sorted(r.status_code for r in res) == [200, 409], [r.text for r in res]
    gid = next(r.json()["group_id"] for r in res if r.status_code == 200)
    assert results(c)["active"]["status"] == "proposed"
    riders = [login(c, i) for i in ("301", "302", "303")]
    assert c.get("/api/commuter/proposals", headers=riders[0]).json() == []
    assert c.get("/api/commuter/dashboard", headers=riders[0]).json()["review_date"] == c.shift["day"]
    decision = c.post(f"/api/admin/matches/{gid}/decision", headers=login(c, "000"), json={"decision":"approve"})
    assert decision.status_code == 200, decision.text[:200]
    for rider in riders:
        assert c.get("/api/commuter/proposals", headers=rider).json()[0]["shared"]["score"] == o["score"]
        r = c.post(f"/api/commuter/proposals/{gid}/respond", headers=rider, json={"accept":True})
        assert r.status_code == 200, r.text
    assert r.json()["group_status"] == "confirmed"
    assert c.get("/api/driver/route/next", headers=c.driver).json()["assignment"]["shared"]["status"] == "confirmed"
    with c.database() as db:
        assert len(db.scalars(select(RideHold)).all()) == 4
        assert all(db.get(TripInstance, tid).status == TripStatus.confirmed for tid in o["trips"])
    trip = c.get("/api/commuter/dashboard", headers=riders[0]).json()["shared_group"]["my_trip"]
    assert c.post(f"/api/commuter/trips/{trip}/skip", headers=riders[0], json={}).is_success
    with c.database() as db:
        assert not db.scalar(select(RideHold))
        assert db.get(TripInstance, trip).status == TripStatus.skipped
        assert all(db.get(TripInstance, tid).match_group_id is None for tid in o["trips"])


def test_capacity_schedule_outage_and_conflicts(client, monkeypatch):
    from app import config
    from app.models import User, RecurringPlan, Vehicle
    c = client
    o = results(c)["options"][0]
    with c.database() as db:
        d = db.scalar(select(User).where(User.phone.endswith("0401"))).driver_profile
        v = db.scalar(select(Vehicle).where(Vehicle.driver_id == d.id))
        v.permitted_passenger_capacity = 1
        db.commit()
        assert results(c)["options"] == []
        assert call(c, "accept", **choice(o)).status_code == 422
        v.permitted_passenger_capacity = 3
        u = db.scalar(select(User).where(User.phone.endswith("0301")))
        for p in db.scalars(select(RecurringPlan).where(RecurringPlan.commuter_id == u.id)):
            p.weekdays = [5,6]
        db.commit()
        assert call(c, "accept", **choice(o)).status_code == 409
        d.available_days = [6]
        db.commit()
        assert call(c).status_code == 422
        d.available_days = list(range(5))
        db.commit()
    monkeypatch.setattr(config, "ROUTING_URL", "http://127.0.0.1:1")
    assert call(c).status_code == 503


def test_two_drivers_cannot_claim_same_riders(client):
    from app.models import RideHold, User, VehicleType
    c = client
    with c.database() as db:
        second = db.scalar(select(User).where(User.phone.endswith("0201"))).driver_profile
        second.vehicles[0].category = VehicleType.taxi
        second.service_areas = [{"name": "Sector 143"}, {"name": "Sector 137"}]
        second.available_days = list(range(7))
        db.commit()
    other = login(c, "201")
    picks = results(c)["options"][0]
    req = {**c.shift, "trips":picks["trips"]}
    alternate = c.post("/api/driver/groups/search", json=req, headers=other).json()["options"][0]
    def commit(choice_and_user):
        pick, user = choice_and_user
        return c.post("/api/driver/groups/accept", headers=user, json={**c.shift, **choice(pick)})
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(commit, [(picks, c.driver), (alternate, other)]))
    assert sorted(r.status_code for r in responses) == [200,409]
    with c.database() as db:
        holds = db.scalars(select(RideHold)).all()
        assert len(holds) == 4 and len({h.match_group_id for h in holds}) == 1


def test_manual_recheck_and_release(client):
    from app.models import RideHold
    c = client
    riders = results(c)["candidates"]
    ids = [r["trip"] for r in riders if r["name"].startswith(("Aarav", "Diya"))]
    admin, rider = login(c, "000"), login(c, "301")
    for outcome in ("reject", "decline", "withdraw"):
        o = results(c,trips=ids)["options"][0]
        assert len(o["riders"]) == 2
        gid = call(c,"accept",**choice(o)).json()["group_id"]
        if outcome == "withdraw":
            assert call(c,gid+"/withdraw").is_success
        else:
            decision = "reject" if outcome == "reject" else "approve"
            assert c.post(f"/api/admin/matches/{gid}/decision", headers=admin, json={"decision":decision}).is_success
            if outcome == "decline":
                assert c.post(f"/api/commuter/proposals/{gid}/respond", headers=rider, json={"accept":False}).is_success
        with c.database() as db:
            assert not db.scalar(select(RideHold))


def test_matching_requires_private_provider_and_driver(client, monkeypatch):
    from app import config
    c = client
    assert c.post("/api/driver/groups/search", json=c.shift, headers=login(c, "301")).status_code == 403
    assert c.post("/api/driver/groups/search", json=c.shift, headers=login(c, "202")).status_code == 403
    monkeypatch.setattr(config, "ROUTING_URL", "https://public.example.invalid")
    assert call(c).status_code == 503
    monkeypatch.setattr(config, "ROUTING_PROVIDER", "disabled")
    assert call(c).status_code == 503


@pytest.mark.parametrize("case,rows", [
    (1, [("93A", "Windsor Grand", "09:00"), ("104", "Windsor Grand", "09:00"),
         ("107", "Windsor Grand", "09:10")]),
    (2, [("137", "Windsor IT Park", "09:00"), ("104", "Windsor Grand", "09:05"),
         ("107", "HCLTech Corporate Campus", "09:10")]),
    (3, [("107", "Windsor Grand", "09:00"), ("104", "HCLTech Corporate Campus", "09:05"),
         ("143", "Advant Navis Business Park", "11:00")]),
])
def test_checkpoint_scenarios(client, case, rows):
    import json
    from itertools import combinations
    from time import perf_counter
    import httpx
    from app.pooling import samples, overlap
    from app.pool_roads import Roads
    from app.pilot import PICKUPS, OFFICES, address
    c = client
    def loc(p):
        return dict(label=p["name"], address=address(p), latitude=p["point"][0],
                    longitude=p["point"][1], confirmed=True)
    profile = c.get("/api/driver/profile", headers=c.driver).json()
    profile.update(service_areas=list(PICKUPS), morning_end="12:00", evening_end="22:00")
    assert c.put("/api/driver/onboarding", headers=c.driver, json=profile).is_success
    # Exclude unrelated seed records through vehicle preference.
    for i in range(4,7):
        assert c.put("/api/commuter/profile", headers=login(c,"30"+str(i)),
                     json={"full_name":"Other rider", "preferred_vehicle":"auto"}).is_success
    solos, traces, bodies, auth = {}, {}, {}, {}
    with httpx.Client(trust_env=False) as client_http:
        roads = Roads(client_http)
        for i, (zone, dest, target) in enumerate(rows):
            name = "ABC"[i]
            user = auth[name] = login(c, "30"+str(i+1))
            h, o = PICKUPS["Sector "+zone], OFFICES[dest]
            body = bodies[name] = dict(full_name="Test "+name, city="Noida", home=loc(h),office=loc(o),
                        arrival_time=target, departure_time=str(int(target[:2])+9)+target[2:],
                        working_days=list(range(5)),preferred_vehicle="taxi",max_extra_minutes=15)
            assert c.put("/api/commuter/onboarding",headers=user,json=body).is_success
            path = roads.route((tuple(h["point"]),tuple(o["point"])))
            solos[name] = [path["distance"],path["duration"]]
            traces[name] = samples(path["geometry"]["coordinates"],35)
        start = perf_counter()
        data = results(c)
        ms = round((perf_counter()-start)*1000)
        assert len(data["candidates"])==3
        names = {r["trip"]:r["name"][-1] for r in data["candidates"]}
        pairs = {a+b:round(overlap(traces[a],traces[b],35)*100,2) for a,b in combinations("ABC",2)}
        choices = {}
        for o in data["options"]:
            key = "".join(sorted(names[t] for t in o["trips"]))
            route = roads.route(tuple((s["lat"],s["lng"]) for s in o["stops"]))
            assert abs(route["distance"]-o["distance_m"])<1 and abs(route["duration"]-o["driving_s"])<1
            assert all(r["extra_m"]<=4000 and r["extra_s"]<=900 and r["wait_s"]<=720 for r in o["riders"])
            assert o["score"] == pytest.approx(sum(o["components"][k]*v*100 for k,v in o["weights"].items()),abs=.01)
            choices[key] = [o["score"],o["components"]]
        print("CASE",case,ms,solos,pairs,choices,data["rejected"])
        if data["options"]:
            o=data["options"][0]
            print("BEST",case,o["distance_m"],o["driving_s"],o["duration_s"],
                  [(s["type"],s["name"],s["eta"]) for s in o["stops"]],
                  [(r["name"],r["extra_m"],r["extra_s"]) for r in o["riders"]])
            assert call(c,"accept",**choice(o)).is_success
            who=names[o["trips"][0]]
            assert c.put("/api/commuter/onboarding",headers=auth[who],json=bodies[who]).status_code==409
        if case==3:
            assert all("C" not in pair for pair in choices)
        assert choices or data["rejected"]


def test_expired_session_and_tab_isolation(client):
    from datetime import datetime, timezone
    from app.models import AuthSession
    import jwt
    c = client
    second = login(c,"401")
    token = c.driver["Authorization"].split()[1]
    with c.database() as db:
        db.get(AuthSession,jwt.decode(token, options={"verify_signature":False})["jti"]).expires_at = (
            datetime.now(timezone.utc)-timedelta(minutes=5))
        db.commit()
    assert c.get("/api/auth/me",headers=c.driver).status_code==401
    assert c.get("/api/auth/me",headers=second).is_success
    assert c.get("/api/admin/matches",headers=second).status_code==403
    assert c.post("/api/auth/logout",headers=second).is_success
    assert c.get("/api/auth/me",headers=second).status_code==401
