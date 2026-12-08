import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.routers import agent, audit_log, auth, orders, planning

logging.basicConfig(level=logging.INFO)
settings = get_settings()

app = FastAPI(
    title="ShelfWise API",
    description="Multi-tenant inventory planning with a human-in-the-loop planning agent.",
    # Interactive docs only outside production.
    docs_url=None if settings.is_production else "/api/docs",
    openapi_url=None if settings.is_production else "/api/openapi.json",
    redoc_url=None,
)

# Only needed when the frontend is served from another origin (Vite dev server).
# In Docker (nginx) and the single-container deploy, everything is same-origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        if not path.startswith("/api/docs"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    else:  # the single-page app (single-container deploy)
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-cache"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        )
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


for router in (auth.router, planning.router, orders.router, agent.router, audit_log.router):
    app.include_router(router)


@app.get("/api/health", tags=["ops"])
def health() -> dict[str, str]:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


if settings.static_dir:
    # Single-container deploy: serve the built frontend. Unknown paths get index.html so
    # client-side routes (/products/...) work on reload; unknown /api paths stay 404.
    static_root = Path(settings.static_dir).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        file = (static_root / path).resolve()
        if path and file.is_file() and file.is_relative_to(static_root):
            return FileResponse(file)
        return FileResponse(static_root / "index.html")
