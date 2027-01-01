"""Auth per plan/architecture.md §5: session cookies for the dashboard,
API keys for SDK ingest/feedback. project_id is always derived from the
resolved credential, never from a request body."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime
from typing import NamedTuple

from fastapi import Depends, HTTPException, Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_session
from .models import ApiKey, Project, User

SESSION_COOKIE = "anvil_session"

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _pwd.verify(password, password_hash)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt="anvil-session")


def set_session_cookie(response: Response, user_id: uuid.UUID) -> None:
    token = _serializer().dumps(str(user_id))
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_max_age_s,
        httponly=True,
        samesite="lax",
        # Derived from `web_origin` unless set explicitly. Without it a TLS
        # deployment hands out a cookie a downgrade attack can read in cleartext,
        # and with it hardcoded on, localhost logins silently fail to persist.
        secure=settings.cookie_secure,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE)


async def current_user(
    request: Request, session: AsyncSession = Depends(get_session)
) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Login required"})
    try:
        user_id = _serializer().loads(token, max_age=get_settings().session_max_age_s)
    except BadSignature as exc:
        raise HTTPException(
            401, detail={"code": "unauthenticated", "message": "Invalid session"}
        ) from exc
    user = await session.get(User, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Unknown user"})

    # Backstop against runaway dashboard polling; fails open (ADR-0007).
    await enforce_session_read_limit(request, str(user.id))
    return user


async def enforce_session_read_limit(request: Request, user_id: str) -> None:
    """Counts GET/HEAD reads only; writes are already rate-limited."""
    if request.method not in ("GET", "HEAD"):
        return

    settings = get_settings()
    if settings.session_read_limit_pm <= 0:
        return

    # Imported here rather than at module scope: `services.rate_limit` imports
    # from `metrics`, and auth is imported by nearly everything.
    from .redis_client import get_redis
    from .services.rate_limit import enforce_rate_limit

    await enforce_rate_limit(
        get_redis(), "session:reads", user_id, settings.session_read_limit_pm
    )


def generate_api_key() -> tuple[str, str, str]:
    """Returns (full_key, key_prefix, key_hash). Full key is shown exactly once."""
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(24)
    full = f"ak_{prefix}_{secret}"
    return full, f"ak_{prefix}", hashlib.sha256(full.encode()).hexdigest()


class ApiKeyContext(NamedTuple):
    """The resolved credential. Ingest needs the key itself (per-key rate
    limits are the noisy-neighbor guard — one project can hold several keys)
    as well as the project it grants access to."""

    api_key: ApiKey
    project: Project


async def _resolve_api_key(request: Request, session: AsyncSession) -> ApiKeyContext:
    """Looks the key up and checks it is live. Says nothing about scope: every caller
    must follow it with `_require_scope`."""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer ak_"):
        raise HTTPException(401, detail={"code": "invalid_api_key", "message": "API key required"})
    key_hash = hashlib.sha256(header[7:].strip().encode()).hexdigest()
    row = await session.execute(
        select(ApiKey, Project)
        .join(Project, Project.id == ApiKey.project_id)
        .where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    )
    pair = row.first()
    if pair is None:
        raise HTTPException(401, detail={"code": "invalid_api_key", "message": "Unknown or revoked key"})
    context = ApiKeyContext(api_key=pair[0], project=pair[1])
    expires_at = context.api_key.expires_at
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise HTTPException(
            401, detail={"code": "expired_api_key", "message": "This API key has expired"}
        )
    return context


def _require_scope(context: ApiKeyContext, *allowed: str) -> ApiKeyContext:
    """`full` always passes. Runs before any project lookup, so the 403 is the same
    whether or not the project exists."""
    if context.api_key.scope not in ("full", *allowed):
        raise HTTPException(
            403,
            detail={
                "code": "insufficient_scope",
                "message": f"A key with '{context.api_key.scope}' scope can't make this request",
            },
        )
    return context


async def current_api_key_context(
    request: Request, session: AsyncSession = Depends(get_session)
) -> ApiKeyContext:
    """`full` keys only, so a new route is closed to restricted keys by default."""
    return _require_scope(await _resolve_api_key(request, session))


async def current_ingest_key_context(
    request: Request, session: AsyncSession = Depends(get_session)
) -> ApiKeyContext:
    """`ingest` or `full` keys, for the routes the SDKs send to."""
    return _require_scope(await _resolve_api_key(request, session), "ingest")


async def current_project_from_api_key(
    context: ApiKeyContext = Depends(current_api_key_context),
) -> Project:
    return context.project


class Caller(NamedTuple):
    """Resolved caller credential (ADR-0021).

    Exactly one field is set; `project` confines API-key callers to that project.
    """

    user: User | None = None
    project: Project | None = None


async def _resolve_caller(
    request: Request, session: AsyncSession, *allowed_scopes: str
) -> Caller:
    """Resolves a session cookie or an `Authorization: Bearer ak_…` key.

    The API key is checked first: a CI job that sends one should never be
    silently downgraded to a stale browser cookie that happens to be present.
    """
    if request.headers.get("authorization", "").lower().startswith("bearer ak_"):
        context = _require_scope(await _resolve_api_key(request, session), *allowed_scopes)
        return Caller(project=context.project)
    return Caller(user=await current_user(request, session))


async def current_caller(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Caller:
    """A session, a `full` key, or a `read` key on GET and HEAD."""
    allowed = ("read",) if request.method in ("GET", "HEAD") else ()
    return await _resolve_caller(request, session, *allowed)


async def current_full_access_caller(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Caller:
    """A session or a `full` key, for reads that return something a `read` key must not see."""
    return await _resolve_caller(request, session)
