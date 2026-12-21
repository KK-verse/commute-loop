from fastapi import APIRouter, Depends, Response
from ..database import get_db
from ..fares import current, solo
from ..services import today_ist
from calendar import monthrange
from datetime import date

from ..models import Role, User
from ..routing import preview
from ..schemas import RoutePreviewIn
from ..security import require_role

router = APIRouter(prefix="/api/maps", tags=["maps"])


@router.post("/route")
async def preview_route(body: RoutePreviewIn, response: Response, db=Depends(get_db), user: User = Depends(require_role(Role.commuter))):
    response.headers["Cache-Control"] = "private, no-store"
    uid = user.id
    result = await preview(body, uid)
    if body.fare_days is None:
        return result
    rate = current(db)
    db.close()
    def summary(r):
        m, s = r["distance_meters"], r["duration_seconds"]
        return dict(m=m, s=s, cost=solo(rate, m, s))
    costs = {body.direction: summary(result)}
    reverse = "return" if body.direction == "outbound" else "outbound"
    costs[reverse] = summary(result["opposite"]) if result["opposite"] else None
    now = today_ist()
    days = sum(date(now.year, now.month, i).weekday() in body.fare_days
               for i in range(1,monthrange(now.year, now.month)[1]+1))
    daily = sum(c["cost"] for c in costs.values()) if costs[reverse] else None
    result["pricing"] = dict(**costs, daily=daily, monthly=daily*days if daily is not None else None,
                             days=days, month=now.strftime("%B"), rates=rate.model_dump())
    return result
