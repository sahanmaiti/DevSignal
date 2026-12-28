import asyncio
import logging
import sys
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

import psycopg2
from psycopg2 import errors as pg_errors
from fastapi import FastAPI, HTTPException, Query, Request, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# ── SEC-4: slowapi ────────────────────────────────────────────────────────────
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import APP_ENV, ALLOWED_ORIGINS, require_api_secrets

require_api_secrets()

from api.middleware import APIKeyMiddleware
from api.auth import (
    verify_password,
    create_access_token,
    get_user_by_email,
    create_api_key_for_user,
    list_api_keys_for_user,
    revoke_api_key,
    require_client,
    require_operator,
    require_user,
)
from storage.async_db import async_db
from storage.db_client import PoolTimeout, db_client
from storage.pipeline_store import PipelineStore

from storage.cache import cache

logger = logging.getLogger(__name__)
pipeline_store = PipelineStore(db_client)


# ─────────────────────────────────────────────────────────────────────────────
# LIMITER
# ─────────────────────────────────────────────────────────────────────────────

def _limit_key(request: Request) -> str:
    """Count each account separately. Behind Cloud Run every caller shares one address."""
    return _caller_id(request) or get_remote_address(request)


limiter = Limiter(key_func=_limit_key)


# ─────────────────────────────────────────────────────────────────────────────
# LIFESPAN
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await asyncio.to_thread(db_client.ping)
        print("[API] Database pool ready")
    except Exception:
        print("[API] WARNING: database is not ready. /ready will report unavailable.")
    try:
        yield
    finally:
        # TestClient shutdown must not close the connection a fixture is holding.
        if "pytest" not in sys.modules:
            try:
                await asyncio.to_thread(db_client.close)
            except Exception:
                print("[API] WARNING: database pool close failed.")


# ─────────────────────────────────────────────────────────────────────────────
# APP
# ─────────────────────────────────────────────────────────────────────────────

_docs_url    = None if APP_ENV == "production" else "/docs"
_redoc_url   = None if APP_ENV == "production" else "/redoc"
_openapi_url = None if APP_ENV == "production" else "/openapi.json"

app = FastAPI(
    title="DevSignal API",
    description="iOS backend for DevSignal — AI-powered iOS job radar",
    version="3.0.0",
    lifespan=lifespan,
    docs_url=_docs_url,
    redoc_url=_redoc_url,
    openapi_url=_openapi_url,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# SEC-1: CORS — no wildcard
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    max_age=600,
)

app.add_middleware(APIKeyMiddleware)


# ─────────────────────────────────────────────────────────────────────────────
# MODELS
# ─────────────────────────────────────────────────────────────────────────────

Stage = Literal["applied", "waiting", "replied", "interview", "offer", "rejected"]


class RegisterRequest(BaseModel):
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class CreateAPIKeyRequest(BaseModel):
    name: str = "default"

class ApplyRequest(BaseModel):
    stage: Stage

class UpdateApplicationRequest(BaseModel):
    stage: Optional[Stage] = None
    notes: Optional[str] = Field(default=None, max_length=4000)

class DeviceRegistrationRequest(BaseModel):
    device_token: str
    platform: str = "ios"


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def database_http_error(exc: Exception) -> HTTPException:
    """Stable client text. The exception stays in the server log."""
    logger.exception("Database request failed")
    if isinstance(exc, (PoolTimeout, psycopg2.OperationalError, pg_errors.QueryCanceled)):
        return HTTPException(status_code=503, detail="Database unavailable.")
    return HTTPException(status_code=500, detail="Request failed.")


def wire_timestamp(val):
    """UTC timestamp without fractional seconds. Swift's default ISO parser accepts this."""
    if val is None:
        return None
    if not isinstance(val, datetime):
        return val
    if val.tzinfo is None:
        val = val.replace(tzinfo=timezone.utc)
    else:
        val = val.astimezone(timezone.utc)
    return val.strftime("%Y-%m-%dT%H:%M:%SZ")


def first_present(row: dict, *keys):
    """First alias that is present, including numeric 0 and boolean False."""
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return None


def first_text(row: dict, *keys, fallback: str | None = None):
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return fallback


def to_bool(val):
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        lowered = val.lower()
        if lowered in ("yes", "true", "1"):
            return True
        if lowered in ("no", "false", "0"):
            return False
    return None


def text_or_empty(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def outreach_payload(job: dict) -> dict | None:
    """Return a reviewable draft, or withhold legacy text and stored contacts."""
    draft_text = text_or_empty(job.get("draft_text"))
    reviewable = job.get("draft_status") == "reviewable" and bool(draft_text)
    legacy = text_or_empty(job.get("outreach_message"))
    contacts_present = any(
        text_or_empty(job.get(key))
        for key in ("recruiter_name", "email", "linkedin_profile")
    )
    if reviewable:
        status = "reviewable"
        message = draft_text
    elif legacy or contacts_present:
        status = "withheld"
        message = None
    else:
        return None
    return {
        "job_id":          str(job.get("id")),
        "message":         message,
        "draft_status":    status,
        "contacts":        "withheld" if contacts_present else "absent",
        "recruiter_name":  None,
        "recruiter_email": None,
        "linkedin_url":    None,
    }


def outreach_response(job: dict) -> dict:
    payload = outreach_payload(job)
    if payload is not None:
        return payload
    return {
        "job_id":          str(job.get("id")),
        "message":         None,
        "draft_status":    "absent",
        "contacts":        "absent",
        "recruiter_name":  None,
        "recruiter_email": None,
        "linkedin_url":    None,
    }


def extract_title_from_url(url: str) -> str:
    if not url:
        return "Untitled Job"
    slug = url.split("/")[-1]
    words = slug.replace("-", " ").split()
    clean = [w for w in words if len(w) > 2]
    return " ".join(clean[:6]).title() or "Untitled Job"


def serialize_job(row: dict) -> dict:
    posted = first_present(row, "posted_at", "date_found")
    discovered = first_present(row, "discovered_at", "date_found")
    title = first_text(row, "title", "job_title", "role")
    if title is None:
        title = extract_title_from_url(row.get("url") or row.get("apply_link") or "")
    return {
        "id":                 row.get("id"),
        "title":              title,
        "company":            first_text(row, "company", fallback="Unknown Company"),
        "source":             first_present(row, "source", "job_source"),
        "url":                first_present(row, "url", "apply_link"),
        "score":              first_present(row, "score", "opportunity_score"),
        "score_breakdown":    row.get("score_breakdown"),
        "score_explanation":  row.get("score_explanation"),
        "is_remote":          to_bool(first_present(row, "is_remote", "remote")),
        "visa_sponsorship":   to_bool(first_present(row, "visa_sponsorship")),
        "is_ios_product":     row.get("is_ios_product"),
        "experience_required": first_present(row, "experience_required", "experience_req"),
        "location":           row.get("location"),
        "salary":             row.get("salary"),
        "posted_at":          wire_timestamp(posted),
        "discovered_at":      wire_timestamp(discovered),
        "application_status": row.get("application_status"),
    }


# ─────────────────────────────────────────────────────────────────────────────
# UTILITY  (no rate limit — must always respond for health probes)
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/health", tags=["utility"])
async def health_check():
    return {
        "status":    "ok",
        "service":   "devsignal-api",
        "version":   "3.0.0",
        "timestamp": wire_timestamp(datetime.now(timezone.utc)),
    }


@app.get("/ready", tags=["utility"])
async def ready():
    """Bounded database check. Liveness stays on /health."""
    try:
        await asyncio.to_thread(db_client.ping)
    except Exception:
        logger.warning("Readiness check failed")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ready"}


@app.get("/n8n-ping", tags=["utility"])
async def n8n_ping():
    return {"reachable": True, "service": "devsignal-api"}


# ─────────────────────────────────────────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/auth/register", tags=["auth"], status_code=404)
@limiter.limit("5/hour")
async def register(request: Request, body: RegisterRequest):
    # Middleware already closes this path. The handler does not hash or insert.
    raise HTTPException(status_code=404, detail="Not found.")


@app.post("/auth/login", tags=["auth"])
@limiter.limit("10/minute")
async def login(request: Request, body: LoginRequest):
    try:
        user = await asyncio.to_thread(get_user_by_email, body.email)
        password_ok = False
        if user is not None:
            password_ok = await asyncio.to_thread(
                verify_password, body.password, user["hashed_password"]
            )
    except Exception as exc:
        raise database_http_error(exc) from exc
    if user is None or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive.",
        )
    token = create_access_token(user_id=user["id"], email=user["email"])
    return {
        "access_token": token,
        "token_type":   "bearer",
        "user": {"id": user["id"], "email": user["email"], "plan": user["plan"]},
    }


@app.get("/auth/me", tags=["auth"])
async def me(user: dict = Depends(require_user)):
    return {"id": user["id"], "email": user["email"], "plan": user["plan"]}


@app.post("/auth/api-keys", tags=["auth"], status_code=201)
@limiter.limit("5/hour")
async def create_api_key(
    request: Request,
    body: CreateAPIKeyRequest,
    user: dict = Depends(require_user),
):
    try:
        raw_key = await asyncio.to_thread(
            create_api_key_for_user, user["id"], body.name
        )
    except Exception as exc:
        raise database_http_error(exc) from exc
    return {
        "api_key": raw_key,
        "name":    body.name,
        "message": "Store this key securely. It will not be shown again.",
    }


@app.get("/auth/api-keys", tags=["auth"])
async def get_api_keys(user: dict = Depends(require_user)):
    try:
        return await asyncio.to_thread(list_api_keys_for_user, user["id"])
    except Exception as exc:
        raise database_http_error(exc) from exc


@app.delete("/auth/api-keys/{key_id}", tags=["auth"])
async def delete_api_key(key_id: UUID, user: dict = Depends(require_user)):
    try:
        revoked = await asyncio.to_thread(revoke_api_key, str(key_id), user["id"])
    except Exception as exc:
        raise database_http_error(exc) from exc
    if not revoked:
        raise HTTPException(status_code=404, detail="API key not found.")
    return {"revoked": True, "key_id": str(key_id)}


# ─────────────────────────────────────────────────────────────────────────────
# JOBS
# ─────────────────────────────────────────────────────────────────────────────

def _caller_id(request: Request) -> str | None:
    """The client's user id. The operator key has none."""
    caller = getattr(request.state, "user", None)
    return caller["id"] if isinstance(caller, dict) else None


@app.get("/jobs", tags=["jobs"])
@limiter.limit("30/minute")
async def get_jobs(
    request: Request,
    min_score:  int            = Query(default=0,  ge=0,  le=100),
    remote:     Optional[bool] = Query(default=None),
    visa:       Optional[bool] = Query(default=None),
    source:     Optional[str]  = Query(default=None),
    applied:    Optional[bool] = Query(default=None),
    days_fresh: int            = Query(default=30, ge=1,  le=365),
    page:       int            = Query(default=1,  ge=1),
    per_page:   int            = Query(default=25, ge=1,  le=50),
):
    try:
        filters: dict = {"min_score": min_score, "days_fresh": days_fresh}
        if remote  is not None: filters["is_remote"]       = "Yes" if remote else "No"
        if visa    is not None: filters["visa_sponsorship"] = visa
        if source  is not None: filters["source"]           = source
        if applied is not None: filters["applied"]          = applied
        filters["owner_id"] = _caller_id(request)

        offset = (page - 1) * per_page
        jobs_raw = await async_db.get_jobs_filtered(filters, limit=per_page + 1, offset=offset)
        total    = await async_db.count_jobs_filtered(filters)

        has_more  = len(jobs_raw) > per_page
        jobs_page = jobs_raw[:per_page]

        return {
            "jobs":     [serialize_job(j) for j in jobs_page],
            "total":    total,
            "page":     page,
            "per_page": per_page,
            "has_more": has_more,
        }
    except Exception as exc:
        raise database_http_error(exc) from exc


# ─────────────────────────────────────────────────────────────────────────────
# FIX: /jobs/outreach MUST be registered BEFORE /jobs/{job_id}.
#
# FastAPI matches routes top-to-bottom. If /{job_id} comes first,
# the literal path "/jobs/outreach" is captured with job_id="outreach",
# the DB tries int("outreach"), throws, and the client gets a 500.
# Moving this block above /{job_id} makes FastAPI prefer the exact
# literal match and never reach the path-parameter route.
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/jobs/outreach", tags=["jobs"])
@limiter.limit("20/minute")
async def get_outreach_batch(
    request: Request,
    ids: str = Query(
        ...,
        description="Comma-separated job IDs, for example 1,2,3",
    ),
):
    """
    Batch outreach fetch.

    Replaces N individual GET /jobs/{id}/outreach calls with one request.
    Returns a dict keyed by job_id string for easy iOS-side lookup.

    Limits:
    - Maximum 50 IDs per request (prevents accidental full-table scan)
    - Only returns jobs that exist and have outreach content
    """
    raw_ids = [i.strip() for i in ids.split(",") if i.strip()]
    if not raw_ids or len(raw_ids) > 50:
        raise HTTPException(
            status_code=422,
            detail="ids must be 1 to 50 comma-separated integers.",
        )
    try:
        job_ids = [int(i) for i in raw_ids]
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="ids must be 1 to 50 comma-separated integers.",
        )

    try:
        jobs = await async_db.get_jobs_by_ids(job_ids)
    except Exception as exc:
        raise database_http_error(exc) from exc

    response: dict[str, dict] = {}
    for job in jobs:
        payload = outreach_payload(job)
        if payload is not None:
            response[str(job["id"])] = payload
    return response


# ─────────────────────────────────────────────────────────────────────────────
# /jobs/{job_id}  — must come AFTER the literal /jobs/outreach route above
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/jobs/{job_id}", tags=["jobs"])
@limiter.limit("60/minute")
async def get_job(request: Request, job_id: int):
    try:
        job = await async_db.get_job_by_id(job_id, _caller_id(request))
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        return serialize_job(job)
    except HTTPException:
        raise
    except Exception as exc:
        raise database_http_error(exc) from exc


@app.get("/jobs/{job_id}/outreach", tags=["jobs"])
@limiter.limit("60/minute")
async def get_outreach(request: Request, job_id: int):
    try:
        job = await async_db.get_job_by_id(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        return outreach_response(job)
    except HTTPException:
        raise
    except Exception as exc:
        raise database_http_error(exc) from exc


# ─────────────────────────────────────────────────────────────────────────────
# APPLICATIONS
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/jobs/{job_id}/apply", tags=["applications"])
@limiter.limit("20/minute")
async def apply_to_job(
    request: Request,
    job_id: int,
    body: ApplyRequest,
    user: dict = Depends(require_client),
):
    try:
        job = await async_db.get_job_by_id(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        application = await async_db.upsert_application(
            job_id=job_id, stage=body.stage, user_id=user["id"]
        )
        await cache.delete(_stats_cache_key(user["id"]))
        return {
            "application_id": str(application.get("id")),
            "job_id":         str(job_id),
            "stage":          body.stage,
            "updated_at":     wire_timestamp(datetime.now(timezone.utc)),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise database_http_error(exc) from exc


def _serialize_application(app: dict) -> dict:
    return {
        "application_id": str(app.get("id")),
        "job_id":         app.get("job_id"),
        "company":        app.get("company"),
        "title":          app.get("title"),
        "score":          app.get("opportunity_score"),
        "source":         app.get("job_source"),
        "stage":          app.get("stage", "applied"),
        "applied_at":     wire_timestamp(app.get("applied_at")),
        "notes":          app.get("notes"),
        "updated_at":     wire_timestamp(app.get("updated_at")),
    }


@app.get("/applications", tags=["applications"])
async def get_applications(user: dict = Depends(require_client)):
    try:
        applications = await async_db.get_applications(user["id"])
        return [_serialize_application(app) for app in applications]
    except Exception as exc:
        raise database_http_error(exc) from exc


@app.patch("/applications/{application_id}", tags=["applications"])
@limiter.limit("30/minute")
async def update_application(
    request: Request,
    application_id: UUID,
    body: UpdateApplicationRequest,
    user: dict = Depends(require_client),
):
    try:
        updated = await async_db.update_application(
            application_id=str(application_id),
            stage=body.stage,
            notes=body.notes,
            user_id=user["id"],
        )
        if updated is None:
            raise HTTPException(
                status_code=404,
                detail=f"Application {application_id} not found",
            )
        await cache.delete(_stats_cache_key(user["id"]))
        return {
            "application_id": str(application_id),
            "stage":          updated.get("stage"),
            "notes":          updated.get("notes"),
            "updated_at":     wire_timestamp(updated.get("updated_at")),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise database_http_error(exc) from exc


# ─────────────────────────────────────────────────────────────────────────────
# STATS
# ─────────────────────────────────────────────────────────────────────────────

STATS_TTL = 300   # 5 minutes


def _stats_cache_key(user_id: str) -> str:
    return f"stats:user:{user_id}"


@app.get("/stats", tags=["analytics"])
@limiter.limit("30/minute")
async def get_stats(request: Request, user: dict = Depends(require_client)):
    """
    Returns aggregated pipeline statistics.

    Cache strategy:
    - Redis TTL: 5 minutes (matches iOS pull-to-refresh UX)
    - The caller's own tracker writes drop their entry
    - Falls back to live DB query if Redis is unavailable
    """
    cache_key = _stats_cache_key(user["id"])
    cached = await cache.get(cache_key)
    if cached is not None:
        return cached

    # ── Cache miss — query Postgres ───────────────────────────────────────
    try:
        stats = await async_db.get_dashboard_stats(user["id"])

        # FIX: psycopg2 returns ROUND(AVG(...)) as Python Decimal, which
        # FastAPI's JSON encoder serializes as a string "62.3" instead of
        # the number 62.3. Swift's Codable then fails with typeMismatch
        # (expected Double, found String). Casting to float/int here ensures
        # the JSON wire format always contains native JSON numbers.
        def safe_float(val, default: float = 0.0) -> float:
            try:
                return float(val) if val is not None else default
            except (TypeError, ValueError):
                return default

        def safe_int(val, default: int = 0) -> int:
            try:
                return int(val) if val is not None else default
            except (TypeError, ValueError):
                return default

        # Normalise score_distribution — each bucket's count must be int
        raw_dist = stats.get("score_distribution", [])
        score_distribution = [
            {
                "range": str(bucket.get("range", "")),
                "count": safe_int(bucket.get("count", 0)),
            }
            for bucket in raw_dist
        ]

        # Normalise top_sources — avg_score must be float, count must be int
        raw_sources = stats.get("top_sources", [])
        top_sources = [
            {
                "source":    str(src.get("source") or src.get("job_source", "")),
                "avg_score": safe_float(src.get("avg_score", 0.0)),
                "count":     safe_int(src.get("count", 0)),
            }
            for src in raw_sources
        ]

        response = {
            "total_jobs":         safe_int(stats.get("total_jobs", 0)),
            "avg_score":          safe_float(stats.get("avg_score", 0.0)),
            "jobs_above_70":      safe_int(stats.get("jobs_above_70", 0)),
            "applied_count":      safe_int(stats.get("applied_count", 0)),
            "reply_rate":         round(safe_float(stats.get("reply_rate", 0.0)), 2),
            "interview_count":    safe_int(stats.get("interview_count", 0)),
            "pipeline_last_run":  wire_timestamp(stats.get("pipeline_last_run")),
            "score_distribution": score_distribution,
            "top_sources":        top_sources,
        }

        await cache.set(cache_key, response, ttl=STATS_TTL)

        return response

    except Exception as exc:
        raise database_http_error(exc) from exc


# ─────────────────────────────────────────────────────────────────────────────
# DEVICES
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/devices", tags=["notifications"])
@limiter.limit("10/hour")
async def register_device(request: Request, body: DeviceRegistrationRequest):
    # Middleware already closes this path. The handler does not write a token.
    raise HTTPException(status_code=404, detail="Not found.")


# ─────────────────────────────────────────────────────────────────────────────
# PIPELINE
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/run-pipeline", tags=["pipeline"])
@limiter.limit("3/minute")
async def run_pipeline(request: Request, _: None = Depends(require_operator)):
    """Operator boundary only. This service does not start a run."""
    raise HTTPException(
        status_code=410,
        detail="Pipeline execution is not available on this service.",
    )


@app.get("/pipeline/status/{job_id}", tags=["pipeline"])
async def pipeline_status(job_id: str, _: None = Depends(require_operator)):
    """Sanitized run status from PostgreSQL. Unknown ids are not_found."""
    row = await asyncio.to_thread(pipeline_store.read_status, job_id)
    if row is None:
        return {"job_id": job_id, "status": "not_found"}
    return {"job_id": job_id, "status": row["status"], "result": row["result"]}