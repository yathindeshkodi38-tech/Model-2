"""TideProof FastAPI application entrypoint."""

from __future__ import annotations

import os
from asyncio import to_thread
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import run_migrations
from backend.routers.admin import router as admin_router
from backend.routers.audit import router as audit_router
from backend.routers.auth import router as auth_router
from backend.routers.claims import router as claims_router
from backend.routers.layers import router as layers_router
from backend.routers.ledger import router as ledger_router
from backend.routers.validation import router as validation_router
from backend.services.auth import get_jwt_secret
from backend.services.evaluator import warm_cache
from backend.services.satellite_jobs import start_worker
from backend.services.validation import get_cached_validation_summary


def get_allowed_cors_origins() -> list[str]:
    """Build controlled CORS origin allowlist from TIDEPROOF_CORS_ORIGINS env var."""
    raw = os.getenv("TIDEPROOF_CORS_ORIGINS", "").strip()
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip() and o.strip() != "*"]
    if os.getenv("TIDEPROOF_ENV", "development").strip().lower() != "production":
        for dev_origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            if dev_origin not in origins:
                origins.append(dev_origin)
    return origins


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run safe in-place DB migrations, verify JWT configuration, and warm caches."""
    get_jwt_secret()
    run_migrations()
    warm_cache()
    get_cached_validation_summary()
    stop, worker = start_worker()
    try:
        yield
    finally:
        stop.set()
        await to_thread(worker.join, 2)


app = FastAPI(
    title="TideProof API",
    description="Evidence-driven mangrove restoration verification and audit intelligence platform.",
    version="0.2.0",
    lifespan=lifespan,
)

_is_prod = os.getenv("TIDEPROOF_ENV", "development").strip().lower() == "production"
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_cors_origins(),
    allow_origin_regex=None if _is_prod else r"^http://(localhost|127\.0\.0\.1):\d+$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Attach baseline HTTP security headers without breaking API or SPA responses."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(claims_router)
app.include_router(layers_router)
app.include_router(audit_router)
app.include_router(ledger_router)
app.include_router(validation_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Basic liveness endpoint."""
    return {
        "status": "ok",
        "service": "tideproof-backend",
        "environment": os.getenv("TIDEPROOF_ENV", "development"),
    }


_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if os.getenv("TIDEPROOF_SERVE_FRONTEND", "false").strip().lower() == "true" and _FRONTEND_DIST.is_dir():
    _assets_dir = _FRONTEND_DIST / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets_dir), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        candidate = (_FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and _FRONTEND_DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(_FRONTEND_DIST / "index.html")
