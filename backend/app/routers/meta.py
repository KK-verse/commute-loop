import asyncio
from datetime import datetime, timedelta, timezone
from sqlalchemy import update
from ..models import Notification
from hashlib import sha256

from fastapi import APIRouter, Depends, Response, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select

from ..database import get_db
from ..security import current_user
from ..models import (CommuteRequest, SavedLocation, DriverProfile, MatchGroup, MatchParticipant,
                      DriverAssignment, TripInstance, Vehicle, CommuterProfile, Pricing, RideExecution)

from .. import config
from ..pilot import AREAS, PLACES
from ..routing import routing_info

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/ready")
def ready(response: Response, db=Depends(get_db)):
    import httpx
    from sqlalchemy import text
    from fastapi import HTTPException
    if not config.CLOUD_DEMO:
        raise HTTPException(404, "Not configured")
    try:
        db.execute(text("SELECT postgis_version()"))
        db.close()
        with httpx.Client(timeout=2, trust_env=False) as client:
            result = client.get(config.ROUTING_URL + "/route/v1/driving/77.408515,28.508028;77.34028,28.54222?overview=false")
            if result.json()["code"] != "Ok":
                raise ValueError
    except Exception:
        raise HTTPException(503, "Dependencies unavailable") from None
    return {"status": "ready"}


@router.get("/config")
def public_config():
    """Tells the frontend which integrations are real and which are simulated. No secrets are returned."""
    return {
        "demo_mode": config.DEMO_MODE,
        "cloud_demo": config.CLOUD_DEMO,
        "tiles": {"url": config.TILE_URL, "credit": config.TILE_CREDIT},
        "otp_test_mode": config.OTP_TEST_MODE,
        "maps": {"provider": "osm", "routing": routing_info()},
        "routing_is_simulated": False,
        "notifications": {"in_app": True, "push_fcm": False},
        "cities": ["Noida"],
        "pilot": {"places": PLACES, "areas": AREAS, "fallback_radius_m": config.PILOT_FALLBACK_RADIUS_M},
    }


def fingerprint(db, locations=False):
    """Read a change fingerprint across workers without transferring trip or account data."""
    tables = (CommuteRequest, SavedLocation, DriverProfile, MatchGroup, MatchParticipant,
              DriverAssignment, TripInstance, Vehicle, CommuterProfile, Pricing, RideExecution)
    fields = [select(expr).scalar_subquery() for model in tables
              for expr in (func.count(model.id), func.max(model.updated_at))]
    if not locations:
        fields[-1] = select(func.sum(RideExecution.version)).scalar_subquery()
    return sha256(str(tuple(db.execute(select(*fields)).one())).encode()).hexdigest()


@router.get("/revision")
async def revision(request: Request, response: Response, after: str = "", locations: bool = False, user=Depends(current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    event = request.app.state.changed
    current = await run_in_threadpool(fingerprint, db, locations)
    if current != after:
        return current
    # Never hold a DB connection while waiting for the next successful write.
    await run_in_threadpool(db.close)
    try:
        await asyncio.wait_for(event.wait(), timeout=20)
    except TimeoutError:
        pass
    return await run_in_threadpool(fingerprint, db, locations)


@router.get("/notifications/pending")
def pending(user=Depends(current_user), db=Depends(get_db)):
    rows = db.scalars(select(Notification).where(
        Notification.user_id == user.id, Notification.delivered.is_(False),
        Notification.read_at.is_(None), Notification.kind != "trip",
        Notification.created_at >= datetime.now(timezone.utc) - timedelta(minutes=10))
        .order_by(Notification.created_at.desc()).limit(20))
    return [dict(id=n.id, title=n.title, body=n.body, kind=n.kind) for n in rows]


@router.post("/notifications/{nid}/delivered")
def delivered(nid: str, user=Depends(current_user), db=Depends(get_db)):
    changed = db.execute(update(Notification).where(
        Notification.user_id == user.id, Notification.id == nid, Notification.read_at.is_(None),
        Notification.delivered.is_(False)).values(delivered=True)).rowcount
    db.commit()
    return {"show": bool(changed)}


@router.post("/notifications/{nid}/read")
def read(nid: str, user=Depends(current_user), db=Depends(get_db)):
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.id == nid,
               Notification.delivered.is_(True)).values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True}
