import asyncio
import hmac
import json
import logging
import sys
import os

import psycopg2
from psycopg2 import errors as pg_errors
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import CLOSED_PATHS, PIPELINE_API_KEY, PUBLIC_PATHS
from storage.db_client import PoolTimeout

logger = logging.getLogger(__name__)


class APIKeyMiddleware(BaseHTTPMiddleware):

    async def dispatch(self, request: Request, call_next):
        if request.url.path in CLOSED_PATHS:
            return _not_found()

        # PUBLIC_PATHS is a frozenset defined in settings.py.
        # In development it includes /docs, /openapi.json, /redoc.
        # In production those paths are absent so this branch is never taken
        # for them (and FastAPI itself won't even register those routes).
        if request.url.path in PUBLIC_PATHS:
            request.state.user = None
            request.state.role = None
            return await call_next(request)

        x_api_key   = request.headers.get("X-API-Key", "")
        auth_header = request.headers.get("Authorization", "")

        if x_api_key:
            if hmac.compare_digest(
                x_api_key.encode("utf-8"),
                PIPELINE_API_KEY.encode("utf-8"),
            ):
                request.state.user = None
                request.state.role = "operator"
                return await call_next(request)

            # Per-user ds_ key — look up in the database
            if x_api_key.startswith("ds_"):
                try:
                    user = await asyncio.to_thread(_lookup_user_api_key, x_api_key)
                except Exception as exc:
                    if _unavailable_error(exc):
                        return _unavailable()
                    raise
                if user is not None:
                    request.state.user = user
                    request.state.role = "client"
                    return await call_next(request)

            # Key provided but matched nothing — reject immediately.
            # We do NOT fall through to the JWT branch so that a wrong key
            # always returns 401 rather than silently trying other methods.
            return _unauthorized("Invalid API key.")

        if auth_header.startswith("Bearer "):
            token = auth_header[len("Bearer "):]
            try:
                user = await asyncio.to_thread(_verify_jwt, token)
            except Exception as exc:
                if _unavailable_error(exc):
                    return _unavailable()
                raise
            if user is not None:
                request.state.user = user
                request.state.role = "client"
                return await call_next(request)
            return _unauthorized("Invalid or expired token.")

        return _unauthorized(
            "Authentication required. "
            "Pass X-API-Key header or Authorization: Bearer <token>."
        )


def _unavailable_error(exc: Exception) -> bool:
    return isinstance(exc, (PoolTimeout, psycopg2.OperationalError, pg_errors.QueryCanceled))


def _unavailable() -> Response:
    logger.warning("Authentication could not reach the database")
    return Response(
        content=json.dumps({"detail": "Database unavailable."}),
        status_code=503,
        media_type="application/json",
    )


def _not_found() -> Response:
    return Response(
        content=json.dumps({"detail": "Not found."}),
        status_code=404,
        media_type="application/json",
    )


def _unauthorized(detail: str) -> Response:
    body = json.dumps({"detail": detail})
    return Response(
        content=body,
        status_code=401,
        media_type="application/json",
        headers={"WWW-Authenticate": 'Bearer realm="DevSignal"'},
    )


def _lookup_user_api_key(raw_key: str):
    """
    Looks up a per-user API key in the database.
    Returns a user dict on success, None when the key is unknown.
    Imported lazily to avoid a circular-import at module load time.
    Database failures propagate so the caller can return 503.
    """
    from api.auth import lookup_api_key
    return lookup_api_key(raw_key)


def _verify_jwt(token: str):
    """
    Validates a JWT and returns the user dict.
    Returns None when the token or the account is invalid.
    Database failures propagate.
    """
    from fastapi import HTTPException
    from api.auth import decode_access_token, get_user_by_id
    try:
        payload = decode_access_token(token)
    except HTTPException:
        return None
    try:
        return get_user_by_id(payload["sub"])
    except psycopg2.DataError:
        return None
