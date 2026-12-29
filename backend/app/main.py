import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.routes.chat import router as chat_router
from app.routes.admin import router as admin_router
from app.dependencies import (
    RateLimitMiddleware, CSRFMiddleware, BodySizeLimitMiddleware,
    BotDetectionMiddleware, get_allowed_origins,
)
import hmac
import logging
import os
import time

logger = logging.getLogger(__name__)

# Track process start time for uptime calculation.
_start_time = time.time()

# Render sets RENDER=true automatically. Use this to detect production
# and enforce security requirements that are optional in local dev.
_IS_PRODUCTION = bool(os.getenv("RENDER"))


def _validate_production_env():
    """Verify required secrets are set when running in production.

    In local dev (no RENDER env var), missing secrets trigger warnings.
    In production, missing secrets fail the startup — silent fallback to
    open access is too dangerous for an app serving vulnerable populations.
    """
    issues = []

    if not os.environ.get("SESSION_SECRET"):
        msg = "SESSION_SECRET is not set — session tokens will not be signed."
        if _IS_PRODUCTION:
            issues.append(msg)
        else:
            logger.warning(f"{msg} This is fine for local dev.")

    if not os.environ.get("ADMIN_API_KEY"):
        msg = "ADMIN_API_KEY is not set — admin panel is publicly accessible."
        if _IS_PRODUCTION:
            issues.append(msg)
        else:
            logger.warning(f"{msg} This is fine for local dev.")

    from app.privacy.redaction_service import mode as redactor_mode
    from app.services import staff
    staff.accounts()  # raises if STAFF_ACCOUNTS is malformed
    if redactor_mode() != "off" and not os.environ.get("REDACTOR_URL"):
        raise RuntimeError("REDACTOR_MODE is set but REDACTOR_URL is not")

    if not os.environ.get("DATABASE_URL"):
        msg = "DATABASE_URL is not set — no search results will be returned."
        if _IS_PRODUCTION:
            issues.append(msg)
        else:
            logger.warning(msg)

    if issues:
        for issue in issues:
            logger.critical(f"PRODUCTION SECURITY: {issue}")
        raise RuntimeError(
            f"Missing required environment variables in production: "
            f"{'; '.join(issues)}"
        )


def _purge_expired():
    from app.services import access_log, audit_log, handoffs, persistence, session_store
    for step in (
        audit_log.purge_expired, session_store.purge_expired,
        handoffs.purge_expired, access_log.purge_expired, persistence.purge_expired,
    ):
        try:
            step()
        except Exception:
            logger.exception("Removing expired records failed; will retry")


async def _purge_regularly():
    from app.privacy.retention import PURGE_INTERVAL_SECONDS
    while True:
        await asyncio.to_thread(_purge_expired)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Startup/shutdown lifecycle. Hydrates persisted data on boot."""

    # Validate production environment before anything else
    _validate_production_env()

    from app.services import persistence
    if persistence.is_enabled():
        from app.services.audit_log import hydrate_from_db as hydrate_audit
        from app.services.session_store import hydrate_from_db as hydrate_sessions
        events = hydrate_audit()
        sessions = hydrate_sessions()
        from app.services import access_log, handoffs
        access_log.hydrate_from_db()
        handoffs.hydrate_from_db()
        logger.info(f"Startup hydration: {events} events, {sessions} sessions from SQLite")

    # Pre-warm the semantic router (Tier 2) so it's ready for the
    # first user query. Downloads the model (~80 MB) on first run.
    # Non-blocking: if sentence-transformers isn't installed or the
    # download fails, the router stays disabled and Tiers 1+3 handle
    # all routing.
    try:
        from app.services.semantic_router import initialize as sr_init
        ok = sr_init()
        if ok:
            logger.info("Semantic router (Tier 2): ready")
        else:
            logger.warning(
                "Semantic router (Tier 2): not available. "
                "Install with: pip install sentence-transformers"
            )
    except Exception as e:
        logger.warning(f"Semantic router init failed: {e}")

    purge_task = asyncio.create_task(_purge_regularly())
    yield
    purge_task.cancel()
    # Shutdown: close DB connection pool and SQLite persistence
    try:
        from app.rag.query_executor import dispose_engine
        dispose_engine()
        logger.info("PostgreSQL connection pool disposed")
    except Exception as e:
        logger.warning(f"Engine disposal failed: {e}")
    from app.services import persistence as p
    p.close()


app = FastAPI(
    title="YourPeer Chatbot API",
    description="A chatbot for the YourPeer network by Streetlives.",
    lifespan=lifespan,
)

# --- CORS ---
# Allowed origins are read from the CORS_ALLOWED_ORIGINS env var
# (comma-separated). Defaults to localhost for local dev.
# In production, set to the actual frontend domain(s).
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# --- CSRF protection ---
# Validates Origin header on POST/PUT/DELETE to prevent cross-site forgery.
app.add_middleware(CSRFMiddleware)

# --- Rate limiting ---
# Protects /chat/ and /chat/feedback. Admin and health routes are exempt.
app.add_middleware(RateLimitMiddleware)

# --- Body size limit ---
# Rejects oversized request bodies before parsing (50KB cap).
app.add_middleware(BodySizeLimitMiddleware)

# --- Bot detection ---
# Blocks known scanner User-Agents and bans IPs that probe honeypot paths.
app.add_middleware(BotDetectionMiddleware)

# --- API routes ---
app.include_router(chat_router)
app.include_router(admin_router)


@app.get("/api/health/live")
def health_live():
    """Liveness probe — confirms the process is running.

    Intentionally does NOT hit the database, the LLM API, or the
    semantic router. Returns 200 as long as the HTTP handler can
    execute. Intended for Render's platform probe, which needs a
    tight-timeout response and treats non-200 as "restart the
    service." Coupling that probe to the DB caused a brief DB stall
    to bounce the whole service (April 17, 2026 incident).

    For a deep check — database reachability, LLM health, router
    status — use /api/health.
    """
    return {"status": "alive", "uptime_seconds": round(time.time() - _start_time)}


@app.get("/api/health")
def health(request: Request):
    """Deep readiness check — verifies each dependency independently.

    Hits the database, Anthropic API, and semantic router. Intended
    for monitoring dashboards, admin tooling, and on-demand checks.
    Not suitable for Render's platform probe — a transient DB stall
    here will cause Render to consider the service unhealthy and
    restart it. Render should probe /api/health/live instead.

    Returns 200 when the database is reachable (required for search
    results). Returns 503 when the database is unreachable.

    Detailed diagnostics (latency, model info, uptime) are only
    included when the admin API key is provided via Authorization
    header. Without auth, returns only the status — enough for
    monitoring without exposing internal architecture details.
    """
    from datetime import datetime, timezone

    # Check if admin auth is provided for detailed view
    _admin_key = os.environ.get("ADMIN_API_KEY")
    _auth = request.headers.get("authorization", "")
    _is_admin = (
        not _admin_key  # dev mode — show everything
        or hmac.compare_digest(_auth, f"Bearer {_admin_key}")
    )

    checks: dict = {}
    overall = "healthy"

    # --- Database (critical — without it, no search results) ---
    try:
        t0 = time.perf_counter()
        from app.rag.query_executor import test_connection
        db_ok = test_connection()
        db_ms = round((time.perf_counter() - t0) * 1000, 1)
        if db_ok:
            checks["database"] = {"status": "up"}
            if _is_admin:
                checks["database"]["latency_ms"] = db_ms
        else:
            checks["database"] = {"status": "down"}
            overall = "unhealthy"
    except Exception as e:
        checks["database"] = {"status": "down"}
        if _is_admin:
            checks["database"]["error"] = str(e)[:120]
        overall = "unhealthy"

    # --- LLM / Anthropic API (non-critical — regex-only fallback) ---
    try:
        from app.llm.claude_client import ping_llm
        llm_health = ping_llm()
        llm_status = llm_health["status"]

        # Map fine-grained statuses to health check semantics
        if llm_status == "up":
            checks["llm"] = {"status": "up"}
            if _is_admin:
                checks["llm"]["latency_ms"] = llm_health.get("latency_ms")
                checks["llm"]["detail"] = llm_health.get("detail")
                checks["llm"]["cached"] = llm_health.get("cached", False)
        elif llm_status == "unavailable":
            checks["llm"] = {"status": "unavailable"}
            if _is_admin:
                checks["llm"]["detail"] = llm_health.get("detail")
            if overall == "healthy":
                overall = "degraded"
        else:
            # auth_error, rate_limited, timeout, api_error
            checks["llm"] = {"status": "degraded"}
            if _is_admin:
                checks["llm"]["detail"] = llm_health.get("detail")
                checks["llm"]["error_type"] = llm_status
                checks["llm"]["cached"] = llm_health.get("cached", False)
            if overall == "healthy":
                overall = "degraded"
    except Exception as e:
        checks["llm"] = {"status": "degraded"}
        if _is_admin:
            checks["llm"]["detail"] = f"Health check error: {str(e)[:80]}"
        if overall == "healthy":
            overall = "degraded"

    # --- Semantic router (informational — optional Tier 2 enhancement) ---
    try:
        from app.services.semantic_router import get_status as _sr_status
        sr = _sr_status()
        if sr["available"]:
            if sr.get("functional", True):
                checks["semantic_router"] = {"status": "up"}
            else:
                checks["semantic_router"] = {"status": "degraded"}
            if _is_admin:
                checks["semantic_router"]["model"] = sr["model"]
                checks["semantic_router"]["route_count"] = sr["route_count"]
                checks["semantic_router"]["service_routes"] = sr.get("service_routes")
                checks["semantic_router"]["population_routes"] = sr.get("population_routes")
                checks["semantic_router"]["total_utterances"] = sr.get("total_utterances")
                checks["semantic_router"]["embedding_dim"] = sr.get("embedding_dim")
                checks["semantic_router"]["functional"] = sr.get("functional")
        else:
            checks["semantic_router"] = {"status": "not_loaded", "required": False}
    except Exception:
        checks["semantic_router"] = {"status": "not_loaded", "required": False}

    payload = {
        "status": overall,
        "uptime_seconds": round(time.time() - _start_time),
        "checks": checks,
    }
    if _is_admin:
        payload["timestamp"] = datetime.now(timezone.utc).isoformat()
        payload["uptime_seconds"] = round(time.time() - _start_time)

    status_code = 503 if overall == "unhealthy" else 200
    return JSONResponse(content=payload, status_code=status_code)


@app.get("/")
def root():
    return {"message": "YourPeer chatbot API is running. Frontend served by Next.js."}
