"""Dated shared rides. Driver actions and passenger acknowledgements are serialized."""
from copy import deepcopy
from datetime import datetime, timezone
from time import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .. import config
from ..database import get_db
from ..models import (AssignmentStatus, DriverAssignment, DriverProfile, MatchGroup, MatchParticipant,
                      MatchStatus, RideExecution, RideHold, Role, TripInstance, TripStatus, User, Vehicle, Verification)
from ..pilot import POOL_VERSION
from ..ride_view import summary, details
from ..reservations import IST, lock_writes, shared_dto
from ..security import current_user
from ..services import notify, today_ist

router = APIRouter(prefix="/api/rides", tags=["Ride execution"])
END = {"completed", "cancelled", "partial", "interrupted"}
MOVING = {"en_route", "in_progress"}
STALE = 30


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["ready", "start", "navigate", "arrive", "board", "pickup", "dropoff", "no_show",
                    "cancel_seat", "cancel", "interrupt", "complete", "pause", "resume", "speed", "reset"]
    reason: str = Field(default="Driver unavailable", min_length=1, max_length=250, pattern=r"\S")
    version: int = Field(ge=0, strict=True)
    mode: Literal["simulation", "gps"] | None = None
    speed: Literal[1, 10, 30, 60, 120] = 30


class Fix(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy: float = Field(gt=0, le=100)
    timestamp: float = Field(gt=0)


def check(ok, message="Ride state changed. Refresh and check the next stop."):
    if not ok:
        raise HTTPException(409, message)


def groups(u, demo):
    q = select(MatchGroup).where(MatchGroup.engine_version == POOL_VERSION,
        (MatchGroup.status == MatchStatus.confirmed) |
        ((MatchGroup.status == MatchStatus.cancelled) & MatchGroup.id.in_(
            select(RideExecution.id).where(RideExecution.phase == "cancelled"))))
    if u.role == Role.admin:
        return q.where(MatchGroup.is_demo == demo)
    q = q.where(MatchGroup.is_demo == u.is_demo)
    if u.role == Role.driver:
        if not u.driver_profile or u.driver_profile.verification_status != Verification.approved:
            raise HTTPException(403, "Driver approval required.")
        return q.where(MatchGroup.driver_id == u.driver_profile.id)
    return q.where(MatchGroup.id.in_(select(MatchParticipant.match_group_id).where(
        MatchParticipant.commuter_id == u.id, MatchParticipant.response == "accepted")))


def access(db, u, gid, demo=False):
    g = db.scalar(groups(u, demo).where(MatchGroup.id == gid))
    if not g:
        raise HTTPException(404, "Ride not available.")
    return g


def trips(db, g):
    return {t.id: t for t in db.scalars(select(TripInstance).where(TripInstance.match_group_id == g.id))}


def assignment(db, g):
    return db.scalar(select(DriverAssignment).where(DriverAssignment.match_group_id == g.id,
                                                    DriverAssignment.driver_id == g.driver_id))


def validate(db, g, rows):
    d, v = db.get(DriverProfile, g.driver_id), db.get(Vehicle, g.vehicle_id)
    a = assignment(db, g)
    slot = g.constraint_results["shared"]
    people = {t.commuter_id for t in rows.values()}
    accepted = set(db.scalars(select(MatchParticipant.commuter_id).where(
        MatchParticipant.match_group_id == g.id, MatchParticipant.response == "accepted")))
    held = set(db.scalars(select(RideHold.user_id).where(RideHold.match_group_id == g.id,
                          RideHold.travel_date == g.travel_date, RideHold.direction == g.direction)))
    check(d and d.user.is_active and d.user.is_demo == g.is_demo and d.verification_status == Verification.approved
          and v and v.is_active and v.driver_id == d.id and v.eligibility_status == Verification.approved
          and (not d.licence_expiry or d.licence_expiry >= g.travel_date)
          and (not v.insurance_expiry or v.insurance_expiry >= g.travel_date)
          and a and a.status == AssignmentStatus.accepted and g.travel_date.weekday() in d.available_days
          and 2 <= len(rows) == len(people) == g.capacity_used <= v.permitted_passenger_capacity
          and set(rows) == set(slot["trips"]) and people == accepted and held == people | {d.user_id}
          and all(t.is_demo == g.is_demo and t.travel_date == g.travel_date and t.direction == g.direction
                  and db.get(User,t.commuter_id).is_active and db.get(User,t.commuter_id).is_demo == g.is_demo
                  for t in rows.values()), "Assignment, approvals or capacity are no longer valid.")


def initial(g):
    return dict(index=0, progress=0, speed=30, moving=False, since=None, started=None, ended=None,
                peak=0, passengers={tid:{"status":"waiting"} for tid in g.constraint_results["shared"]["trips"]})


def targets(slot):
    # OSRM leg lengths index the original road polyline, including optional driver anchors.
    distances = [0]
    for _, meters in slot["legs"]:
        distances.append(distances[-1]+meters)
    return distances


def progress(s, slot, now):
    if not s["moving"]:
        return s["progress"]
    i = s["index"]
    dist = targets(slot)
    elapsed = max(0, now-s["since"])*s["speed"]
    # Average road speed works even when a no-show skips an intermediate drop-off.
    velocity = dist[-1]/max(1,slot["driving_s"])
    return min(dist[i], s["progress"] + elapsed*max(1,velocity))


def onboard(s):
    return sum(p["status"] == "onboard" for p in s["passengers"].values())


def advance(run, s, slot):
    while s["index"] < len(slot["stops"]):
        stop = slot["stops"][s["index"]]
        if stop["trip"] and s["passengers"][stop["trip"]]["status"] not in ("cancelled", "no_show"):
            break
        if stop["type"] == "end":
            break
        s["index"] += 1
    run.phase = "at_stop" if s["index"] < len(slot["stops"]) else "finish"


def terminate(db, g, run, reason=None, *, rematch=False):
    s = deepcopy(run.state)
    rows = trips(db,g)
    now = time()
    delivered = 0
    for tid,p in s["passengers"].items():
        if p["status"] == "delivered":
            delivered += 1
        elif p["status"] not in ("cancelled","no_show"):
            p["status"] = "interrupted" if p["status"] == "onboard" else "cancelled"
        rows[tid].status = TripStatus.completed if p["status"] == "delivered" else TripStatus.cancelled
    run.phase = ("completed" if delivered == len(rows) else "partial" if delivered else
                 "interrupted" if reason and s["started"] else "cancelled")
    s.update(moving=False, ended=now, reason=reason)
    run.state, run.fix = s, None
    run.version += 1
    a = assignment(db,g)
    a.completed_at = datetime.now(timezone.utc)
    if not delivered:
        a.status = AssignmentStatus.cancelled
    if rematch:
        return  # The release transaction sends one cancellation notice per passenger.
    for t in rows.values():
        notify(db,t.commuter_id,"Ride "+run.phase,"Open Live trips for your final passenger status.", "trip")


def simulation_allowed(db, g):
    if not config.ALLOW_SIMULATION:
        return False
    if g.is_demo:
        return True
    # The private staging sandbox can simulate an all-invited, regular group.
    if not config.CLOUD_DEMO:
        return False
    from ..models import TesterAccess
    ids = set(db.scalars(select(MatchParticipant.commuter_id).where(MatchParticipant.match_group_id == g.id)))
    ids.add(db.get(DriverProfile, g.driver_id).user_id)
    return ids == set(db.scalars(select(TesterAccess.user_id).where(TesterAccess.user_id.in_(ids))))


def begin(db, g, rows, cmd):
    check(cmd.action in ("ready","cancel") and cmd.version == 0)
    validate(db,g,rows)
    check(all(t.status == TripStatus.confirmed for t in rows.values()))
    mode = cmd.mode or "gps"
    if cmd.action == "ready":
        if config.CLOUD_DEMO and mode != "simulation":
            raise HTTPException(403, "The hosted demonstration supports simulation only.")
        if mode == "simulation":
            check(simulation_allowed(db, g), "Simulation requires an eligible sandbox group.")
        else:
            check(g.travel_date == today_ist(), "GPS trips can only start on their scheduled date.")
        participants = {t.commuter_id for t in rows.values()}
        for other in db.scalars(select(MatchGroup).join(RideExecution, RideExecution.id == MatchGroup.id)
                                .where(RideExecution.phase.not_in(END))):
            check(other.driver_id != g.driver_id and not participants.intersection(
                t.commuter_id for t in trips(db,other).values()), "Another ride is already active.")
    run = RideExecution(id=g.id, mode=mode, phase="ready", version=0, state=initial(g))
    db.add(run)
    return run


def transition(db,g,run,cmd,rows,uid):
    slot = g.constraint_results["shared"]
    s, now, action = deepcopy(run.state), time(), cmd.action
    run.state = s
    idx = s["index"]
    stop = slot["stops"][idx] if idx < len(slot["stops"]) else None
    tid = stop["trip"] if stop else None
    passenger = s["passengers"].get(tid)
    simulated = run.mode == "simulation"
    if action in ("interrupt","complete"):
        check((action == "interrupt" and s["started"]) or (action == "complete" and run.phase == "finish"))
        if action == "complete":
            check(not onboard(s) and all(p["status"] in ("delivered","cancelled","no_show")
                                       for p in s["passengers"].values()))
        terminate(db,g,run,"journey interrupted" if action == "interrupt" else None)
        return
    if action == "ready":
        check(run.version == 0)
    elif action == "start":
        check(run.phase == "ready")
        check(simulated or g.travel_date == today_ist())
        assignment(db,g).started_at = datetime.now(timezone.utc)
        s.update(started=now,since=now,moving=simulated,speed=cmd.speed)
        advance(run,s,slot)
        run.phase = "en_route"
        for t in rows.values():
            t.status = TripStatus.in_progress
            notify(db,t.commuter_id,"Driver en route","Open Live trips to follow this ride.", "trip")
    elif action == "navigate":
        check(run.phase == "at_stop" and stop)
        run.phase = "in_progress" if onboard(s) else "en_route"
        s.update(since=now,moving=simulated)
    elif action in ("speed","pause","resume"):
        check(simulated and run.phase in MOVING)
        check(action == "speed" or (action == "pause") == s["moving"])
        s.update(progress=progress(s,slot,now),since=now)
        if action == "speed":
            s["speed"] = cmd.speed
        else:
            s["moving"] = action == "resume"
    elif action == "reset":
        check(simulated and run.phase != "ready")
        run.state, run.phase = initial(g), "ready"
        assignment(db,g).started_at = None
        for t in rows.values():
            t.status = TripStatus.confirmed
    elif action == "arrive":
        check(run.phase in MOVING and stop)
        if simulated:
            check(progress(s,slot,now) >= targets(slot)[idx]-.1,"The simulated vehicle is still moving.")
        s.update(moving=False, progress=targets(slot)[idx])
        if stop["type"] == "end":
            run.phase = "finish"
        else:
            run.phase = "arrived"
            passenger["arrived"] = now
    else:
        check(run.phase == "arrived" and passenger)
        if action == "board":
            check(rows[tid].commuter_id == uid and stop["type"] == "pickup" and passenger["status"] == "waiting")
            passenger.update(status="verified",verified=now)
        else:
            if action == "pickup":
                check(stop["type"] == "pickup" and passenger["status"] == "verified",
                      "The assigned passenger must confirm boarding first.")
                passenger.update(status="onboard",picked=now)
                s["peak"] = max(s["peak"],onboard(s))
            elif action in ("no_show","cancel_seat"):
                check(stop["type"] == "pickup" and passenger["status"] == "waiting")
                passenger.update(status="no_show" if action=="no_show" else "cancelled",cancelled=now)
                rows[tid].status = TripStatus.cancelled
            elif action == "dropoff":
                check(stop["type"] == "dropoff" and passenger["status"] == "onboard")
                passenger.update(status="delivered",dropped=now)
            else:
                raise HTTPException(409,"Invalid stop action.")
            s["index"] += 1
            advance(run,s,slot)
    run.version += 1


@router.post("/{gid}/actions")
def act(gid:str, body:Command, user=Depends(current_user), db=Depends(get_db)):
    lock_writes(db)
    g = access(db,user,gid)
    if user.role != (Role.commuter if body.action=="board" else Role.driver):
        raise HTTPException(403,"This action is unavailable for your role.")
    rows = trips(db,g)
    run = db.get(RideExecution,gid) or begin(db,g,rows,body)
    check(run.version == body.version and run.phase not in END)
    if body.action == "cancel":
        from ..reservations import cancel_ride
        cancel_ride(db, g, user, body.reason.strip(), run)
        db.commit()
        return {"phase":run.phase,"version":run.version}
    if body.action != "interrupt":
        validate(db,g,rows)
    transition(db,g,run,body,rows,user.id)
    db.commit()
    return {"phase":run.phase,"version":run.version}


@router.put("/{gid}/location")
def locate(gid:str, body:Fix | None = None, user=Depends(current_user), db=Depends(get_db)):
    lock_writes(db)
    if config.CLOUD_DEMO:
        raise HTTPException(403, "GPS is disabled in this demonstration.")
    g = access(db,user,gid)
    run = db.get(RideExecution,gid)
    if user.role != Role.driver:
        raise HTTPException(403,"Only the assigned driver can share GPS.")
    check(run and run.mode == "gps" and run.phase not in END and run.state["started"])
    if body:
        validate(db,g,trips(db,g))
        now = time()
        check(-3 <= now-body.timestamp <= STALE, "Stale GPS reading.")
        check(not run.fix or body.timestamp > run.fix["timestamp"],"Older GPS reading.")
        check(28.3 <= body.lat <= 28.7 and 77.2 <= body.lng <= 77.65, "Outside the Noida pilot.")
        if run.fix and body.timestamp-run.fix["timestamp"] < 1:
            raise HTTPException(429,"Wait before the next GPS reading.")
        run.fix = body.model_dump()
    else:
        run.fix = None
    db.commit()
    return {"ok":True}



@router.get("")
def schedule(response:Response, demo:bool=False, user=Depends(current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return [summary(db,g,db.get(RideExecution,g.id)) for g in db.scalars(
        groups(user,demo).order_by(MatchGroup.travel_date,MatchGroup.direction.desc()))]


@router.get("/{gid}")
def detail(gid:str, response:Response, demo:bool=False, user=Depends(current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    g = access(db,user,gid,demo)
    rows = trips(db,g)
    if g.status != MatchStatus.cancelled and user.role == Role.commuter and not any(t.commuter_id == user.id for t in rows.values()):
        raise HTTPException(404,"Ride not available.")
    run = db.get(RideExecution,gid)
    s = run.state if run else initial(g)
    slot = shared_dto(db,g)
    now = time()
    return details(db,g,run,user,rows,s,slot,now,targets(slot),progress(s,slot,now),
                   simulation_allowed(db, g))
