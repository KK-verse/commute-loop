import asyncio
import logging
from sqlalchemy.exc import OperationalError, InterfaceError, TimeoutError as PoolTimeout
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
from .models import Role, User, TesterAccess
from .routers import admin, analytics, auth, commuter, driver, maps, matches, meta, pools, technology_demo
from .security import normalise_phone, require_role


DB_UNAVAILABLE = (OperationalError, InterfaceError, PoolTimeout)


def initialize():
    init_db()
    with SessionLocal() as db:
        if config.CLOUD_DEMO:
            from .demo import POOL_RIDERS
            allowed = [f"+91900000030{i}" for i in range(1, len(POOL_RIDERS)+1)] + ["+919000000401"]
            invalid = ((User.role == Role.admin) & (User.phone != normalise_phone(config.ADMIN_PHONE))) | (
                (User.role != Role.admin) & (
                    (User.is_demo.is_(True) & User.phone.not_in(allowed)) |
                    (User.is_demo.is_(False) & ~select(TesterAccess.phone).where(
                        TesterAccess.user_id == User.id, TesterAccess.phone == User.phone,
                        TesterAccess.role == User.role, TesterAccess.password_hash.is_not(None)).exists())))
            if db.scalar(select(User.id).where(invalid)):
                raise RuntimeError("Use a dedicated staging database with known demo and invited accounts only.")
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

    if config.CLOUD_DEMO:
        from .worker import run_once
        run_once()


async def initialize_cloud():
    # Retry idempotent bootstrap only. Never replay a user transaction.
    for delay in (0, 1, 2, 4):
        await asyncio.sleep(delay)
        try:
            await asyncio.to_thread(initialize)
        except DB_UNAVAILABLE:
            logging.warning("Database startup connection unavailable")
        else:
            app.state.initialized = True
            logging.info("Database and schedules ready")
            return
    logging.warning("Startup retries exhausted. Next API request can retry after cooldown.")


async def maintain():
    from .worker import run_once
    while True:
        await asyncio.sleep(3600)
        if app.state.initialized:
            try:
                await asyncio.to_thread(run_once)
            except Exception:
                logging.error("Schedule extension failed. Retrying next hour.")


def start_bootstrap():
    async def bootstrap():
        try:
            await initialize_cloud()
        except Exception as exc:
            logging.error("Database initialization blocked (%s)", type(exc).__name__)
        finally:
            app.state.retry_at = asyncio.get_running_loop().time() + 15
    app.state.bootstrap = asyncio.create_task(bootstrap())


@asynccontextmanager
async def lifespan(_: FastAPI):
    app.state.changed = asyncio.Event()
    if not config.CLOUD_DEMO:
        initialize()
        app.state.initialized = True
        yield
        return
    app.state.initialized = False
    start_bootstrap()
    task = asyncio.create_task(maintain())
    try:
        yield
    finally:
        task.cancel()
        app.state.bootstrap.cancel()
        await asyncio.gather(task, app.state.bootstrap, return_exceptions=True)


app = FastAPI(title="CommuteLoop API", version="0.1.0", lifespan=lifespan)
for r in (execution.router, meta.router, analytics.router, auth.router, commuter.router, driver.router, maps.router, admin.router, matches.router, pools.router, technology_demo.router):
    app.include_router(r)


@app.middleware("http")
async def signal_changes(request, call_next):
    path = request.url.path
    if (config.CLOUD_DEMO and path.startswith("/api/") and path not in ("/api/config", "/api/health")
            and not getattr(app.state, "initialized", False)):
        if app.state.bootstrap.done() and asyncio.get_running_loop().time() >= app.state.retry_at:
            start_bootstrap()
        return unavailable()
    response = await call_next(request)
    if (request.method in {"PUT", "PATCH", "POST", "DELETE"} and response.status_code < 300
            and path.startswith(("/api/driver/", "/api/admin/", "/api/commuter/", "/api/rides/"))
            and not path.endswith("/search")):
        app.state.changed.set()
        app.state.changed = asyncio.Event()
    return response


def unavailable():
    return JSONResponse({"detail": "CommuteLoop is reconnecting to its database. Try again shortly."},
                        status_code=503, headers={"Retry-After": "5"})


async def database_error(request, exc):
    return unavailable()


for error in DB_UNAVAILABLE:
    app.add_exception_handler(error, database_error)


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

    @app.get("/recovery.js", include_in_schema=False)
    def recovery():
        return FileResponse(config.FRONTEND_DIR / "recovery.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(config.FRONTEND_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(config.FRONTEND_DIR / "index.html")
