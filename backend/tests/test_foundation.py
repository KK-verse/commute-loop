import os, tempfile
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/t.db"
os.environ["DEMO_MODE"] = "true"
os.environ["MATCHING_DEMO"] = "false"
os.environ["OTP_TEST_MODE"] = "true"

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.pilot import OFFICES, PICKUPS, address
from app.database import SessionLocal
from sqlalchemy import select
from app.models import CommuteRequest, RecurringPlan, SavedLocation, TripInstance, User


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def signin(c, phone, name=None, role=None):
    purpose = "register" if role else "login"
    otp = c.post("/api/auth/request-otp", json={"phone": phone, "purpose": purpose}).json()["test_otp"]
    body = {"phone": phone, "otp": otp}
    if role:
        body.update(full_name=name, role=role)
    r = c.post(f"/api/auth/{purpose}", json=body)
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}, r.json()["user"]



def location(place):
    return dict(label=place["name"], address=address(place), latitude=place["point"][0],
                longitude=place["point"][1], confirmed=True)


LOC_H = location(PICKUPS["Sector 46"])
LOC_O = location(OFFICES["Windsor Grand"])
COMMUTER = dict(full_name="Test Rider", company_name="Acme", city="Noida", home=LOC_H, office=LOC_O, arrival_time="09:00:00",
                departure_time="18:00:00", working_days=[0, 1, 2, 3, 4], preferred_vehicle="auto", max_extra_minutes=15)


def test_otp_wrong_and_unknown(c):
    assert c.post("/api/auth/request-otp", json={"phone": "9111111111", "purpose": "login"}).status_code == 404
    c.post("/api/auth/request-otp", json={"phone": "9111111111", "purpose": "register"})
    r = c.post("/api/auth/register", json={"phone": "9111111111", "otp": "000000", "full_name": "X Y", "role": "commuter"})
    assert r.status_code == 400


def test_register_creates_records_and_profile_persists(c):
    h, u = signin(c, "9222222222", "Test Rider", "commuter")
    assert u["role"] == "commuter" and not u["onboarding_complete"]
    assert c.put("/api/commuter/onboarding", json=COMMUTER, headers=h).status_code == 200
    c.post("/api/auth/logout", headers=h)
    assert c.get("/api/auth/me", headers=h).status_code == 401        # logout revokes the session
    h2, u2 = signin(c, "9222222222")                                    # sign in again
    assert u2["onboarding_complete"]
    p = c.get("/api/commuter/profile", headers=h2).json()
    assert p["company_name"] == "Acme" and p["home"]["label"] == "Sector 46" and p["working_days"] == [0, 1, 2, 3, 4]


def test_role_isolation(c):
    h, _ = signin(c, "9333333333", "Rider Two", "commuter")
    assert c.get("/api/admin/overview", headers=h).status_code == 403
    assert c.get("/api/driver/dashboard", headers=h).status_code == 403
    assert c.get("/api/commuter/dashboard").status_code == 401


def test_recurring_trips_and_skip_one_day(c):
    h, _ = signin(c, "9444444444", "Rider Three", "commuter")
    c.put("/api/commuter/onboarding", json=COMMUTER, headers=h)
    trips = c.get("/api/commuter/trips", headers=h).json()
    assert trips and all(date_wd in range(5) for date_wd in [__import__("datetime").date.fromisoformat(t["date"]).weekday() for t in trips])
    assert {t["direction"] for t in trips} == {"morning", "evening"}
    first = trips[0]
    assert c.post(f"/api/commuter/trips/{first['id']}/skip", json={}, headers=h).json()["plan_still_active"]
    after = c.get("/api/commuter/trips", headers=h).json()
    assert [t["status"] for t in after if t["id"] == first["id"]] == ["SKIPPED"]
    assert sum(t["status"] != "SKIPPED" for t in after) == len(trips) - 1
    assert all(p["is_active"] for p in c.get("/api/commuter/schedule", headers=h).json())


def test_driver_gating_and_capacity_rules(c):
    h, _ = signin(c, "9555555555", "Driver One", "driver")
    body = dict(full_name="Driver One", city="Noida", licence_number="UP1620200001234",
                vehicle=dict(registration_number="UP16XY9999", category="auto", permitted_passenger_capacity=5),
                service_areas=["Sector 44"], available_days=[0, 1, 2])
    assert c.put("/api/driver/onboarding", json=body, headers=h).status_code == 422   # 5 seats on an auto is rejected
    body["vehicle"]["permitted_passenger_capacity"] = 3
    assert c.put("/api/driver/onboarding", json=body, headers=h).status_code == 200
    d = c.get("/api/driver/dashboard", headers=h).json()
    assert d["verification_status"] == "pending" and not d["can_receive_assignments"] and d["offers"] == []
    assert c.get("/api/driver/requests", headers=h).json() == []


def test_admin_overview_separates_demo(c):
    h, _ = signin(c, "9000000000")
    o = c.get("/api/admin/overview", headers=h).json()
    m = o["metrics"]["total_commuters"]
    assert m["demo"] == 3 and m["total"] == m["real"] + m["demo"]
    assert o["metrics"]["proposed_matches"]["demo"] == 1


def test_match_lifecycle_demo(c):
    """admin approves -> riders + driver accept -> CONFIRMED. Nothing is confirmed before everyone answers."""
    adm, _ = signin(c, "9000000000")
    g = c.get("/api/admin/matches", headers=adm).json()[0]
    riders = [signin(c, p)[0] for p in ("+919000000101", "+919000000102", "+919000000103")]
    drv, _ = signin(c, "+919000000201")
    assert c.get("/api/commuter/proposals", headers=riders[0]).json() == []     # hidden until admin approves
    assert c.get("/api/driver/requests", headers=drv).json() == []
    assert c.post(f"/api/admin/matches/{g['id']}/decision", json={"decision": "approve"}, headers=adm).status_code == 200
    prop = c.get("/api/commuter/proposals", headers=riders[0]).json()[0]
    shares = [p["fare_inr"] for p in prop["participants"]]
    assert round(sum(shares), 2) == 144.0 and shares == [78.55, 52.36, 13.09]     # deck's worked example
    for r in riders:
        assert c.post(f"/api/commuter/proposals/{g['id']}/respond", json={"accept": True}, headers=r).json()["group_status"] == "approved"
    req = c.get("/api/driver/requests", headers=drv).json()[0]
    assert c.post(f"/api/driver/assignments/{req['id']}/accept", headers=drv).json()["group_status"] == "confirmed"
    t = c.get("/api/commuter/trips", headers=riders[0]).json()
    assert any(x["status"] == "CONFIRMED" for x in t)


def test_pilot_catalogue_and_invalid_submissions(c):
    config = c.get("/api/config").json()
    assert config["cities"] == ["Noida"]
    assert len(config["pilot"]["places"]) == 22
    assert len(PICKUPS) == 13 and len(OFFICES) == 9
    assert config["maps"]["provider"] == "osm" and "browser_key" not in config["maps"]
    h, _ = signin(c, "9777777711", "Pilot Test", "commuter")
    for change in [
        dict(city="Other region"), dict(home=LOC_O), dict(office=LOC_H),
        dict(home=dict(LOC_H, latitude=29)), dict(office=dict(LOC_O, longitude=70)),
        dict(home=dict(LOC_H, label="Unsupported zone")), dict(home=dict(LOC_H, pickup_latitude=28)),
        dict(home=dict(LOC_H, pickup_latitude=28, pickup_longitude=77)),
        dict(office=dict(LOC_O, pickup_latitude=28, pickup_longitude=77)),
        dict(working_days=[]), dict(working_days=[7]), dict(departure_time="09:00"),
        dict(departure_time="08:00"), dict(departure_time=None), dict(arrival_time="09:00+03:00")
    ]:
        r = c.put("/api/commuter/onboarding", headers=h, json={**COMMUTER, **change})
        assert r.status_code == 422, (change, r.text)
    assert not c.get("/api/commuter/profile", headers=h).json()["onboarding_complete"]
    assert not c.get("/api/commuter/trips", headers=h).json()
    assert c.post("/api/maps/route", headers=h, json=dict(
        origin=dict(latitude=28, longitude=77), destination=LOC_O)).status_code == 422


def test_noida_driver_areas(c):
    h, _ = signin(c, "9777777712", "Pilot Driver", "driver")
    data = dict(full_name="Pilot Driver", city="Noida", licence_number="UP1620200000134",
                vehicle=dict(registration_number="UP16XY9998", category="auto", permitted_passenger_capacity=3),
                service_areas=["Sector 46"], available_days=[0, 1])
    for change in [dict(city="Elsewhere"), dict(service_areas=["Sector 46", "Unknown"])]:
        assert c.put("/api/driver/onboarding", headers=h, json={**data, **change}).status_code == 422
    assert c.put("/api/driver/onboarding", headers=h, json=data).status_code == 200


def test_adjusted_pin_profile_and_recurrence(c):
    h, u = signin(c, "9777777713", "Pilot Rider", "commuter")
    body = dict(COMMUTER, working_days=[4, 0, 2],
                home=dict(LOC_H, pickup_latitude=28.5523, pickup_longitude=77.3605,
                          address="Client supplied address", accuracy_m=25))
    p = c.put("/api/commuter/onboarding", headers=h, json=body).json()
    assert p["home"]["address"] == "Sector 46, Noida"
    assert p["home"]["accuracy_m"] == 25 and p["home"]["pickup_longitude"] == 77.3605
    assert p["office"]["label"] == "Windsor Grand"
    assert p["working_days"] == [0, 2, 4]
    assert c.put("/api/commuter/onboarding", headers=h, json=dict(body, arrival_time="09:40")).status_code == 200
    assert c.put("/api/commuter/profile", headers=h, json=dict(full_name="Updated Rider",
                 preferred_vehicle="taxi", max_extra_minutes=10)).status_code == 200
    with SessionLocal() as db:
        req = db.scalars(select(CommuteRequest).where(CommuteRequest.commuter_id == u["id"])).one()
        assert req.arrival_deadline.strftime("%H:%M") == "09:40" and req.preferred_vehicle == "taxi"
        assert db.get(SavedLocation, req.home_location_id).pickup_latitude == 28.5523
        plans = list(db.scalars(select(RecurringPlan).where(RecurringPlan.request_id == req.id)))
        assert len(plans) == 2
        trips = list(db.scalars(select(TripInstance).where(TripInstance.commuter_id == u["id"])))
        assert trips and all(t.travel_date.weekday() in [0, 2, 4] for t in trips)
        assert len(trips) == len({(t.direction, t.travel_date) for t in trips})


def test_preserve_out_of_region_request_and_exclude_from_worker(c):
    from app.demo import upgrade_demo
    from app.worker import run_once
    h, u = signin(c, "9777777714", "Existing Rider", "commuter")
    assert c.put("/api/commuter/onboarding", headers=h, json=COMMUTER).status_code == 200
    with SessionLocal() as db:
        user = db.get(User, u["id"])
        user.commuter_profile.city = "Previous service area"
        req = db.scalar(select(CommuteRequest).where(CommuteRequest.commuter_id == u["id"]))
        old_id = req.id
        for loc in db.scalars(select(SavedLocation).where(SavedLocation.user_id == u["id"])):
            loc.latitude, loc.longitude = 26, 75
            loc.label, loc.geocode_source = "Previous location", "demo"
        plan = db.scalar(select(RecurringPlan).where(RecurringPlan.request_id == old_id))
        plan.generated_until = None
        pid = plan.id
        db.commit()
        upgrade_demo(db)
    run_once()
    assert not c.get("/api/commuter/profile", headers=h).json()["home"]
    assert c.get("/api/commuter/dashboard", headers=h).json()["next_trip"] is None
    assert not c.get("/api/commuter/trips", headers=h).json()
    assert not c.get("/api/commuter/schedule", headers=h).json()
    adm, _ = signin(c, "9000000000")
    assert "Previous location" not in c.get("/api/admin/commute-requests", headers=adm).text
    assert c.put("/api/commuter/onboarding", headers=h, json=COMMUTER).status_code == 200
    with SessionLocal() as db:
        archived = db.get(CommuteRequest, old_id)
        assert db.get(SavedLocation, archived.home_location_id).label == "Previous location"
        assert db.get(RecurringPlan, pid).generated_until is None
        assert db.get(RecurringPlan, pid).request_id == old_id
        assert db.scalar(select(TripInstance).where(TripInstance.plan_id == pid)) is not None
        assert len(db.scalars(select(CommuteRequest).where(CommuteRequest.commuter_id == u["id"])).all()) == 2


def test_seed_upgrade_is_idempotent(c):
    from app.demo import upgrade_demo
    from app.models import MatchGroup, RouteStop
    from app.pilot import SEED_VERSION
    with SessionLocal() as db:
        rider = db.scalar(select(User).where(User.phone == "+919000000101"))
        rider.commuter_profile.city = "Old seed"
        for loc in db.scalars(select(SavedLocation).where(SavedLocation.user_id == rider.id)):
            loc.label = loc.address = "Old seed"
            loc.geocode_source = "demo"
        driver = db.scalar(select(User).where(User.phone == "+919000000201"))
        driver.driver_profile.city = "Old seed"
        group = db.scalar(select(MatchGroup).where(MatchGroup.is_demo.is_(True)))
        group.engine_version = "demo-seed"
        for stop in db.scalars(select(RouteStop)):
            stop.label = "Old seed"
        db.commit()
        upgrade_demo(db)
        upgrade_demo(db)
        db.expire_all()
        assert driver.driver_profile.city == rider.commuter_profile.city == "Noida"
        assert group.engine_version == SEED_VERSION
        assert {s.label for s in db.scalars(select(RouteStop))} == {
            "Sector 44", "Sector 45", "Sector 46", "Windsor Grand"
        }
        assert all(loc.geocode_source == "noida" for loc in db.scalars(
            select(SavedLocation).where(SavedLocation.user_id == rider.id)))
