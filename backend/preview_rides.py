"""Start a localhost-only synthetic preview. Never accepts an external DATABASE_URL."""
from pathlib import Path
import os
import secrets
from datetime import timedelta

if __name__ == "__main__":
    target = Path("work/phase7-sandbox.db").resolve()
    if not target.parent.is_dir() or target.name != "phase7-sandbox.db":
        raise SystemExit("Run from the local Codex workspace with a work folder.")
    fresh = not target.exists()
    os.environ.update(APP_ENV="development", DATABASE_URL="sqlite:///"+target.as_posix(), DEMO_MODE="true", MATCHING_DEMO="true",
                      ALLOW_SIMULATION="true", OTP_TEST_MODE="true", ADMIN_PHONE="9000000000",
                      JWT_SECRET=secrets.token_hex(32), ROUTING_PROVIDER="osrm", ROUTING_URL="http://127.0.0.1:5005")
    import uvicorn
    from app.main import app
    from app.services import today_ist
    if fresh:
        from fastapi.testclient import TestClient
        with TestClient(app) as c:
            def login(suffix):
                phone = "9000000"+suffix
                otp = c.post("/api/auth/request-otp",json=dict(phone=phone,purpose="login")).json()["test_otp"]
                token = c.post("/api/auth/login",json=dict(phone=phone,otp=otp)).json()["token"]
                return {"Authorization":"Bearer "+token}

            day = today_ist()+timedelta(days=1)
            while day.weekday()>=5:
                day+=timedelta(days=1)
            slot = dict(day=str(day),direction="morning")
            driver = login("401")
            offer = c.post("/api/driver/groups/search",headers=driver,json=slot).raise_for_status().json()["options"][0]
            group = c.post("/api/driver/groups/accept",headers=driver,json={
                **slot,"trips":offer["trips"],"fingerprint":offer["fingerprint"]}).raise_for_status().json()["group_id"]
            c.post(f"/api/admin/matches/{group}/decision",headers=login("000"),
                   json={"decision":"approve"}).raise_for_status()
            for r in offer["riders"]:
                auth = login({"Aarav":"301","Diya":"302","Ishaan":"303","Kavya":"304"}[r["name"].split()[0]])
                result = c.post(f"/api/commuter/proposals/{group}/respond",headers=auth,
                                json={"accept":True}).raise_for_status()
            print("Synthetic ride", day, result.json()["group_status"],offer["gross"],flush=True)
    uvicorn.run(app,host="127.0.0.1",port=8002)
