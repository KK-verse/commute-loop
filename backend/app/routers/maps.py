from fastapi import APIRouter, Depends, Response

from ..models import Role, User
from ..routing import preview
from ..schemas import RoutePreviewIn
from ..security import require_role

router = APIRouter(prefix="/api/maps", tags=["maps"])


@router.post("/route")
async def preview_route(body: RoutePreviewIn, response: Response, user: User = Depends(require_role(Role.commuter))):
    response.headers["Cache-Control"] = "private, no-store"
    return await preview(body, user.id)
