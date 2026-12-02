"""
CAPITALIS V2 - FastAPI Backend
Entry point. Run with:
    uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
"""

import os
import re
import time
import logging
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

_env_path = Path(__file__).resolve().parent.parent / ".env"
if _env_path.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(_env_path, override=False)
    except ImportError:
        # Parse manually — python-dotenv not installed
        for _line in _env_path.read_text().splitlines():
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _, _v = _line.partition("=")
                os.environ.setdefault(_k.strip(), _v.strip().strip('"\''))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

# ---------------------------------------------------------------------------
# Simple sliding-window rate limiter (no external deps)
# ---------------------------------------------------------------------------
_rate_store: dict[str, list[float]] = defaultdict(list)

_RATE_RULES: dict[str, tuple[int, int]] = {
    # path_prefix: (max_requests, window_seconds)
    "/api/auth/login":    (30,   60),
    "/api/auth/register": (15,  300),
    "/api/equity/search": (300,  60),   # Yahoo Finance proxy
    "/api/reporting/":    (30,   60),   # PDF generation is heavy
    "/api/":              (3000, 60),  # High-throughput institutional dashboard quota
}

_EXEMPT_IPS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _check_rate_limit(ip: str, path: str) -> bool:
    """Returns True if request is allowed, False if rate-limited."""
    # Never rate-limit loopback or local development
    if os.environ.get("ENV", "development") != "production" or ip in _EXEMPT_IPS:
        return True

    now = time.monotonic()
    for prefix, (limit, window) in _RATE_RULES.items():
        if path.startswith(prefix):
            key = f"{ip}:{prefix}"
            hits = _rate_store[key]
            cutoff = now - window
            hits[:] = [t for t in hits if t > cutoff]
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True
    return True

from .routers import portfolio, screener, scorer, equity, ml_predictions, reporting, billing, market, broker, share, referral
from .routers import auth as auth_router
from .routers import alerts as alerts_router
from .routers import value_chain as value_chain_router
from .routers import community as community_router
from .routers import decision as decision_router
from .routers.settings_router import router as settings_router
from .cache.memory_cache import cache
from .db import init_db

logger = logging.getLogger(__name__)

ENV = os.environ.get("ENV", "development")
API_VERSION = "2.0.0"

ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]

# Regex fallback — accept Cloudflare Pages (*.pages.dev), Vercel (*.vercel.app),
# Railway preview (*.up.railway.app) and the production custom domain.
# Keeps preview deploys working without manual env-var updates per branch.
ALLOWED_ORIGIN_REGEX = (
    r"^https://("
    r"capitalis(app|terminal)?\.pages\.dev"
    r"|[a-z0-9-]+\.capitalisapp\.pages\.dev"
    r"|[a-z0-9-]+--capitalis[a-z0-9-]*\.pages\.dev"
    r"|[a-z0-9-]+\.vercel\.app"
    r"|capitalis\.io"
    r"|app\.capitalis\.io"
    r")$"
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("CAPITALIS V2 API starting — ENV=%s", ENV)
    yield
    cache.clear()
    logger.info("CAPITALIS V2 API shutdown complete.")


app = FastAPI(
    title="CAPITALIS V2 API",
    version=API_VERSION,
    description="Capitalis — portfolio analysis API.",
    # Disable Swagger UI and ReDoc in production to reduce attack surface
    docs_url="/api/docs" if ENV != "production" else None,
    redoc_url="/api/redoc" if ENV != "production" else None,
    openapi_url="/api/openapi.json" if ENV != "production" else None,
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# Middleware stack (order matters: outermost = first to run on request)
# ---------------------------------------------------------------------------

# GZip compression for responses > 1KB
app.add_middleware(GZipMiddleware, minimum_size=1024)

# CORS — env-var allowlist + regex fallback for known prod hosts (Pages, Vercel, custom domain)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    max_age=600,
)


# ---------------------------------------------------------------------------
# Security headers middleware
# ---------------------------------------------------------------------------
@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    ip = request.client.host if request.client else "unknown"
    if not _check_rate_limit(ip, request.url.path):
        logger.warning("Rate limit exceeded: ip=%s path=%s", ip, request.url.path)
        return JSONResponse(
            status_code=429,
            content={"status": "error", "detail": "Too many requests. Please slow down."},
            headers={"Retry-After": "60"},
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; "
        "connect-src 'self'; "
        "frame-ancestors 'none';"
    )
    if ENV == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    return response


# ---------------------------------------------------------------------------
# Global exception handler — never leak stack traces to clients
# ---------------------------------------------------------------------------
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception on %s %s: %s", request.method, request.url.path, exc, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"status": "error", "detail": "An internal server error occurred."},
    )


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
app.include_router(auth_router.router, prefix="/api/auth", tags=["Auth"])
app.include_router(portfolio.router, prefix="/api/portfolio", tags=["Portfolio"])
app.include_router(screener.router, prefix="/api/screener", tags=["Screener"])
app.include_router(scorer.router, prefix="/api/scorer", tags=["Scorer"])
app.include_router(equity.router, prefix="/api/equity", tags=["Equity"])
app.include_router(ml_predictions.router, prefix="/api/predictions", tags=["ML Predictions"])
app.include_router(reporting.router, prefix="/api/reporting", tags=["Reporting"])
app.include_router(settings_router, prefix="/api/settings", tags=["Settings"])
app.include_router(billing.router, prefix="/api/billing", tags=["Billing"])
app.include_router(market.router,  prefix="/api/market",  tags=["Market"])
app.include_router(alerts_router.router, prefix="/api/alerts", tags=["Alerts"])
app.include_router(value_chain_router.router, prefix="/api/value-chain", tags=["Value Chain"])
app.include_router(community_router.router, prefix="/api/community", tags=["Community"])
app.include_router(broker.router, prefix="/api/broker", tags=["Broker"])
app.include_router(share.router, prefix="/api/share", tags=["Share"])
app.include_router(referral.router, prefix="/api/referral", tags=["Referral"])
app.include_router(decision_router.router, prefix="/api/decision", tags=["Decision"])


# ---------------------------------------------------------------------------
# Health check & Root
# ---------------------------------------------------------------------------
@app.get("/", tags=["System"])
def root():
    return {
        "status": "operational",
        "service": "CAPITALIS V2 API",
        "version": API_VERSION,
        "environment": ENV,
        "endpoints": {
            "health": "/api/health",
            "docs": "/api/docs" if ENV != "production" else None,
            "decision": "/api/decision",
            "screener": "/api/screener",
            "scorer": "/api/scorer",
            "portfolio": "/api/portfolio"
        }
    }


@app.get("/api/health", tags=["System"])
def health_check():
    return {"status": "operational", "version": API_VERSION, "environment": ENV}
