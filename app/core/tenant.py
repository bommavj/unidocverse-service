"""
Tenant context management.

How it works:
  1. TenantMiddleware reads tenant_id from the JWT (or header in dev mode)
  2. Stores it in a Python contextvars.ContextVar — safe for async, no thread leakage
  3. get_db_with_tenant() yields a DB session with SET LOCAL app.current_tenant_id
     so PostgreSQL RLS policies fire automatically
  4. get_current_tenant_id() lets any layer read the current tenant without passing it around

Default tenant UUID (for local dev / migration):
  00000000-0000-0000-0000-000000000001
"""
import logging
import os
from contextvars import ContextVar
from typing import Optional
from uuid import UUID

from fastapi import Request
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"

# Per-request context variable — safe across async boundaries
_current_tenant_id: ContextVar[str] = ContextVar(
    "current_tenant_id", default=DEFAULT_TENANT_ID
)


_NO_TENANT = "00000000-0000-0000-0000-00000000ffff"     # matches no tenant — unknown users see nothing
_user_tenants: dict = {}


def _tenant_of_user(sub) -> Optional[str]:
    # users.id is a UUID on fresh installs and an integer on older ones
    if sub is None:
        return None
    uid = str(sub)
    if uid not in _user_tenants:
        from app.core.database import SessionLocal
        from sqlalchemy import text as _text
        db = SessionLocal()
        try:
            t = db.execute(_text("SELECT tenant_id FROM users WHERE id = :i"), {"i": uid}).scalar()
            _user_tenants[uid] = str(t) if t else None
        finally:
            db.close()
    return _user_tenants[uid]


# Organisation the database scopes rows to (Postgres RLS via app.current_tenant_id, see V73).
# None = unscoped: background jobs and unauthenticated requests, which filter by themselves.
_db_tenant_id: ContextVar[Optional[str]] = ContextVar("db_tenant_id", default=None)


def get_db_tenant_id() -> Optional[str]:
    return _db_tenant_id.get()


def get_current_tenant_id() -> str:
    """Return the tenant_id for the current request. Falls back to default tenant."""
    return _current_tenant_id.get()


def set_current_tenant_id(tenant_id: str, scope_db: bool = False) -> None:
    """Set the tenant_id for the current request context; with scope_db the database also
    hides other organisations' rows from every query made in this context. Only the request
    middleware scopes the database: background loops set this per item and never reset it, so a
    reused worker thread would otherwise stay scoped to the last organisation it handled."""
    _current_tenant_id.set(tenant_id)
    _db_tenant_id.set(str(tenant_id) if scope_db and tenant_id else None)


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Extracts tenant_id from the request and stores it in context.

    Resolution order:
      1. X-Tenant-ID header — only with UDV_ALLOW_TENANT_HEADER=1 (local testing)
      2. JWT claim 'tenant_id'  (production — decode from Authorization header)
      3. Default tenant         (local dev fallback)
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):
        tenant_id = DEFAULT_TENANT_ID
        identified = False

        # The signed-in user's token decides the tenant. A client-supplied X-Tenant-ID header used to
        # win over it, letting any logged-in user read another tenant's data — it's now honoured only
        # when UDV_ALLOW_TENANT_HEADER=1 is set (local service-to-service testing).
        header_tid = request.headers.get("X-Tenant-ID")
        if header_tid and os.getenv("UDV_ALLOW_TENANT_HEADER") == "1":
            tenant_id = header_tid
            identified = True

        # JWT claim — read without verifying here; protected routes verify the token itself
        # (get_current_user), so on any route that returns tenant data the claim is trusted.
        else:
            auth = request.headers.get("Authorization", "")
            # EventSource (research stream) can't send headers; it passes ?jwt=.
            # Without this the stream ran every user's question as the default tenant.
            if not auth and request.query_params.get("jwt"):
                auth = "Bearer " + request.query_params["jwt"]
            from app.core import api_tokens
            if auth.startswith("Bearer ") and api_tokens.is_api_token(auth[7:].strip()):
                row = api_tokens.resolve(auth[7:].strip())
                tenant_id = str(row.tenant_id) if row else _NO_TENANT
                identified = True
                # MCP always POSTs; a read-only token stays read-only because the tools forward it to the API.
                if (row and row.scope == "read" and request.method not in api_tokens.SAFE_METHODS
                        and not request.url.path.startswith("/mcp")):
                    from starlette.responses import JSONResponse
                    return JSONResponse({"detail": "This API token is read-only"}, status_code=403)
            elif auth.startswith("Bearer "):
                try:
                    import base64, json as _json
                    token = auth.split(" ", 1)[1]
                    payload_b64 = token.split(".")[1]
                    # Pad base64
                    payload_b64 += "=" * (-len(payload_b64) % 4)
                    payload = _json.loads(base64.urlsafe_b64decode(payload_b64))
                    jwt_tid = payload.get("tenant_id") or payload.get("tid")
                    if not jwt_tid and payload.get("sub"):
                        # Tokens issued before tenant_id was added: use the user's own tenant, never the default
                        jwt_tid = _tenant_of_user(payload["sub"]) or _NO_TENANT
                    if jwt_tid:
                        tenant_id = jwt_tid
                        identified = True
                except Exception:
                    pass  # fall through to default

        # Requests that carry a token are scoped by the database too; the rest (login, public links)
        # stay unscoped and their handlers look rows up by their own token.
        set_current_tenant_id(tenant_id, scope_db=identified)
        response = await call_next(request)
        return response


def apply_tenant_to_db(db: Session, tenant_id: Optional[str] = None) -> None:
    """
    Set the PostgreSQL session variable so RLS policies fire.
    Call this after acquiring a DB session.
    """
    tid = tenant_id or get_current_tenant_id()
    try:
        db.execute(__import__("sqlalchemy").text(
            f"SET LOCAL app.current_tenant_id = '{tid}'"
        ))
    except Exception as e:
        logger.warning(f"[Tenant] Could not set app.current_tenant_id: {e}")


def get_tenant_filter(alias: str = "") -> str:
    """
    Return a SQL fragment for filtering by tenant_id.
    Usage: f"WHERE {get_tenant_filter('d')} AND ..."
    """
    prefix = f"{alias}." if alias else ""
    tid = get_current_tenant_id()
    return f"{prefix}tenant_id = '{tid}'"
