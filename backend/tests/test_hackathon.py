"""Disposable registration, reservation and delivery integration tests."""
from datetime import datetime, timedelta, timezone
import secrets
from sqlalchemy import select

from app import config, main
from app.models import FareCalculation, TesterAccess as Access, User, TripInstance, TripStatus, Notification
import pytest
from test_pool_api import client, login, results, pytestmark
from test_execution import ride


@pytest.fixture()
def private_client(monkeypatch, request):
    monkeypatch.setattr(main, "seed_demo", lambda db: None)
    return request.getfixturevalue("client")


@pytest.fixture()
def hosted(private_client, monkeypatch):
    c = private_client
    admin = login(c, "000")
    monkeypatch.setattr(config, "CLOUD_DEMO", True)
    monkeypatch.setattr(config, "DEMO_MODE", False)
    monkeypatch.setattr(config, "OTP_TEST_MODE", False)
    monkeypatch.setattr(config, "DEMO_KEYS", {role: secrets.token_urlsafe(32)
                                           for role in ["admin", "driver", "commuter"]})
    monkeypatch.setattr(main.app.state, "initialized", True)
    from app import worker
    monkeypatch.setattr(worker, "SessionLocal", c.database)
    return c, admin


def test_existing_keys_and_hosted_otp_guard(hosted):
    c, _ = hosted
    assert c.post("/api/auth/request-otp", json={}).status_code == 403
    assert c.post("/api/auth/register", json={}).status_code == 403
    for actor, role in [("driver","driver"), ("Aarav","commuter"), ("admin","admin")]:
        result = c.post("/api/auth/invitation", json={"account": actor, "key": config.DEMO_KEYS[role]})
        assert result.json()["user"]["role"] == role


def test_private_registration_and_restart(hosted):
    c, admin = hosted

    def issue(payload, who=admin):
        return c.post("/api/auth/invites", headers=who, json=payload)

    assert issue(dict(phone="9880000121", role="admin")).status_code == 422
    for i, role in enumerate(["driver", "commuter"]):
        grant = dict(phone="988000012"+str(i), role=role)
        if not i:
            assert issue(grant, c.driver).status_code == 403
            assert issue(grant, {}).status_code == 401
        invite = issue(grant).json()["invitation"]
        password = secrets.token_urlsafe(24)
        body = dict(**grant, invitation=invite, password=password, full_name="Synthetic Tester")
        def redeem(**changes):
            return c.post("/api/auth/redeem", json={**body, **changes})
        if not i:
            assert redeem(role="admin").status_code == 422
            assert redeem(role="commuter").status_code == 403
            assert redeem(invitation="invalid").status_code == 403
        response = redeem()
        assert response.is_success and not response.json()["user"]["is_demo"]
        assert redeem().status_code == 403
        assert issue(grant).status_code == 409
        actor = {"Authorization":"Bearer "+response.json()["token"]}
        with c.database() as db:
            user = db.get(User, response.json()["user"]["id"])
            access = db.get(Access, user.phone)
            assert not user.phone_verified and not access.invitation_hash
            assert access.password_hash and password not in access.password_hash
        if role == "driver":
            assert c.post("/api/driver/groups/search", headers=actor, json=c.shift).status_code == 403
        assert c.get("/api/admin/overview", headers=actor).status_code == 403
    main.initialize()
    # A fresh login after a cloud restart must resolve the same non-demo account.
    result = c.post("/api/auth/password", json=dict(phone=grant["phone"], password=password))
    assert result.json()["user"]["id"] == response.json()["user"]["id"]


def test_expired_replaced_and_wrong_password(client):
    c = client
    admin = login(c, "000")
    grant = dict(phone="9880000123", role="commuter")
    def code():
        return c.post("/api/auth/invites", headers=admin, json=grant).json()["invitation"]
    old, new = code(), code()
    password = secrets.token_urlsafe()
    def redeem(invitation):
        return c.post("/api/auth/redeem", json=dict(**grant, invitation=invitation,
                      password=password, full_name="Test Person"))
    assert redeem(old).status_code == 403
    with c.database() as db:
        db.get(Access, "+91"+grant["phone"]).expires_at = datetime.now(timezone.utc)-timedelta(minutes=1)
        db.commit()
    assert redeem(new).status_code == 403
    assert redeem(code()).is_success
    assert c.post("/api/auth/password", json=dict(phone=grant["phone"], password=secrets.token_urlsafe())).status_code == 401


def changes(c, actor):
    rid = c.get("/api/commuter/profile", headers=actor).json()["request_id"]
    base = "/api/commuter/plans/"+rid
    preview = c.get(base+"/changes", headers=actor).json()
    return base+"/cancel?version="+preview["version"], preview["trips"]


def test_cancel_recurring_frozen_and_notifications(ride):
    c, url, riders, option, admin, act = ride
    tid, actor = next(iter(riders.items()))
    other = list(riders.values())[1]
    total = len(c.get("/api/admin/commute-requests", headers=admin).json())
    previous, trips = changes(c, actor)
    assert any(t["booked"] and t["id"] == tid for t in trips)
    profile = c.get("/api/commuter/profile", headers=actor).json()
    profile.update(preserve_bookings=True, arrival_time="09:45", expected_request=profile["request_id"])
    assert c.put("/api/commuter/onboarding", headers=actor, json=profile).is_success
    assert c.put("/api/commuter/onboarding", headers=actor, json=profile).status_code == 409
    assert c.post(previous, headers=actor).status_code == 409
    assert len(c.get("/api/admin/commute-requests", headers=admin).json()) == total
    act("ready", mode="simulation")
    cancel, trips = changes(c, actor)
    assert any(t["booked"] and t["id"] == tid for t in trips)
    assert c.post(cancel, headers=other).status_code == 409
    assert c.post(cancel, headers=actor).is_success
    assert c.post(cancel, headers=actor).status_code == 409
    assert c.get("/api/commuter/schedule", headers=actor).json() == []
    assert c.get(url, headers=c.driver).json()["phase"] == "cancelled"
    assert tid not in [item["trip"] for item in results(c)["candidates"]]
    with c.database() as db:
        assert db.get(TripInstance, tid).status == TripStatus.cancelled
        assert db.scalar(select(FareCalculation).where(FareCalculation.match_group_id == url.split("/")[-1]))
    for who in (admin, c.driver):
        rows = c.get("/api/notifications/pending", headers=who).json()
        n = next(item for item in rows if item["kind"] == "withdrawal")
        receipt = "/api/notifications/"+n["id"]
        assert not c.post(receipt+"/delivered", headers=actor).json()["show"]
        assert c.post(receipt+"/delivered", headers=who).json()["show"]
        assert not c.post(receipt+"/delivered", headers=who).json()["show"]
        assert c.post(receipt+"/read", headers=who).is_success
        with c.database() as db:
            assert db.get(Notification, n["id"]).read_at


def test_cancel_recurring_protects_started_ride(ride):
    c, url, riders, option, admin, act = ride
    tid, actor = next(iter(riders.items()))
    stale, _ = changes(c, actor)
    act("ready", mode="simulation")
    act("start")
    assert c.post(stale, headers=actor).status_code == 409
    cancel, rows = changes(c, actor)
    assert all(t["id"] != tid for t in rows)
    assert c.post(cancel, headers=actor).is_success
    assert c.get(url, headers=actor).json()["phase"] == "en_route"
    with c.database() as db:
        assert db.get(TripInstance, tid).status == TripStatus.in_progress


def test_individual_cancellation_stays_cancelled_across_edits(ride):
    c, url, riders, option, admin, act = ride
    tid, actor = next(iter(riders.items()))
    profile = c.get("/api/commuter/profile", headers=actor).json()
    profile.update(preserve_bookings=True, arrival_time="09:30")
    assert c.put("/api/commuter/onboarding", headers=actor, json=profile).is_success
    assert c.get(url, headers=actor).json()["phase"] == "scheduled"
    cancel, _ = changes(c, actor)
    one = "/api/commuter/trips/"+tid+"/cancel?"+cancel.split("?")[1]
    assert c.post(one, headers=actor).is_success
    assert c.post(one, headers=actor).status_code == 409
    assert c.post(cancel, headers=actor).status_code == 409
    profile["arrival_time"] = "09:15"
    assert c.put("/api/commuter/onboarding", headers=actor, json=profile).is_success
    with c.database() as db:
        trip = db.get(TripInstance, tid)
        assert trip.status == TripStatus.cancelled and not trip.match_group_id
        assert db.scalars(select(TripInstance).where(
            TripInstance.commuter_id == trip.commuter_id, TripInstance.direction == trip.direction,
            TripInstance.travel_date == trip.travel_date)).all() == [trip]
