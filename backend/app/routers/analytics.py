"""Snapshots are estimates. No payment processing or automatic trip completion."""
from datetime import date, timedelta
from calendar import monthrange
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func

from ..database import get_db
from ..fares import Rates, current
from ..models import (RideExecution, DriverProfile, MatchGroup, MatchStatus, Pricing, RecurringPlan, Role,
                      TripInstance, TripStatus, User, Vehicle, Verification)
from ..pilot import POOL_VERSION, pilot_plan
from ..reservations import lock_writes
from ..security import require_role
from ..services import audit, today_ist

router = APIRouter(prefix="/api", tags=["fare estimates"])
admin = require_role(Role.admin)


@router.get("/admin/pricing")
def pricing(user=Depends(admin), db=Depends(get_db)):
    return current(db)


@router.put("/admin/pricing")
def update_price(body: Rates, user=Depends(admin), db=Depends(get_db)):
    if body.model_fields_set != set(Rates.model_fields):
        raise HTTPException(422, "Provide every pricing parameter.")
    lock_writes(db)
    db.merge(Pricing(id=1, settings=body.model_dump()))
    audit(db, user.id, "update_pricing", "pricing", "1", body.model_dump())
    db.commit()
    return body


def period(day, unit):
    if unit == "week":
        first = day-timedelta(days=day.weekday())
        return first, first+timedelta(days=6)
    if unit == "month":
        return day.replace(day=1), day.replace(day=monthrange(day.year,day.month)[1])
    return day, day


def snapshots(db, *conditions):
    groups = db.scalars(select(MatchGroup).where(
        MatchGroup.engine_version == POOL_VERSION,
        MatchGroup.status.in_((MatchStatus.approved, MatchStatus.confirmed)), *conditions)
        .order_by(MatchGroup.travel_date.desc(), MatchGroup.created_at.desc()))
    for g in groups:
        ride = g.constraint_results["shared"]
        if "gross" not in ride:
            continue  # preserve earlier, unpriced reservations
        trips = db.scalars(select(TripInstance).where(TripInstance.match_group_id == g.id)).all()
        run = db.get(RideExecution,g.id)
        if run and run.phase in ("cancelled","interrupted"):
            continue
        if run and run.phase in ("completed","partial"):
            done = [r for r in ride["riders"] if run.state["passengers"][r["trip"]]["status"] == "delivered"]
            if not done:
                continue
            gross = sum(r["share"] for r in done)
            state = run.state
            seconds = max(0, state["ended"]-state["started"])
            seat_seconds = sum(p["dropped"]-p["picked"] for p in state["passengers"].values()
                               if p["status"] == "delivered")
            yield g, dict(ride, riders=done, gross=gross, peak=state["peak"], simulated=run.mode=="simulation",
                          seconds=seconds, seat_seconds=seat_seconds,
                          partial=run.phase=="partial", payout=ride["payout"] if gross==ride["gross"] else None), "completed", trips
            continue
        if (len(trips) != len(ride["riders"]) or {t.id for t in trips} != set(ride["trips"])
                or any(t.status in (TripStatus.cancelled, TripStatus.skipped) for t in trips)):
            continue
        complete = all(t.status == TripStatus.completed for t in trips)
        stage = ("completed" if complete else "confirmed") if g.status == MatchStatus.confirmed else "proposed"
        yield g, ride, stage, trips


def scheduled(plan, first, last, excluded):
    return sum(plan.start_date <= d and (not plan.end_date or d <= plan.end_date)
               and d.weekday() in plan.weekdays and d not in excluded
               for d in (first+timedelta(days=i) for i in range((last-first).days+1)))


@router.get("/commuter/savings")
def savings(user=Depends(require_role(Role.commuter)), db=Depends(get_db)):
    today = today_ist()
    history, examples = [], {}
    ids = select(TripInstance.match_group_id).where(TripInstance.commuter_id == user.id)
    for g, ride, stage, trips in snapshots(db, MatchGroup.id.in_(ids)):
        trip = next(t for t in trips if t.commuter_id == user.id)
        r = next((r for r in ride["riders"] if r["trip"] == trip.id),None)
        if not r:
            continue
        history.append(dict(day=g.travel_date, direction=g.direction, stage=stage, simulated=ride.get("simulated", False), solo=r["solo_paise"],
                            share=r["share"], saving=r["saving"], percent=r["percent"]))
        if stage != "completed" and g.travel_date >= today:
            examples[trip.plan_id] = r
    projections = dict(day=0, week=0, month=0)
    directions = []
    for p in db.scalars(select(RecurringPlan).where(pilot_plan(), RecurringPlan.commuter_id == user.id,
                                                     RecurringPlan.is_active.is_(True))):
        if p.id not in examples:
            continue
        directions.append(p.direction)
        excluded = set(db.scalars(select(TripInstance.travel_date).where(
            TripInstance.plan_id == p.id, TripInstance.status.in_(
                (TripStatus.cancelled, TripStatus.skipped, TripStatus.completed)))))
        for unit in projections:
            start, end = period(today, unit)
            projections[unit] += scheduled(p, max(start,today), end, excluded)*examples[p.id]["saving"]
    return dict(rows=history, projections=projections, directions=directions,
                completed=sum(r["saving"] for r in history if r["stage"]=="completed"))


@router.get("/driver/earnings")
def earnings(user=Depends(require_role(Role.driver)), db=Depends(get_db)):
    return [dict(day=g.travel_date, direction=g.direction, stage=stage, simulated=r.get("simulated",False), gross=r["gross"], payout=r["payout"])
            for g,r,stage,_ in snapshots(db, MatchGroup.driver_id == user.driver_profile.id)]


def totals(records, rate):
    riders = sum(len(r["riders"]) for r in records)
    seats = sum(r["capacity"] for r in records)
    people = [p for r in records for p in r["riders"]]
    baseline = sum(p["solo_m"] for p in people)/1000
    shared = sum(r["distance_m"] for r in records)/1000
    delta = baseline-shared
    litres = delta/rate.km_l
    duration = sum(r.get("seconds",0) for r in records)
    mean = sum(r.get("seat_seconds",0) for r in records)/duration if duration else None
    return dict(passengers=riders, mean_onboard=mean, gross=sum(r["gross"] for r in records),
                peak=max((r.get("peak",0) for r in records),default=0), matches=len(records), avg=riders/len(records) if records else 0,
                utilization=100*riders/seats if seats else 0, avoided=riders-len(records),
                baseline=baseline, shared=shared, km=delta, litres=litres, kg=litres*rate.kg_l,
                saving=sum(p["saving"] for p in people))


@router.get("/admin/impact")
def impact(unit: Literal["day","week","month"]="month", day: date | None=None, demo: bool=False,
           user=Depends(admin), db=Depends(get_db)):
    day = day or today_ist()
    start,end = period(day,unit)
    rate = current(db)
    records = {"proposed":[], "confirmed":[], "completed":[], "simulated":[], "partial":[]}
    for g,ride,stage,_ in snapshots(db, MatchGroup.is_demo == demo,
            MatchGroup.travel_date.between(start,end)):
        if ride.get("partial"):
            records["partial"].append(ride)
        elif ride.get("simulated"):
            records["simulated"].append(ride)
        else:
            records[stage].append(ride)
    drivers = db.scalars(select(DriverProfile).join(User).join(Vehicle).where(
        DriverProfile.verification_status == Verification.approved, DriverProfile.city=="Noida",
        Vehicle.is_active.is_(True), Vehicle.eligibility_status==Verification.approved,
        (Vehicle.insurance_expiry.is_(None) | (Vehicle.insurance_expiry >= start)),
        User.is_demo==demo, User.is_active.is_(True))).unique()
    count = sum(any(d.weekday() in (p.available_days or []) and
                    (not p.licence_expiry or p.licence_expiry>=d)
                    for d in (start+timedelta(days=i) for i in range((end-start).days+1))) for p in drivers if (p.morning_start and p.morning_end and p.morning_start < p.morning_end)
                or (p.evening_start and p.evening_end and p.evening_start < p.evening_end))
    commuters = db.scalar(select(func.count(User.id)).where(User.role==Role.commuter, User.is_demo==demo))
    partial = records.pop("partial")
    return dict(day=day, start=start,end=end,drivers=count, commuters=commuters,
                partial=dict(count=len(partial),gross=sum(r["gross"] for r in partial),
                             passengers=sum(len(r["riders"]) for r in partial)),
                km_l=rate.km_l, kg_l=rate.kg_l, **{k:totals(v,rate) for k,v in records.items()})
