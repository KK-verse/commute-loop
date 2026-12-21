"""Central configuration. Every secret comes from environment variables."""
import os
import secrets
from pathlib import Path

from .pooling import Rules


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


BASE_DIR = Path(__file__).resolve().parent.parent
# Load a local project-root .env for direct uvicorn runs. Docker Compose also
# reads this file; environment variables already provided by the host win.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR.parent / ".env", override=False)
except ImportError:
    pass

TILE_URL = os.getenv("TILE_URL", "")
TILE_CREDIT = os.getenv("TILE_CREDIT", "")

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'commuteloop.db'}")
if DATABASE_URL.startswith(("postgres://", "postgresql://")):
    DATABASE_URL = "postgresql+psycopg2://" + DATABASE_URL.split("://", 1)[1]
HOSTED = _bool("RENDER", False) or os.getenv("APP_ENV","").lower() in ("production","prod")
LOCAL_DEV = os.getenv("APP_ENV","").lower() in ("development","test") and not HOSTED
JWT_SECRET = os.getenv("JWT_SECRET") or ("" if HOSTED else secrets.token_hex(32))
if HOSTED and len(JWT_SECRET) < 32:
    raise ValueError("Configure a strong JWT_SECRET before hosting.")
JWT_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "12"))
OTP_TEST_MODE = LOCAL_DEV and _bool("OTP_TEST_MODE", False)
OTP_TTL_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
DEMO_MODE = not HOSTED and _bool("DEMO_MODE", LOCAL_DEV)
ADMIN_PHONE = os.getenv("ADMIN_PHONE", "+919000000000")
ADMIN_NAME = os.getenv("ADMIN_NAME", "CommuteLoop Admin")
# Routing is independent of the Leaflet tile service.
ROUTING_PROVIDER = os.getenv("ROUTING_PROVIDER", "osrm").lower()
ROUTING_URL = os.getenv("ROUTING_URL", "" if HOSTED else "http://127.0.0.1:5005").rstrip("/")
ROUTING_TIMEOUT_S = float(os.getenv("ROUTING_TIMEOUT_S", "6"))
MAX_ROAD_SNAP_M = int(os.getenv("MAX_ROAD_SNAP_M", "150"))
PILOT_FALLBACK_RADIUS_M = int(os.getenv("PILOT_FALLBACK_RADIUS_M", "300"))
if not (0 < PILOT_FALLBACK_RADIUS_M <= 500 and 0 < MAX_ROAD_SNAP_M <= 300 and 0 < ROUTING_TIMEOUT_S <= 15):
    raise ValueError("Check pilot radius (1–500 m), road snap (1–300 m) and timeout (up to 15 s).")
DOCUMENT_STORAGE_DIR = Path(os.getenv("DOCUMENT_STORAGE_DIR", str(BASE_DIR / "private_documents")))
FRONTEND_DIR = Path(os.getenv("FRONTEND_DIR", str(BASE_DIR.parent / "frontend")))

# Match limits are independent of the simulated technology demo.
MATCHING_DEMO = _bool("MATCHING_DEMO", False)
MATCH_PRIVATE_OSRM_HOST = os.getenv("MATCH_PRIVATE_OSRM_HOST", "").lower()
MATCH_RULES = Rules(
    weights=tuple(float(x) for x in os.getenv("MATCH_WEIGHTS", ".30,.30,.20,.10,.10").split(",")),
    wait=int(os.getenv("MATCH_WAIT_MIN", "12"))*60, spread=int(os.getenv("MATCH_SPREAD_MIN", "25"))*60,
    extra=int(os.getenv("MATCH_DETOUR_MIN", "15"))*60, extra_m=int(os.getenv("MATCH_DETOUR_M", "4000")),
    proximity=int(os.getenv("MATCH_PROXIMITY_M", "8000")), tolerance=int(os.getenv("MATCH_OVERLAP_M", "35")),
    dwell=int(os.getenv("MATCH_STOP_S", "30")), min_saving=float(os.getenv("MATCH_MIN_SAVING", ".05")),
    pool=int(os.getenv("MATCH_POOL", "8")), size=int(os.getenv("MATCH_GROUP_SIZE", "3")))

# Explicit local sandbox opt-in. Simulation also requires demo accounts.
CLOUD_DEMO = HOSTED and _bool("CLOUD_DEMO", False)
ALLOW_SIMULATION = CLOUD_DEMO or (_bool("ALLOW_SIMULATION", False) and LOCAL_DEV)
DEMO_KEYS = {}
if HOSTED:
    from sqlalchemy.engine import make_url
    db_url = make_url(DATABASE_URL)
    if (db_url.get_backend_name() != "postgresql" or not db_url.host
            or db_url.query.get("sslmode") not in ("require", "verify-ca", "verify-full")):
        raise ValueError("Hosting requires a TLS PostgreSQL connection.")
if CLOUD_DEMO:
    DEMO_KEYS = {role: os.environ["DEMO_" + role.upper() + "_KEY"]
                 for role in ("admin", "driver", "commuter")}
    if (any(len(k) < 32 or not k.isascii() for k in DEMO_KEYS.values())
            or len({JWT_SECRET, *DEMO_KEYS.values()}) != 4):
        raise ValueError("Use separate random role keys and signing secret (32+ characters).")
    ADMIN_PHONE = "+919000000000"
    if ROUTING_PROVIDER != "osrm" or ROUTING_URL != "http://127.0.0.1:5005":
        raise ValueError("Demo requires the in-container OSRM process.")
