import asyncio
from contextlib import asynccontextmanager

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from .http_guard import ApiGuard
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .routers import execution
from .database import SessionLocal, get_db, init_db
from .demo import seed_demo, seed_pool, upgrade_demo
from .models import Role, User
from .routers import admin, analytics, auth, commuter, driver, maps, matches, meta, pools, technology_demo
from .security import normalise_phone, require_role


@asynccontextmanager
async def lifespan(_: FastAPI):
    app.state.changed = asyncio.Event()
    init_db()
    with SessionLocal() as db:
        if config.CLOUD_DEMO:
            from .demo import POOL_RIDERS
            allowed = [f"+91900000030{i}" for i in range(1, len(POOL_RIDERS)+1)] + ["+919000000401"]
            invalid = ((User.role == Role.admin) & (User.phone != normalise_phone(config.ADMIN_PHONE))) | (
                (User.role != Role.admin) & (User.is_demo.is_(False) | User.phone.not_in(allowed)))
            if db.scalar(select(User.id).where(invalid)):
                raise RuntimeError("Use a dedicated, empty demonstration database.")
        else:
            upgrade_demo(db)
        phone = normalise_phone(config.ADMIN_PHONE)
        if not db.scalar(select(User.id).where(User.phone == phone)):
            db.add(User(phone=phone, full_name=config.ADMIN_NAME, role=Role.admin, phone_verified=True,
                        onboarding_complete=True))
            db.commit()
        if config.CLOUD_DEMO:
            seed_pool(db)
        if config.DEMO_MODE:
            seed_demo(db)
            if config.MATCHING_DEMO:
                seed_pool(db)
    if not config.CLOUD_DEMO:
        yield
        return
    from .worker import run_once
    import logging
    await asyncio.to_thread(run_once)
    async def refresh():
        while True:
            await asyncio.sleep(3600)
            try:
                await asyncio.to_thread(run_once)
            except Exception:
                logging.error("Schedule extension failed. Retrying next hour.")
    task = asyncio.create_task(refresh())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


app = FastAPI(title="CommuteLoop API", version="0.1.0", lifespan=lifespan)
for r in (execution.router, meta.router, analytics.router, auth.router, commuter.router, driver.router, maps.router, admin.router, matches.router, pools.router, technology_demo.router):
    app.include_router(r)


@app.middleware("http")
async def signal_changes(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if (request.method in {"PUT", "PATCH", "POST", "DELETE"} and response.status_code < 300
            and path.startswith(("/api/driver/", "/api/admin/", "/api/commuter/", "/api/rides/"))
            and not path.endswith("/search")):
        app.state.changed.set()
        app.state.changed = asyncio.Event()
    return response


app.add_middleware(ApiGuard)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    errors = [{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]
    return JSONResponse({"detail":errors},status_code=422)


@app.post("/api/admin/demo/seed", tags=["admin"])
def reseed(_: User = Depends(require_role(Role.admin)), db: Session = Depends(get_db)):
    if not config.DEMO_MODE:
        return {"seeded": False, "reason": "Demo mode is off."}
    return seed_demo(db)


# Frontend (static PWA). API routes above take precedence.
if config.FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=config.FRONTEND_DIR / "css"), name="css")
    app.mount("/js", StaticFiles(directory=config.FRONTEND_DIR / "js"), name="js")
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIR / "assets"), name="assets") \
        if (config.FRONTEND_DIR / "assets").exists() else None

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(config.FRONTEND_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(config.FRONTEND_DIR / "index.html")
