"""Short write transactions for the existing proposal, approval and trip lifecycle."""
from dataclasses import asdict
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
    from .models import RideExecution
    for g in upcoming:
        run = db.get(RideExecution,g.id)
        if run and run.phase in ("completed","partial","interrupted","cancelled"):
            continue
        if not run and g.travel_date == now.date() and g.constraint_results["shared"]["finish_s"] <= (
                now.hour*3600 + now.minute*60 + now.second):
            continue
        raise HTTPException(409, "You have an upcoming shared ride. Skip or withdraw it before changing your schedule or preferences.")


def shared_dto(db, group, viewer=None):
    if not group or group.engine_version != POOL_VERSION:
        return None
    route = db.scalar(select(Route).where(Route.match_group_id == group.id))
    data = {**group.constraint_results["shared"], "geometry": json.loads(route.geometry_polyline),
            "status": group.status.value, "group_id": group.id, "demo": group.is_demo}
    if viewer:
        mine = db.scalar(select(TripInstance.id).where(TripInstance.match_group_id == group.id,
                                                        TripInstance.commuter_id == viewer))
        data["geometry"]["coordinates"] = [[round(x,3),round(y,3)] for x,y in data["geometry"]["coordinates"]]
        data["stops"] = [x if x["trip"] == mine else dict(x, lat=round(x["lat"],3),
                         lng=round(x["lng"],3), name="Shared stop") for x in data["stops"]]
        data["riders"] = [r if r["trip"] == mine else dict(r,name="Other rider") for r in data["riders"]]
        data["revisions"] = {k:v for k,v in data.get("revisions",{}).items() if k == mine}
    return data


def release(db, group, reason):
    from .models import RideExecution
    run = db.get(RideExecution, group.id)
    if run:
        if run.phase not in ("completed", "partial", "cancelled", "interrupted"):
            from .routers.execution import terminate
            terminate(db, group, run, "driver unavailable")
        return
    assignment = db.scalar(select(DriverAssignment).where(DriverAssignment.match_group_id == group.id))
    _release_assignment(db, group, assignment, reason)


def _release_assignment(db, group, assignment, message, *, driver_cancel=False, withdrawn=None):
    group.status = MatchStatus.cancelled
    assignment.status = AssignmentStatus.cancelled
    db.execute(delete(RideHold).where(RideHold.match_group_id == group.id))
    release_group_trips(db, group, message, driver_cancel=driver_cancel, withdrawn=withdrawn)


def cancel_ride(db, group, driver, reason, run=None):
    """Both driver endpoints call under lock_writes, before committing."""
    from .models import CancellationRecord, Role
    from .services import notify
    if (not group or group.engine_version != POOL_VERSION or group.driver_id != driver.driver_profile.id
            or group.is_demo != driver.is_demo or group.travel_date < today_ist()
            or group.status not in (MatchStatus.proposed, MatchStatus.approved, MatchStatus.confirmed)
            or (run and (run.phase != "ready" or run.state["started"]))):
        raise HTTPException(409, "Only an unstarted, scheduled ride can be cancelled.")
    assignment = db.scalar(select(DriverAssignment).where(
        DriverAssignment.match_group_id == group.id, DriverAssignment.driver_id == group.driver_id))
    rows = db.scalars(select(TripInstance).where(TripInstance.match_group_id == group.id)).all()
    if (not assignment or assignment.status != AssignmentStatus.accepted or assignment.started_at
            or assignment.completed_at or {t.id for t in rows} != set(group.constraint_results["shared"]["trips"])
            or any(t.status not in (TripStatus.proposed, TripStatus.confirmed) or t.travel_date != group.travel_date
                   or t.direction != group.direction for t in rows)):
        raise HTTPException(409, "This assignment has changed. Check its current status.")
    if run:
        from .routers.execution import terminate
        terminate(db, group, run, "driver unavailable", rematch=True)
        run.state = dict(run.state, owners={t.commuter_id:t.id for t in rows})
    when = f"{group.travel_date} ({group.direction.value})"
    _release_assignment(db, group, assignment, f"Driver cancelled {when}. The trip returned to matching.",
                        driver_cancel=True)
    db.add(CancellationRecord(match_group_id=group.id, cancelled_by=driver.id, cancelled_by_role=Role.driver,
                              reason=reason, kind="driver_cancel"))
    for uid in db.scalars(select(User.id).where(User.role == Role.admin, User.is_active.is_(True))):
        notify(db, uid, "Driver cancelled a ride", f"{when} / {'Demo' if group.is_demo else 'Regular'}. Review the dated ride under Reassignment.", "driver_cancel")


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

    # Repeat eligibility checks under the write lock against the reserved trips.
    # The existing immutable route and quote remain binding even if rates change.
    if "inputs" in group.constraint_results:
        from .routers.pools import Search, collect, digest, check_overlaps
        data = Search(day=group.travel_date, direction=group.direction, trips=slot["trips"])
        current, shift, riders = collect(db, driver.user, data, held=group.id)
        snapshot = shared_dto(db, group)
        for key in ("status", "group_id", "fingerprint"):
            snapshot.pop(key)
        if (current != group.vehicle_id or driver.user.is_demo != group.is_demo
                or shift.opens > slot["start_s"] or shift.closes < slot["finish_s"]
                or digest([asdict(r) for r in riders]) != group.constraint_results["inputs"]
                or digest([driver.user_id, current, snapshot]) != slot["fingerprint"]
                or sum(r["share"] for r in slot["riders"]) != slot["gross"]
                or not check_overlaps(db, driver.user, data, riders, [slot], exclude=group.id)):
            raise HTTPException(409, "The held ride changed. Release it and review a fresh route.")
