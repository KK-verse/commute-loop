"""Driver-led searches. Only a freshly revalidated option can reserve real dated trips."""
from dataclasses import asdict, replace
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import config, pool_roads
from ..database import get_db
from ..fares import current as prices, quote
from ..models import FareCalculation, PlanRevision
from decimal import Decimal
from ..models import (AssignmentStatus, CommuteRequest, Direction, DismissedGroup, DriverAssignment,
                      MatchGroup, MatchParticipant, MatchStatus, RecurringPlan, RequestStatus, RideHold,
                      Role, Route, RouteStop, SavedLocation, TripInstance, TripStatus, User, Vehicle, Verification)
from ..pilot import OFFICES, PICKUPS, POOL_VERSION, distance_m, pilot_trip, supports_pickup
from ..pooling import Rider, Shift
from ..reservations import IST, lock_writes, release, shared_dto
from ..routing import limit
from ..security import require_role
from ..services import GENERATION_HORIZON_DAYS, today_ist, notify

router = APIRouter(prefix="/api/driver/groups", tags=["shared rides"])
driver_only = require_role(Role.driver)
STALE = "The trip, driver or available seats changed. Refresh the recommendations."
PLACES = {**PICKUPS, **OFFICES}


class Search(BaseModel):
    day: date
    direction: Direction
    trips: list[str] = Field(default_factory=list, max_length=4)
    start: str | None = None
    end: str | None = None


class Choice(Search):
    propose_revisions: bool = False
    fingerprint: str = Field(min_length=64, max_length=64)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def seconds(t):
    return t.hour*3600 + t.minute*60 + t.second


def anchor(name):
    if not name:
        return None
    if name not in PLACES:
        raise HTTPException(422, "Use a listed Noida location for the driver stop.")
    return name, tuple(PLACES[name]["point"])


def key_for(data, trips):
    return digest([str(data.day), data.direction.value, sorted(trips)])


def active(db, uid, data):
    key = (uid, data.day, data.direction)
    hold = db.get(RideHold, key)
    return db.get(MatchGroup, hold.match_group_id) if hold else None


def collect(db, user, data, diagnostics=None, *, held=None):
    day = data.day
    if not today_ist() <= day <= today_ist()+timedelta(days=GENERATION_HORIZON_DAYS):
        raise HTTPException(422, "Select a date in the next two weeks.")
    driver = user.driver_profile
    v = db.scalar(select(Vehicle).where(Vehicle.driver_id == driver.id, Vehicle.is_active.is_(True)))
    if (not user.is_active or driver.city != "Noida" or driver.verification_status != Verification.approved
            or not v or v.eligibility_status != Verification.approved
            or (driver.licence_expiry and driver.licence_expiry < day)
            or (v.insurance_expiry and v.insurance_expiry < day)):
        raise HTTPException(403, "An approved driver and eligible vehicle are required for this date.")
    if db.scalar(select(MatchGroup.id).where(MatchGroup.driver_id == driver.id, MatchGroup.travel_date == day,
                 MatchGroup.direction == data.direction, MatchGroup.id != held, MatchGroup.status.in_(
                     (MatchStatus.proposed, MatchStatus.approved, MatchStatus.confirmed)))):
        raise HTTPException(409, "This driver already has a group for the selected shift.")
    am = data.direction == Direction.morning
    start, end = (driver.morning_start, driver.morning_end) if am else (driver.evening_start, driver.evening_end)
    if day.weekday() not in (driver.available_days or []) or not start or not end or end <= start:
        raise HTTPException(422, "You are unavailable for this shift. Choose a different day or direction.")
    earliest = seconds(start)
    if day == today_ist():
        earliest = max(earliest, seconds(datetime.now(IST))+1)
    shift = Shift(am, earliest, seconds(end), v.permitted_passenger_capacity, anchor(data.start), anchor(data.end))
    driver_areas = {x["name"] for x in driver.service_areas or []}
    rules = config.MATCH_RULES
    if data.trips and not 2 <= len(set(data.trips)) == len(data.trips) <= min(shift.seats, rules.size):
        raise HTTPException(422, f"Select distinct commuters within the {min(shift.seats, rules.size)}-seat search limit.")
    reserved = select(TripInstance.commuter_id).where(TripInstance.travel_date == day,
                   TripInstance.direction == data.direction, TripInstance.match_group_id.is_not(None))
    if held:
        reserved = reserved.where(TripInstance.match_group_id != held)
    eligible = RecurringPlan.is_active.is_(True) & (CommuteRequest.status == RequestStatus.active)
    if held:
        # Recheck the original inputs only for a reservation explicitly carried into an active edit.
        retained = (select(PlanRevision.original_plan_id)
                    .join(RecurringPlan, RecurringPlan.id == PlanRevision.current_plan_id)
                    .where(RecurringPlan.is_active.is_(True)))
        eligible |= ((CommuteRequest.status == RequestStatus.closed) & TripInstance.plan_id.in_(retained))
    query = (select(TripInstance, RecurringPlan, CommuteRequest, User)
             .join(RecurringPlan, RecurringPlan.id == TripInstance.plan_id)
             .join(CommuteRequest, CommuteRequest.id == RecurringPlan.request_id)
             .join(User, User.id == TripInstance.commuter_id)
             .where(pilot_trip(), TripInstance.travel_date == day, TripInstance.direction == data.direction,
                    TripInstance.status == (TripStatus.proposed if held else TripStatus.matching),
                    TripInstance.match_group_id == held,
                    TripInstance.commuter_id.not_in(reserved), eligible,
                    RecurringPlan.direction == data.direction, RecurringPlan.start_date <= day,
                    RecurringPlan.commuter_id == User.id, CommuteRequest.commuter_id == User.id,
                    User.is_active.is_(True),
                    User.role == Role.commuter, TripInstance.is_demo == user.is_demo,
                    User.is_demo == user.is_demo, CommuteRequest.is_demo == user.is_demo)
             .order_by(TripInstance.target_time, User.full_name, User.id))
    if data.trips:
        query = query.where(TripInstance.id.in_(data.trips))
    riders, seen = [], set()
    outside = pickup = office_bad = days = 0
    compatible = query.where(CommuteRequest.preferred_vehicle.in_(("any", v.category.value)))
    for trip, plan, request, u in db.execute(compatible.limit(100)):
        target = request.arrival_deadline if am else request.evening_departure_time
        if (u.id in seen or (plan.end_date and plan.end_date < day) or day.weekday() not in plan.weekdays
                or day.weekday() not in request.travel_days or not target or target != plan.target_time
                or target != trip.target_time):
            days += 1
            continue
        home = db.get(SavedLocation, request.home_location_id)
        office = db.get(SavedLocation, request.office_location_id)
        if not home or home.user_id != u.id or not home.confirmed or home.label not in PICKUPS:
            pickup += 1
            continue
        if not office or office.user_id != u.id or not office.confirmed or office.label not in OFFICES:
            office_bad += 1
            continue
        if not driver_areas.intersection((home.label, office.label)):
            outside += 1
            continue
        a = ((home.latitude, home.longitude) if home.pickup_latitude is None
             else (home.pickup_latitude, home.pickup_longitude))
        b = tuple(OFFICES[office.label]["point"])
        if None in a or not supports_pickup(a, home.label):
            pickup += 1
            continue
        if None in (office.latitude, office.longitude) or distance_m(b, (office.latitude, office.longitude)) > 1:
            office_bad += 1
            continue
        seen.add(u.id)
        origin, destination = (home.label, office.label) if am else (office.label, home.label)
        riders.append(Rider(trip.id, u.id, request.id, u.full_name, origin, destination,
                            a if am else b, b if am else a, seconds(target), request.max_extra_minutes*60,
                            seconds(request.morning_departure_time) if am and request.morning_departure_time else 0,
                            60*request.max_travel_minutes if request.max_travel_minutes is not None else 86400))
        if len(riders) >= rules.pool:
            break
    if diagnostics is not None:
        if not data.trips:
            diagnostics["vehicle"] = bool(db.scalar(query.where(
                CommuteRequest.preferred_vehicle.not_in(("any", v.category.value))
            ).with_only_columns(TripInstance.id).limit(1)))
            same = select(TripInstance.id).where(pilot_trip(), TripInstance.is_demo == user.is_demo,
                                                  TripInstance.direction == data.direction)
            dated = same.where(TripInstance.travel_date == day)
            diagnostics["assigned"] = bool(db.scalar(dated.where(TripInstance.match_group_id.is_not(None)).limit(1)))
            diagnostics["other_days"] = not riders and bool(db.scalar(same.where(TripInstance.travel_date > today_ist(),
                                                    TripInstance.travel_date != day,
                                                    TripInstance.status == TripStatus.matching).limit(1)))
        diagnostics.update(pickup=pickup, office=office_bad, days=days, outside=outside, areas=sorted(driver_areas), spread=rules.spread//60,
                           shift_over=earliest >= seconds(end))
    if data.trips and len(riders) != len(data.trips):
        raise HTTPException(409, STALE)
    return v.id, shift, riders


def check_overlaps(db, user, data, riders, options, *, exclude=None):
    owners = {r.trip: r.uid for r in riders}
    held = db.execute(select(RideHold.user_id, MatchGroup.constraint_results)
                      .join(MatchGroup, MatchGroup.id == RideHold.match_group_id)
                      .where(RideHold.travel_date == data.day, RideHold.match_group_id != exclude,
                             RideHold.user_id.in_([user.id, *owners.values()]))).all()
    def available(o):
        ids = {user.id, *(owners[x] for x in o["trips"])}
        return all(uid not in ids or o["finish_s"] <= saved["shared"]["start_s"]
                   or o["start_s"] >= saved["shared"]["finish_s"] for uid, saved in held)
    return [o for o in options if available(o)]


def calculate(db, user, data, diagnostics=None):
    limit(user.id)
    vehicle_id, shift, riders = collect(db, user, data, diagnostics)
    # Release the read transaction before making routing calls.
    db.rollback()
    options, rejected = pool_roads.search(riders, shift, config.MATCH_RULES, manual=bool(data.trips))
    if data.trips:
        options = [o for o in options if o["trips"] == sorted(data.trips)]
    available = check_overlaps(db, user, data, riders, options)
    if len(options) != len(available):
        rejected["conflict"] = len(options) - len(available)
    options = available
    price = prices(db)
    for o in options:
        quote(o, price)
        o.update(day=str(data.day), direction=data.direction.value, demo=user.is_demo)
        o["fingerprint"] = digest([user.id, vehicle_id, o])
    return vehicle_id, shift, riders, options, rejected


@router.post("/search")
def recommendations(data: Search, response: Response, user=Depends(driver_only), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    group = active(db, user.id, data)
    if group:
        if user.driver_profile.verification_status != Verification.approved:
            raise HTTPException(403, "Your account needs approval before viewing shared routes.")
        from ..models import RideExecution
        run = db.get(RideExecution, group.id)
        return {"active": shared_dto(db, group), "execution":run.phase if run else None}
    diagnostics = {}
    _, shift, riders, options, rejected = calculate(db, user, data, diagnostics)
    dismissed = set(db.scalars(select(DismissedGroup.fingerprint).where(
        DismissedGroup.driver_id == user.driver_profile.id)))
    visible = [o for o in options if key_for(data, o["trips"]) not in dismissed]
    candidates = [dict(trip=r.trip, name=r.name, origin=r.origin, destination=r.destination,
                       time=f"{r.target//3600:02}:{(r.target//60)%60:02}", extra=r.extra//60) for r in riders]
    return dict(candidates=candidates, diagnostics=diagnostics, capacity=shift.seats, limit=min(shift.seats, config.MATCH_RULES.size),
                demo=user.is_demo, options=visible[:10], count=len(visible), rejected=rejected,
                dismissed=len(options)-len(visible))


@router.post("/dismiss")
def dismiss(data: Search, user=Depends(driver_only), db=Depends(get_db)):
    lock_writes(db)
    collect(db, user, data)
    if not data.trips:
        raise HTTPException(422, "Choose a group first.")
    db.merge(DismissedGroup(driver_id=user.driver_profile.id, fingerprint=key_for(data, data.trips)))
    db.commit()
    return {"ok": True}


@router.post("/accept")
def accept(data: Choice, user=Depends(driver_only), db=Depends(get_db)):
    if not data.trips:
        raise HTTPException(422, "Select a group.")
    vehicle, shift, riders, options, _ = calculate(db, user, data)
    if not options or options[0]["fingerprint"] != data.fingerprint:
        raise HTTPException(409, STALE)
    option = options[0]
    if bool(option.get("revisions")) != data.propose_revisions:
        raise HTTPException(409, "Review the passenger changes and explicitly propose revised terms.")
    db.rollback()
    lock_writes(db)
    current, now, selected = collect(db, user, data)
    if (option["rates"] != prices(db).model_dump() or current != vehicle or riders != selected or now.opens > option["start_s"]
            or shift != replace(now, opens=shift.opens) or not check_overlaps(db, user, data, riders, options)
            or db.get(DismissedGroup, (user.driver_profile.id, key_for(data, data.trips)))):
        raise HTTPException(409, STALE)
    try:
        group = reserve(db, user, data, option, selected, current)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, STALE) from None
    return {"group_id": group.id, "status": group.status.value}


def reserve(db, user, data, option, selected, vehicle):
    people = {r.trip: r for r in selected}
    shared = {k: v for k, v in option.items() if k != "geometry"}
    group = MatchGroup(driver_id=user.driver_profile.id, vehicle_id=vehicle, travel_date=data.day,
                       direction=data.direction, capacity_used=len(selected), engine_version=POOL_VERSION,
                       is_demo=user.is_demo, score=option["score"], score_components=option["components"],
                       constraint_results={"shared": shared, "inputs": digest([asdict(r) for r in selected])}, explanation=option["reason"])
    db.add(group)
    db.flush()
    db.add(DriverAssignment(match_group_id=group.id, driver_id=group.driver_id, status=AssignmentStatus.accepted,
                            responded_at=datetime.now(IST)))
    for uid in [user.id, *(r.uid for r in selected)]:
        db.add(RideHold(user_id=uid, travel_date=data.day, direction=data.direction, match_group_id=group.id))
    route = Route(match_group_id=group.id, source="osrm", is_simulated=False, total_distance_m=option["distance_m"],
                  total_duration_s=option["duration_s"], geometry_polyline=json.dumps(option["geometry"]))
    db.add(route)
    db.flush()
    for i, stop in enumerate(option["stops"]):
        who = people.get(stop["trip"])
        db.add(RouteStop(route_id=route.id, sequence=i, stop_type=stop["type"], label=stop["label"],
                         commuter_id=who.uid if who else None, latitude=stop["lat"], longitude=stop["lng"],
                         eta=time.fromisoformat(stop["eta"])))
    for i, info in enumerate(option["riders"], 1):
        rider = people[info["trip"]]
        db.add(FareCalculation(match_group_id=group.id, commuter_id=rider.uid,
                passenger_distance_km=info["ride_m"]/1000, total_fare_inr=Decimal(option["gross"])/100,
                share_inr=Decimal(info["share"])/100, solo_fare_inr=Decimal(info["solo_paise"])/100,
                saving_inr=Decimal(info["saving"])/100, assumptions=option["rates"], is_simulated=True))
        trip = db.get(TripInstance, rider.trip)
        trip.match_group_id, trip.status = group.id, TripStatus.proposed
        db.add(MatchParticipant(match_group_id=group.id, commuter_id=rider.uid, request_id=rider.request,
                                pickup_order=i, est_pickup_time=time.fromisoformat(info["pickup"]),
                                est_arrival_time=time.fromisoformat(info["arrival"]), detour_minutes=info["extra_s"]/60))
        notify(db, rider.uid, "Driver proposed a shared ride",
               f"{data.day} {data.direction.value} · Awaiting administrator approval.", "proposal")
    for uid in db.scalars(select(User.id).where(User.role == Role.admin, User.is_active.is_(True))):
        notify(db, uid, "Group awaiting approval",
               f"{data.day} {data.direction.value} · {len(selected)} passengers · {'Demo' if user.is_demo else 'Regular'}", "proposal")
    return group


class Cancellation(BaseModel):
    reason: str = Field(default="Driver unavailable", min_length=1, max_length=250, pattern=r"\S")


@router.post("/{gid}/withdraw")
def withdraw(gid: str, body: Cancellation | None = None, user=Depends(driver_only), db=Depends(get_db)):
    from ..models import RideExecution
    from ..reservations import cancel_ride
    lock_writes(db)
    cancel_ride(db, db.get(MatchGroup, gid), user, body.reason.strip() if body else "Driver unavailable",
                db.get(RideExecution, gid))
    db.commit()
    return {"ok": True}
