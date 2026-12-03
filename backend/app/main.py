"""FastAPI application factory."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.config import get_settings
from app.routers import (
    agents,
    auth,
    dashboard,
    executions,
    health,
    memory,
    tools,
    workflows,
    workspaces,
)

log = logging.getLogger("agentforge")

SPA_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
MAX_BODY_BYTES = 2 * 1024 * 1024


def _run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    command.upgrade(cfg, "head")


def _sync_registry() -> None:
    from app.db import session_scope
    from app.tools.registry import sync_tool_definitions

    try:
        with session_scope() as db:
            sync_tool_definitions(db)
    except Exception:  # the readiness probe reports database problems; startup should not crash-loop
        log.exception("could not sync the tool registry")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.run_migrations_on_start:
        _run_migrations()
    if settings.app_env != "test":
        _sync_registry()
    worker = None
    if settings.embedded_worker and settings.app_env != "test":
        from app.services.jobs import Worker

        worker = Worker(mode="embedded")
        worker.start()
    app.state.worker = worker
    log.info(
        "%s %s started (env=%s, embedded_worker=%s)",
        settings.app_name,
        __version__,
        settings.app_env,
        settings.embedded_worker,
    )
    try:
        yield
    finally:
        if worker is not None:
            worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-AF-Client"],
        max_age=600,
    )

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = uuid.uuid4().hex[:12]
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Request body too large."}, status_code=413)
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error (request %s)", request_id)
            response = JSONResponse(
                {"detail": "Internal server error", "request_id": request_id}, status_code=500
            )
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Content-Security-Policy", SPA_CSP)
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": [str(p) for p in e.get("loc", [])], "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        first = errors[0] if errors else {"msg": "Invalid request"}
        field = ".".join(x for x in first.get("loc", [])[1:] if x) if errors else ""
        message = f"{field}: {first['msg']}" if field else first["msg"]
        return JSONResponse({"detail": message, "errors": errors}, status_code=422)

    for module in (auth, workspaces, agents, workflows, executions, tools, memory, dashboard, health):
        app.include_router(module.router)
    app.include_router(agents.templates_router)
    app.include_router(workflows.meta_router)

    dist = Path(settings.frontend_dist).resolve() if settings.frontend_dist else None
    if dist and (dist / "index.html").exists():
        if (dist / "assets").exists():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
        index = dist / "index.html"

        @app.exception_handler(StarletteHTTPException)
        async def spa_fallback(request: Request, exc: StarletteHTTPException) -> Response:
            path = request.url.path
            if exc.status_code == 404 and request.method == "GET" and not path.startswith("/api"):
                candidate = (dist / path.lstrip("/")).resolve()
                if candidate.is_file() and candidate.is_relative_to(dist):
                    return FileResponse(candidate)
                return FileResponse(index, headers={"Cache-Control": "no-cache"})
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    else:

        @app.get("/", include_in_schema=False)
        def root() -> dict[str, str]:
            return {"name": settings.app_name, "api": "/api", "docs": "/api/docs"}

    @app.get("/api", include_in_schema=False)
    def api_root() -> dict[str, str]:
        return {"name": settings.app_name, "version": __version__}

    return app


def get_app() -> FastAPI:
    return create_app()
