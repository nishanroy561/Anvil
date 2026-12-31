import ipaddress
import logging
import re
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import (
    clear_session_cookie,
    current_user,
    hash_password,
    set_session_cookie,
    verify_password,
)
from ..config import get_settings
from ..db import get_session
from ..models import Organization, Project, User
from ..redis_client import get_redis
from ..schemas.auth import LoginRequest, SignupRequest, UserOut
from ..services.rate_limit import enforce_rate_limit

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/auth", tags=["auth"])

# Generic message on every auth failure: no user enumeration.
_INVALID = HTTPException(401, detail={"code": "invalid_credentials", "message": "Invalid email or password"})


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    return hash_password("anvil-timing-equalization-dummy")


_PRIVATE_PEER_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_private_peer(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return any(addr in net for net in _PRIVATE_PEER_NETS)
    except ValueError:
        return False


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


async def _limit_auth(request: Request, email: str) -> None:
    """Per-IP and per-email auth rate limits.

    Skips per-IP limiting (with a warning) if X-Forwarded-For was not applied
    by uvicorn (FORWARDED_ALLOW_IPS), rather than bucketing all users under the
    proxy IP. Never trusts the header directly to prevent IP spoofing.
    """
    settings = get_settings()
    redis = get_redis()
    ip = request.client.host if request.client else "unknown"

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded and forwarded.split(",")[0].strip() != ip and _is_private_peer(ip):
        log.warning(
            "X-Forwarded-For is present but uvicorn did not apply it (peer=%s). "
            "Set FORWARDED_ALLOW_IPS to your proxy's address, or the per-IP login "
            "limit will meter every user into one bucket. Skipping it for now.",
            ip,
        )
    else:
        await enforce_rate_limit(redis, "auth:ip", ip, settings.auth_ip_limit_pm)

    await enforce_rate_limit(redis, "auth:email", email.lower(), settings.auth_email_limit_pm)


@router.post("/signup", response_model=UserOut, status_code=201)
async def signup(
    body: SignupRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    await _limit_auth(request, body.email)
    existing = await session.execute(select(User).where(User.email == body.email.lower()))
    if existing.scalar_one_or_none() is not None:
        # Same shape as any validation failure; don't confirm the address exists.
        raise HTTPException(400, detail={"code": "signup_failed", "message": "Could not create account"})

    org = Organization(name=body.org_name)
    session.add(org)
    await session.flush()
    user = User(org_id=org.id, email=body.email.lower(), password_hash=hash_password(body.password))
    session.add(user)
    session.add(Project(org_id=org.id, name="Default", slug="default"))
    await session.commit()
    set_session_cookie(response, user.id)
    return user


@router.post("/login", response_model=UserOut)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    await _limit_auth(request, body.email)
    row = await session.execute(select(User).where(User.email == body.email.lower()))
    user = row.scalar_one_or_none()
    target_hash = user.password_hash if user is not None else _dummy_password_hash()
    password_ok = verify_password(body.password, target_hash)
    if user is None or not password_ok:
        raise _INVALID
    set_session_cookie(response, user.id)
    return user


@router.post("/logout", status_code=204)
async def logout(response: Response):
    clear_session_cookie(response)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(current_user)):
    return user
