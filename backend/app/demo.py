"""Isolated Noida sample accounts and one explicitly simulated match.
Distances, times and prices are fixed teaching examples, not road measurements.
"""
from datetime import time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (AssignmentStatus, CommutePreference, CommuteRequest, CommuterProfile, Direction, DriverAssignment,
                      DriverProfile, FareCalculation, LocationKind, MatchGroup, MatchParticipant, MatchStatus,
                      Payment, PaymentStatus, RecurringPlan, RequestStatus, Role, Route, RouteStop, SavedLocation,
                      TripInstance, TripStatus, User, Vehicle, VehicleType, Verification)
from .pilot import PICKUPS, OFFICES, SEED_VERSION, address
from .services import today_ist, auto_fare, distance_proportional_fares, generate_trip_instances, pattern_for


def _location(p):
    return dict(label=p["name"], address=address(p), latitude=p["point"][0], longitude=p["point"][1],
                confirmed=True, geocode_source="noida")


OFFICE = _location(OFFICES["Windsor Grand"])
RIDERS = [
    ("Demo Commuter A", "+919000000101", "Sector 46", *PICKUPS["Sector 46"]["point"], 6.0),
    ("Demo Commuter B", "+919000000102", "Sector 45", *PICKUPS["Sector 45"]["point"], 4.0),
    ("Demo Commuter C", "+919000000103", "Sector 44", *PICKUPS["Sector 44"]["point"], 1.0),
]
DEMO_DRIVERS = [("Demo Driver (approved)", "+919000000201", Verification.approved, "UP16DEMO0001"),
                ("Demo Driver (pending)", "+919000000202", Verification.pending, "UP16DEMO0002")]
AREAS = [{"name": r[2]} for r in RIDERS]


def upgrade_demo(db: Session):
    """Idempotent data migration confined to original, flagged seed accounts and seed routes."""
    phones = {r[1]: r[2] for r in RIDERS}
    riders = {u.id: phones[u.phone] for u in db.scalars(select(User).where(
        User.is_demo.is_(True), User.role == Role.commuter, User.phone.in_(phones)))}
    for uid, area in riders.items():
        for req in db.scalars(select(CommuteRequest).where(
                CommuteRequest.commuter_id == uid, CommuteRequest.is_demo.is_(True))):
            home, office = db.get(SavedLocation, req.home_location_id), db.get(SavedLocation, req.office_location_id)
            if not all(loc.user_id == uid and loc.geocode_source == "demo" for loc in (home, office)):
                continue
            for loc, data in ((home, _location(PICKUPS[area])), (office, OFFICE)):
                for k, v in data.items():
                    setattr(loc, k, v)
                loc.pickup_label = loc.pickup_latitude = loc.pickup_longitude = loc.place_id = None
            db.get(User, uid).commuter_profile.city = "Noida"

    for _, phone, _, reg in DEMO_DRIVERS:
        u = db.scalar(select(User).where(User.phone == phone, User.is_demo.is_(True), User.role == Role.driver))
        if u and u.driver_profile.city != "Noida":
            p = u.driver_profile
            p.city, p.service_areas, p.licence_number = "Noida", AREAS, "UP1620200000000"
            if not db.scalar(select(Vehicle.id).where(Vehicle.registration_number == reg)):
                for vehicle in p.vehicles:
                    if vehicle.registration_number.endswith(reg[4:]):
                        vehicle.registration_number = reg

    for group in db.scalars(select(MatchGroup).where(MatchGroup.is_demo.is_(True),
                                                      MatchGroup.engine_version == "demo-seed")):
        stops = db.scalars(select(RouteStop).join(Route).where(
            Route.match_group_id == group.id, Route.is_simulated.is_(True))).all()
        if not stops or any(s.stop_type != "dropoff" and s.commuter_id not in riders for s in stops):
            continue
        for stop in stops:
            data = OFFICE if stop.stop_type == "dropoff" else _location(PICKUPS[riders[stop.commuter_id]])
            stop.label, stop.latitude, stop.longitude = data["label"], data["latitude"], data["longitude"]
        group.engine_version = SEED_VERSION
    db.commit()


def seed_demo(db: Session) -> dict:
    if db.scalar(select(User.id).where(User.phone.in_([r[1] for r in RIDERS + DEMO_DRIVERS]))) or db.scalar(
            select(Vehicle.id).where(Vehicle.registration_number.in_([r[3] for r in DEMO_DRIVERS]))):
        return {"seeded": False, "reason": "Demo already present or a sample identifier is in use."}
    start = today_ist()
    users = []
    for name, phone, area, *_ in RIDERS:
        u = User(phone=phone, full_name=name, role=Role.commuter, phone_verified=True, is_demo=True,
                 onboarding_complete=True)
        db.add(u)
        db.flush()
        db.add(CommuterProfile(user_id=u.id, company_name="Simulated Tech Co.", city="Noida"))
        home = SavedLocation(user_id=u.id, kind=LocationKind.home, **_location(PICKUPS[area]))
        office = SavedLocation(user_id=u.id, kind=LocationKind.office, **OFFICE)
        db.add_all([home, office, CommutePreference(user_id=u.id, preferred_vehicle="auto", max_extra_minutes=15)])
        db.flush()
        req = CommuteRequest(commuter_id=u.id, home_location_id=home.id, office_location_id=office.id,
                             arrival_deadline=time(9, 0), evening_departure_time=time(18, 0),
                             travel_days=[0, 1, 2, 3, 4], preferred_vehicle="auto", max_extra_minutes=15,
                             status=RequestStatus.active, is_demo=True)
        db.add(req)
        db.flush()
        for direction, tt in ((Direction.morning, time(9, 0)), (Direction.evening, time(18, 0))):
            plan = RecurringPlan(request_id=req.id, commuter_id=u.id, direction=direction,
                                 pattern=pattern_for([0, 1, 2, 3, 4]), weekdays=[0, 1, 2, 3, 4], target_time=tt,
                                 start_date=start)
            db.add(plan)
            db.flush()
            generate_trip_instances(db, plan, is_demo=True)
        users.append(u)

    driver_profiles = []
    for name, phone, status, reg in DEMO_DRIVERS:
        du = User(phone=phone, full_name=name, role=Role.driver, phone_verified=True, is_demo=True,
                  onboarding_complete=True)
        db.add(du)
        db.flush()
        dp = DriverProfile(user_id=du.id, licence_number="UP1620200000000", city="Noida",
                           service_areas=AREAS,
                           available_days=[0, 1, 2, 3, 4], morning_start=time(7, 30), morning_end=time(10, 0),
                           evening_start=time(17, 30), evening_end=time(20, 0), verification_status=status)
        db.add(dp)
        db.flush()
        db.add(Vehicle(driver_id=dp.id, registration_number=reg, category=VehicleType.auto, model="Simulated auto",
                       permitted_passenger_capacity=3, eligibility_status=status))
        driver_profiles.append(dp)
    db.flush()

    # One SIMULATED proposed match for the demo day, so every dashboard has something real-shaped to show.
    approved = driver_profiles[0]
    veh = db.scalar(select(Vehicle).where(Vehicle.driver_id == approved.id))
    d = start
    while d.weekday() > 4:
        d += timedelta(days=1)
    group = MatchGroup(driver_id=approved.id, vehicle_id=veh.id, travel_date=d, direction=Direction.morning,
                       status=MatchStatus.proposed, score=None, capacity_used=3, is_demo=True,
                       engine_version=SEED_VERSION,
                       explanation="Simulated proposal with sample times and fares. No live route or match score.")
    db.add(group)
    db.flush()
    route = Route(match_group_id=group.id, source="simulated", is_simulated=True, total_distance_m=8000,
                  total_duration_s=28 * 60, direct_duration_s=22 * 60)
    db.add(route)
    db.flush()
    pickup_times = [time(8, 27), time(8, 38), time(8, 45)]
    seq = 0
    for i, (u, r) in enumerate(zip(users, RIDERS)):
        db.add(MatchParticipant(match_group_id=group.id, commuter_id=u.id, pickup_order=i + 1,
                                est_pickup_time=pickup_times[i], est_arrival_time=time(8, 55), response="pending"))
        db.add(RouteStop(route_id=route.id, sequence=seq, stop_type="pickup", commuter_id=u.id, label=r[2],
                         latitude=r[3], longitude=r[4], eta=pickup_times[i]))
        seq += 1
        trip = db.scalar(select(TripInstance).where(TripInstance.commuter_id == u.id, TripInstance.travel_date == d,
                                                    TripInstance.direction == Direction.morning))
        if trip:
            trip.status, trip.match_group_id = TripStatus.proposed, group.id
    db.add(RouteStop(route_id=route.id, sequence=seq, stop_type="dropoff", label=OFFICE["label"],
                     latitude=OFFICE["latitude"], longitude=OFFICE["longitude"], eta=time(8, 55)))
    db.add(DriverAssignment(match_group_id=group.id, driver_id=approved.id, status=AssignmentStatus.offered))

    total_fare = auto_fare(8.0)  # 36 + 6 x 18 = 144 (illustrative tariff from the deck)
    shares = distance_proportional_fares([r[5] for r in RIDERS], total_fare)
    for u, r, share in zip(users, RIDERS, shares):
        solo = auto_fare(r[5])
        fare = FareCalculation(match_group_id=group.id, commuter_id=u.id, passenger_distance_km=r[5],
                               total_fare_inr=total_fare, share_inr=share, solo_fare_inr=solo,
                               saving_inr=round(solo - share, 2), is_simulated=True,
                               assumptions={"tariff": "Rs 36 for first 2 km + Rs 18/km (illustrative)",
                                            "shared_route_km": 8.0, "label": "SIMULATED"})
        db.add(fare)
        db.flush()
        db.add(Payment(fare_id=fare.id, commuter_id=u.id, amount_inr=share, status=PaymentStatus.not_collected))
    db.commit()
    return {"seeded": True, "commuters": len(users), "drivers": len(driver_profiles), "shared_fare_inr": total_fare}


# Synthetic accounts only. All routes, times at stops and scores come from the live matching engine.
POOL_RIDERS = [
    ("Aarav", "Sector 143", "Windsor Grand", 0, 15),
    ("Diya", "Sector 137", "HCLTech Corporate Campus", 0, 15),
    ("Ishaan", "Sector 137", "Windsor Grand", 0, 15),
    ("Kavya", "Sector 93B", "Windsor Grand", 3, 15),
    ("Meera", "Sector 137", "Windsor Grand", 80, 15),
    ("Rohan", "Sector 44", "Advant Navis Business Park", 0, 4),
]


def seed_pool(db: Session, *, include_alternative=True):
    phones = [f"+91900000030{i}" for i in range(1, 7)] + ["+919000000401"]
    reg = "UP16POOL0001"
    if db.scalar(select(User.id).where(User.phone.in_(phones))) or db.scalar(
            select(Vehicle.id).where(Vehicle.registration_number == reg)):
        return
    days = [0, 1, 2, 3, 4]
    for phone, (name, zone, destination, delta, cap) in zip(phones, POOL_RIDERS):
        if not include_alternative and name == "Kavya":
            continue
        user = User(phone=phone, full_name=name + " (demo)", is_demo=True, role=Role.commuter,
                    phone_verified=True, onboarding_complete=True)
        db.add(user)
        db.flush()
        home = SavedLocation(user_id=user.id, kind=LocationKind.home, **_location(PICKUPS[zone]))
        if name == "Ishaan":
            home.pickup_latitude, home.pickup_longitude = 28.509528, 77.408015
            home.pickup_label = "Adjusted pickup"
        office = SavedLocation(user_id=user.id, kind=LocationKind.office, **_location(OFFICES[destination]))
        db.add_all([home, office, CommuterProfile(user_id=user.id, city="Noida", company_name="Demo office"),
                    CommutePreference(user_id=user.id, preferred_vehicle="taxi", max_extra_minutes=cap)])
        db.flush()
        am, pm = (time(hour + delta//60, delta % 60) for hour in (9, 18))
        req = CommuteRequest(commuter_id=user.id, home_location_id=home.id, office_location_id=office.id,
                             arrival_deadline=am, evening_departure_time=pm, travel_days=days,
                             preferred_vehicle="taxi", max_extra_minutes=cap, is_demo=True)
        db.add(req)
        db.flush()
        for direction, target in [(Direction.morning, am), (Direction.evening, pm)]:
            plan = RecurringPlan(request_id=req.id, commuter_id=user.id, direction=direction, weekdays=days,
                                 target_time=target, pattern=pattern_for(days), start_date=today_ist())
            db.add(plan)
            db.flush()
            generate_trip_instances(db, plan, is_demo=True)
    driver = User(phone=phones[-1], full_name="Nikhil (demo)", is_demo=True, role=Role.driver,
                  phone_verified=True, onboarding_complete=True)
    db.add(driver)
    db.flush()
    profile = DriverProfile(user_id=driver.id, licence_number="UP16POOL0001", city="Noida",
                            service_areas=[{"name": area} for area in sorted({x[1] for x in POOL_RIDERS})],
                            morning_start=time(7), morning_end=time(11), evening_start=time(17), evening_end=time(21),
                            available_days=days, verification_status=Verification.approved)
    db.add(profile)
    db.flush()
    db.add(Vehicle(driver_id=profile.id, registration_number=reg, category=VehicleType.taxi, model="Demo sedan",
                   permitted_passenger_capacity=3, eligibility_status=Verification.approved))
    db.commit()
