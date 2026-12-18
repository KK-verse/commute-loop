import asyncio
from hashlib import sha256

from fastapi import APIRouter, Depends, Response, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select

from ..database import get_db
from ..security import current_user
from ..models import (CommuteRequest, SavedLocation, DriverProfile, MatchGroup, MatchParticipant,
                      DriverAssignment, TripInstance, Vehicle, CommuterProfile)

from .. import config
from ..pilot import AREAS, PLACES
from ..routing import routing_info

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/config")
def public_config():
    """Tells the frontend which integrations are real and which are simulated. No secrets are returned."""
    return {
        "demo_mode": config.DEMO_MODE,
        "tiles": {"url": config.TILE_URL, "credit": config.TILE_CREDIT},
        "otp_test_mode": config.OTP_TEST_MODE,
        "maps": {"provider": "osm", "routing": routing_info()},
        "routing_is_simulated": False,
        "notifications": {"in_app": True, "push_fcm": False},
        "cities": ["Noida"],
        "pilot": {"places": PLACES, "areas": AREAS, "fallback_radius_m": config.PILOT_FALLBACK_RADIUS_M},
    }


def fingerprint(db):
    """Read a change fingerprint across workers without transferring trip or account data."""
    tables = (CommuteRequest, SavedLocation, DriverProfile, MatchGroup, MatchParticipant,
              DriverAssignment, TripInstance, Vehicle, CommuterProfile)
    fields = [select(expr).scalar_subquery() for model in tables
              for expr in (func.count(model.id), func.max(model.updated_at))]
    return sha256(str(tuple(db.execute(select(*fields)).one())).encode()).hexdigest()


@router.get("/revision")
async def revision(request: Request, response: Response, after: str = "", user=Depends(current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    event = request.app.state.changed
    current = await run_in_threadpool(fingerprint, db)
    if current != after:
        return current
    # Never hold a DB connection while waiting for the next successful write.
    await run_in_threadpool(db.close)
    try:
        await asyncio.wait_for(event.wait(), timeout=20)
    except TimeoutError:
        pass
    return await run_in_threadpool(fingerprint, db)
