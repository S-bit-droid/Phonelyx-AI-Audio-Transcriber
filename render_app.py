"""Password-protected team demo. Start with Uvicorn's --factory option."""
import os
import re
import secrets
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic

from app import ROOT, create_app


def create_render_app():
    username = os.environ.get("DEMO_USERNAME", "").strip()
    password = os.environ.get("DEMO_PASSWORD", "")
    if not username or ":" in username or len(password.strip()) < 20:
        raise RuntimeError("Set DEMO_USERNAME (without a colon) and DEMO_PASSWORD "
                           "(at least 20 characters) in the hosting environment.")

    # Render supplies its exact hostname. Never accept arbitrary hosts or enable '*'.
    hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip().lower()
    if hostname and not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", hostname):
        raise RuntimeError("RENDER_EXTERNAL_HOSTNAME must be a hostname, without a scheme or port.")
    allowed_hosts = ["127.0.0.1", "localhost", "testserver"]
    if hostname:
        allowed_hosts.append(hostname)

    data_root = Path(os.environ.get("INTERVIEW_DATA_DIR") or ROOT / "runtime" / "interviews")
    # Hosted use never reads a personal local_config.py, even if accidentally present.
    app = create_app(data_root=data_root, key=os.environ.get("SARVAM_API_KEY", "").strip(),
                     allowed_hosts=allowed_hosts, hosted=True)
    basic = HTTPBasic(auto_error=False)

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.middleware("http")
    async def team_login(request, call_next):
        health_request = request.url.path == "/healthz" and request.method in {"GET", "HEAD"}
        if not health_request:
            try:
                credentials = await basic(request)
            except HTTPException:
                credentials = None
            valid = False
            if credentials:
                user_ok = secrets.compare_digest(credentials.username.encode(), username.encode())
                password_ok = secrets.compare_digest(credentials.password.encode(), password.encode())
                valid = user_ok and password_ok
            if not valid:
                return JSONResponse({"detail": "Sign in to view the team demo."}, status_code=401,
                                    headers={"WWW-Authenticate": 'Basic realm="Interview Studio"',
                                             "Cache-Control": "no-store"})
        response = await call_next(request)
        # All team members share the same workspace. Do not cache protected files.
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "Authorization"
        return response

    return app
