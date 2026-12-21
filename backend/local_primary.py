"""Run the consolidated development copy on loopback only."""
from pathlib import Path
import os
import secrets
import sqlite3
from contextlib import closing

if __name__=="__main__":
    path=Path(__file__).resolve().parents[3]/"work"/"commuteloop-phase7.db"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("select count(*) from migration_archive").fetchone()[0]:
            raise SystemExit("Expected the consolidated local database")
    os.environ.update(APP_ENV="development",DATABASE_URL="sqlite:///"+path.as_posix(),OTP_TEST_MODE="true",
                      ALLOW_SIMULATION="true",DEMO_MODE="false",MATCHING_DEMO="false",ADMIN_PHONE="9000000000",
                      JWT_SECRET=secrets.token_hex(32),ROUTING_PROVIDER="osrm",ROUTING_URL="http://127.0.0.1:5005")
    import uvicorn
    from app.main import app
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost","127.0.0.1"])
    uvicorn.run(app,host="127.0.0.1",port=8003,access_log=False,proxy_headers=False)
