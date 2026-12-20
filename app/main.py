"""ShortLink API.

Endpoints
  POST /api/links          create a short link            -> 201
  GET  /api/links/{code}   statistics for one link        -> 200 / 404
  GET  /{code}             redirect to the original URL   -> 307 / 404
  GET  /health             health of the application      -> 200
  GET  /metrics            Prometheus metrics (not logged)
"""

import asyncio
import logging
import random
import time
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import AnyHttpUrl, BaseModel, Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import metrics
from app.config import Settings, load_settings
from app.logging_setup import configure_logging
from app.store import CodeTakenError, LinkStore

logger = logging.getLogger("shortlink.api")
request_logger = logging.getLogger("shortlink.request")

RESERVED_CODES = {"api", "health", "metrics", "docs", "redoc", "openapi.json"}


class StorageUnavailableError(Exception):
    """Simulated storage outage (only raised when CHAOS_ERROR_RATE > 0)."""


class LinkCreate(BaseModel):
    url: AnyHttpUrl = Field(description="The long URL to shorten (http or https).")
    custom_code: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{3,32}$",
        description="Optional custom short code.",
    )


class LinkOut(BaseModel):
    code: str
    url: str
    short_url: str
    clicks: int
    created_at: str


# ---------------------------------------------------------------------------
# Middleware: one JSON log line and Prometheus samples for every request
# ---------------------------------------------------------------------------
def _level_for(status: int) -> int:
    if status >= 500:
        return logging.ERROR
    if status >= 400:
        return logging.WARNING
    return logging.INFO


class ObservabilityMiddleware:
    """Pure ASGI middleware (no BaseHTTPMiddleware, so streaming is unaffected)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == "/metrics":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:16]
        scope.setdefault("state", {})["request_id"] = request_id
        status = 500
        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append(
                    (b"x-request-id", request_id.encode())
                )
            await send(message)

        metrics.HTTP_IN_PROGRESS.inc()
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            metrics.HTTP_IN_PROGRESS.dec()
            elapsed = time.perf_counter() - started
            # Route *template* (/api/links/{code}), never the raw path, so
            # random URLs cannot create unlimited Prometheus time series.
            route_obj = scope.get("route")
            route = getattr(route_obj, "path", None) or "unmatched"
            method = scope["method"]
            metrics.HTTP_REQUESTS.labels(method, route, str(status)).inc()
            metrics.HTTP_LATENCY.labels(method, route).observe(elapsed)
            request_logger.log(
                _level_for(status),
                "%s %s -> %d in %.1f ms", method, scope["path"], status, elapsed * 1000,
                extra={
                    "event": "http_request", "method": method, "path": scope["path"],
                    "route": route, "status": status,
                    "duration_ms": round(elapsed * 1000, 2), "request_id": request_id,
                },
            )


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------
def create_app(settings: Settings | None = None, store: LinkStore | None = None) -> FastAPI:
    settings = settings or load_settings()
    store = store or LinkStore()
    configure_logging(settings)
    started_at = time.time()

    app = FastAPI(title="ShortLink", version=settings.version)
    app.add_middleware(ObservabilityMiddleware)
    metrics.APP_INFO.labels(
        settings.service, settings.version, settings.environment,
        settings.student_name, settings.student_id,
    ).set(1)
    metrics.LINKS_STORED.set(store.count())

    def link_out(link) -> LinkOut:
        return LinkOut(
            code=link.code, url=link.url, short_url=f"{settings.base_url}/{link.code}",
            clicks=link.clicks, created_at=link.created_at.isoformat(timespec="seconds"),
        )

    async def chaos() -> None:
        """Fault injection for demos: random delay and random storage errors."""
        if settings.chaos_max_delay_ms:
            await asyncio.sleep(random.uniform(0, settings.chaos_max_delay_ms) / 1000)
        if settings.chaos_error_rate and random.random() < settings.chaos_error_rate:
            raise StorageUnavailableError("simulated storage outage")

    # ---------------- error handlers ----------------
    def error(request: Request, status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content={"error": {"code": code, "message": message},
                     "request_id": request.state.request_id if hasattr(request.state, "request_id") else None},
        )

    @app.exception_handler(StorageUnavailableError)
    async def storage_unavailable(request: Request, exc: StorageUnavailableError) -> JSONResponse:
        logger.error("Link storage unavailable", extra={"event": "storage_unavailable",
                     "error_type": type(exc).__name__, "path": request.url.path})
        return error(request, 503, "STORAGE_UNAVAILABLE", "Link storage is temporarily unavailable.")

    @app.exception_handler(RequestValidationError)
    async def validation_failed(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in e["loc"] if p != "body") for e in exc.errors()]
        logger.warning("Request validation failed", extra={"event": "validation_failed", "fields": fields})
        return error(request, 422, "VALIDATION_ERROR", f"Invalid fields: {', '.join(fields)}")

    # ---------------- routes ----------------
    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "service": settings.service,
            "version": settings.version,
            "uptime_seconds": round(time.time() - started_at, 1),
            "links_stored": store.count(),
        }

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/api/links", status_code=201, response_model=LinkOut, dependencies=[Depends(chaos)])
    async def create_link(body: LinkCreate, request: Request):
        if body.custom_code and body.custom_code.lower() in RESERVED_CODES:
            logger.warning("Reserved code requested", extra={"event": "code_reserved", "code": body.custom_code})
            return error(request, 409, "CODE_RESERVED", "This short code is reserved.")
        try:
            link = store.create(str(body.url), body.custom_code)
        except CodeTakenError:
            logger.warning("Custom code already taken", extra={"event": "code_taken", "code": body.custom_code})
            return error(request, 409, "CODE_TAKEN", "This short code is already in use.")
        metrics.LINKS_CREATED.inc()
        metrics.LINKS_STORED.set(store.count())
        logger.info("Short link created", extra={"event": "link_created", "code": link.code,
                                                 "custom": body.custom_code is not None})
        return link_out(link)

    @app.get("/api/links/{code}", response_model=LinkOut, dependencies=[Depends(chaos)])
    async def link_stats(code: str, request: Request):
        link = store.get(code)
        if link is None:
            logger.warning("Stats requested for unknown code", extra={"event": "link_not_found", "code": code[:40]})
            return error(request, 404, "LINK_NOT_FOUND", "No short link with this code.")
        return link_out(link)

    # Declared last so /health, /metrics and /docs are matched first.
    @app.get("/{code}", dependencies=[Depends(chaos)], response_model=None)
    async def follow(code: str, request: Request):
        link = store.record_click(code)
        if link is None:
            metrics.REDIRECTS.labels("not_found").inc()
            logger.warning("Unknown short code", extra={"event": "redirect_not_found", "code": code[:40]})
            return error(request, 404, "LINK_NOT_FOUND", "No short link with this code.")
        metrics.REDIRECTS.labels("found").inc()
        return RedirectResponse(link.url, status_code=307)

    logger.info("ShortLink started", extra={
        "event": "startup", "chaos_error_rate": settings.chaos_error_rate,
        "chaos_max_delay_ms": settings.chaos_max_delay_ms})
    return app


app = create_app()
