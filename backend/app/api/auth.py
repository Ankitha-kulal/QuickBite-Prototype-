"""Demo login and bearer sessions stored in Redis."""

import hashlib
import json
import secrets
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.errors import ApiError, too_many_requests
from app.config import IST, Settings, get_settings
from app.db.redis import RedisDep, retry_after
from app.db.session import SessionDep
from app.models.chat import CustomerLogin, ReviewerLogin, SessionResponse
from app.models.tables import Customer

router = APIRouter(prefix="/ai/v1", tags=["session"])
_bearer = HTTPBearer(auto_error=False)

SettingsDep = Annotated[Settings, Depends(get_settings)]


def _key(token: str) -> str:
    # Only a hash is stored, so reading Redis does not yield usable tokens.
    return f"session:{hashlib.sha256(token.encode()).hexdigest()}"


@router.post("/session")
async def create_session(
    body: CustomerLogin | ReviewerLogin,
    request: Request,
    redis: RedisDep,
    session: SessionDep,
    settings: SettingsDep,
) -> SessionResponse:
    """Local demo login, not real authentication."""
    client = request.client.host if request.client else "unknown"
    if wait := await retry_after(redis, f"rate:login:{client}", settings.login_rate_limit, 60):
        raise too_many_requests(wait)
    if isinstance(body, ReviewerLogin):
        expected = settings.reviewer_password.get_secret_value().encode()
        given = body.password.get_secret_value().encode()
        if not expected or not secrets.compare_digest(given, expected):
            raise ApiError(401, "Login failed")
        identity = {"role": "reviewer"}
    else:
        if await session.get(Customer, body.customer_id) is None:
            raise ApiError(401, "Login failed")
        identity = {"role": "customer", "customer_id": body.customer_id}

    token = secrets.token_urlsafe(32)
    ttl = settings.session_ttl_seconds
    await redis.set(_key(token), json.dumps(identity), ex=ttl)
    return SessionResponse(
        token=token,
        role=identity["role"],
        expires_at=datetime.now(IST) + timedelta(seconds=ttl),
    )


async def current_customer(
    redis: RedisDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    """The customer_id of the session: the only source of customer identity."""
    stored = await redis.get(_key(credentials.credentials)) if credentials else None
    if stored is None:
        raise ApiError(401, "Missing or expired token")
    identity = json.loads(stored)
    if identity["role"] != "customer":
        raise ApiError(403, "This needs a customer session")
    return identity["customer_id"]


CurrentCustomer = Annotated[str, Depends(current_customer)]


async def current_reviewer(
    redis: RedisDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    stored = await redis.get(_key(credentials.credentials)) if credentials else None
    if stored is None:
        raise ApiError(401, "Missing or expired token")
    if json.loads(stored)["role"] != "reviewer":
        raise ApiError(403, "This needs a reviewer session")
