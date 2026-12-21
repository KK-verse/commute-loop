"""Bound API bodies before multipart parsing. Avoid reflecting submitted secrets on 422."""
from . import config
from collections import deque
from time import monotonic
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse


class ApiGuard:
    def __init__(self,app):
        self.app=app
        self.attempts={}

    async def __call__(self,scope,receive,send):
        if scope["type"]=="lifespan":
            self.attempts.clear()
        if scope["type"]!="http":
            return await self.app(scope,receive,send)
        path=scope["path"]
        async def secure(message):
            if message["type"]=="http.response.start":
                headers=MutableHeaders(scope=message)
                headers["X-Content-Type-Options"]="nosniff"
                headers["X-Frame-Options"]="DENY"
                headers["Referrer-Policy"]="strict-origin-when-cross-origin"
                headers["Permissions-Policy"]="geolocation=(self), camera=(), microphone=()"
                headers["Content-Security-Policy"]="frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
                if path.startswith("/api/"):
                    headers["Cache-Control"]="private, no-store"
                elif path.startswith("/js/") or headers.get("content-type", "").startswith("text/html"):
                    # Revalidate module imports and the app shell on navigation after a deploy.
                    headers["Cache-Control"]="no-cache"
            await send(message)
        if not path.startswith("/api/") or scope["method"] in ("GET","HEAD","OPTIONS"):
            return await self.app(scope,receive,secure)
        headers=Headers(scope=scope)
        async def reject(status,detail):
            return await JSONResponse({"detail":detail},status_code=status)(scope,receive,secure)
        if config.CLOUD_DEMO and path.rstrip("/") in {
            "/api/auth/login", "/api/auth/register", "/api/auth/request-otp", "/api/driver/documents"
        }:
            return await reject(403, "Use the invitation-only demo with synthetic data.")
        if headers.get("sec-fetch-site")=="cross-site":
            return await reject(403,"Use the application origin.")
        if path.startswith("/api/auth/") and not path.endswith("/logout"):
            now=monotonic()
            key=(scope.get("client") or ("unknown",))[0]
            if len(self.attempts)>=2048:
                self.attempts={k:v for k,v in self.attempts.items() if v and v[-1]>now-60}
                if key not in self.attempts and len(self.attempts)>=2048:
                    return await reject(429,"Please retry later.")
            bucket=self.attempts.setdefault(key,deque())
            while bucket and bucket[0]<=now-60:
                bucket.popleft()
            if len(bucket) >= (20 if config.CLOUD_DEMO else 100):
                return await reject(429,"Too many sign-in requests. Please wait.")
            bucket.append(now)
        cap=5*1024*1024+65536 if path.rstrip("/")=="/api/driver/documents" else 128*1024
        length=headers.get("content-length","0")
        if not length.isdecimal() or len(length)>12 or int(length)>cap:
            return await reject(413,"Request too large.")
        body=bytearray()
        while True:
            part=await receive()
            if part["type"]=="http.disconnect":
                return
            if len(body)+len(part.get("body",b""))>cap:
                return await reject(413,"Request too large.")
            body.extend(part.get("body",b""))
            if not part.get("more_body"):
                break
        sent=False
        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent=True
            return {"type":"http.request","body":bytes(body),"more_body":False}
        return await self.app(scope,replay,secure)
