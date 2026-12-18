"""Short write transactions for the existing proposal, approval and trip lifecycle."""
from datetime import datetime, timedelta, timezone
import json

from fastapi import HTTPException
from sqlalchemy import delete, select, text

from .models import (AssignmentStatus, DriverAssignment, DriverProfile, MatchGroup, MatchParticipant,
                     MatchStatus, RideHold, Route, TripInstance, TripStatus, User, Vehicle, Verification)
from .pilot import POOL_VERSION
from .services import release_group_trips, today_ist

IST = timezone(timedelta(hours=5, minutes=30))


def lock_writes(db):
    # No external calls while locked. Read again after waiting, including the authenticated profile.
    if db.get_bind().dialect.name == "sqlite":
        if not db.connection().connection.driver_connection.in_transaction:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(17022601)"))
    db.expire_all()


def check_edit(db, uid):
    lock_writes(db)
    now = datetime.now(IST)
    upcoming = db.scalars(select(MatchGroup).join(RideHold).where(
        RideHold.user_id == uid, RideHold.travel_date >= today_ist()))
    if any(g.travel_date > now.date() or g.constraint_results["shared"]["finish_s"] >
           now.hour*3600 + now.minute*60 + now.second for g in upcoming):
        raise HTTPException(409, "You have an upcoming shared ride. Skip or withdraw it before changing your schedule or preferences.")


def shared_dto(db, group):
    if not group or group.engine_version != POOL_VERSION:
        return None
    route = db.scalar(select(Route).where(Route.match_group_id == group.id))
    return {**group.constraint_results["shared"], "geometry": json.loads(route.geometry_polyline),
            "status": group.status.value, "group_id": group.id, "demo": group.is_demo}


def release(db, group, reason):
    group.status = MatchStatus.cancelled
    db.execute(delete(RideHold).where(RideHold.match_group_id == group.id))
    assignment = db.scalar(select(DriverAssignment).where(DriverAssignment.match_group_id == group.id))
    assignment.status = AssignmentStatus.cancelled
    release_group_trips(db, group, reason)


def verify_hold(db, group):
    if group.engine_version != POOL_VERSION:
        return
    driver = db.get(DriverProfile, group.driver_id)
    vehicle = db.get(Vehicle, group.vehicle_id)
    held = set(db.scalars(select(RideHold.user_id).where(RideHold.match_group_id == group.id,
                          RideHold.travel_date == group.travel_date, RideHold.direction == group.direction)))
    trips = db.scalars(select(TripInstance).where(TripInstance.match_group_id == group.id)).all()
    people = set(db.scalars(select(MatchParticipant.commuter_id).where(MatchParticipant.match_group_id == group.id)))
    slot = group.constraint_results["shared"]
    if (not driver.user.is_active or driver.verification_status != Verification.approved
            or vehicle.driver_id != driver.id or not vehicle.is_active or vehicle.eligibility_status != Verification.approved
            or not 2 <= len(people) == group.capacity_used <= vehicle.permitted_passenger_capacity
            or set(slot["trips"]) != {t.id for t in trips} or people != {t.commuter_id for t in trips}
            or held != people | {driver.user_id} or len(trips) != len(people)
            or any(t.status != TripStatus.proposed or t.travel_date != group.travel_date
                   or t.direction != group.direction or not db.get(User, t.commuter_id).is_active for t in trips)
            or datetime.combine(group.travel_date, datetime.min.time(), IST) + timedelta(
                seconds=slot["start_s"]) <= datetime.now(IST)):
        raise HTTPException(409, "This shared ride has changed or expired. Release it and run a new search.")
