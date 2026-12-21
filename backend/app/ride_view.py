"""Read model for trip monitoring. Avoid exposing another passenger's address or fare."""
from . import config
from .models import DriverProfile, Vehicle, Role


def summary(db,g,run):
    driver = db.get(DriverProfile,g.driver_id)
    car = db.get(Vehicle,g.vehicle_id)
    slot = g.constraint_results["shared"]
    return dict(id=g.id, day=g.travel_date, direction=g.direction, demo=g.is_demo,
                phase=run.phase if run else "scheduled", mode=run.mode if run else None,
                driver=driver.user.full_name, vehicle=car.model or car.category.value, plate=car.registration_number,
                driver_status=driver.verification_status, vehicle_status=car.eligibility_status,
                departure=slot["stops"][0]["eta"], capacity=slot["capacity"])


def details(db,g,run,u,rows,s,slot,now,dist,position,allowed):
    info = summary(db,g,run)
    own = next((t.id for t in rows.values() if t.commuter_id == u.id),None)
    own = s.get("owners", {}).get(u.id, own)
    mine = u.role == Role.commuter
    passengers = s["passengers"]
    people = [dict(trip=r["trip"],name=r["name"],share=r["share"],pickup=r["pickup"],
                   **passengers[r["trip"]]) for r in slot["riders"] if not mine or r["trip"]==own]
    active = not mine or passengers[own]["status"] in ("waiting","verified","onboard")
    fix = run.fix if run and active else None
    stale = bool(fix and now-fix["timestamp"] > 30)
    if stale:
        fix = dict(timestamp=fix["timestamp"],accuracy=fix["accuracy"])
    stops = [dict(number=i+1,target=dist[i],**x) for i,x in enumerate(slot["stops"])
             if not mine or x["trip"]==own]
    idx = s["index"]
    # Passengers receive only their own stops. Round the shared line to zone-scale
    # precision for other people's residential stops before sending it to a rider.
    line = slot["geometry"]["coordinates"]
    if mine:
        line = [[round(x,3),round(y,3)] for x,y in line]
    gross = sum(x["share"] for x in people if x["status"] not in ("cancelled","no_show","interrupted"))
    return dict(**info,can_simulate=allowed,simulation_only=config.CLOUD_DEMO,version=run.version if run else 0,
                stops=stops,people=people,coordinates=line,meters=dist[-1],seconds=slot["driving_s"],
                index=idx, started=s["started"],ended=s["ended"],reason=s.get("reason"),
                position=position if active else None, fix=fix,stale=stale,now=now,
                moving=s["moving"] and active,speed=s["speed"],peak=s["peak"],
                target=dist[idx] if idx<len(dist) else dist[-1],
                leg=slot["legs"][idx-1] if 0<idx<len(dist) else [0,0],
                gross=gross, occupied=sum(x["status"]=="onboard" for x in passengers.values()))
