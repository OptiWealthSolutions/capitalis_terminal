"""
JWT authentication handler.
Stateless access tokens (short TTL) + refresh token pattern (long TTL).
All secrets read from environment — never hardcoded.
"""

import os
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from passlib.context import CryptContext

logger = logging.getLogger(__name__)

SECRET_KEY: str = os.environ.get("JWT_SECRET_KEY", "")
if not SECRET_KEY:
    raise RuntimeError(
        "JWT_SECRET_KEY environment variable is not set. "
        "Generate one with: python -c \"import secrets; print(secrets.token_hex(64))\""
    )

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.environ.get("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer(auto_error=True)


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def _create_token(data: dict, expire_delta: timedelta) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + expire_delta
    payload["iat"] = datetime.now(timezone.utc)
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def create_access_token(user_id: str, email: str) -> str:
    return _create_token(
        {"sub": user_id, "email": email, "type": "access"},
        timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def create_refresh_token(user_id: str) -> str:
    return _create_token(
        {"sub": user_id, "type": "refresh"},
        timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
    )


def decode_token(token: str) -> dict:
    """Raises HTTPException on invalid or expired tokens."""
    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token invalid or expired.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != "access":
            raise credentials_exc
        return payload
    except JWTError as exc:
        logger.warning("JWT decode failure: %s", exc)
        raise credentials_exc


# ---------------------------------------------------------------------------
# Local development bypass
# Active only when ENV == "development" AND AUTH_DEV_BYPASS == "1".
# Read per call so a misconfigured process can never fall back to it silently.
# ---------------------------------------------------------------------------
DEV_USER_ID = os.environ.get("AUTH_DEV_USER_ID", "2ca9b1c3-2d79-493f-af42-9b920f8f3454")
DEV_USER_EMAIL = os.environ.get("AUTH_DEV_USER_EMAIL", "admin@capitalis.io")
# Owner ids used by older local builds; merged into listings only under the bypass.
_DEV_LEGACY_USER_IDS = ("local-admin",)

_dev_bypass_warned = False


def dev_bypass_enabled() -> bool:
    global _dev_bypass_warned
    enabled = os.environ.get("ENV") == "development" and os.environ.get("AUTH_DEV_BYPASS") == "1"
    if enabled and not _dev_bypass_warned:
        logger.warning("AUTH_DEV_BYPASS active: unauthenticated requests act as %s.", DEV_USER_ID)
        _dev_bypass_warned = True
    return enabled


def _dev_user() -> dict:
    return {"sub": DEV_USER_ID, "email": DEV_USER_EMAIL, "type": "access", "dev_bypass": True}


def owner_ids(user: dict) -> list[str]:
    """User ids whose rows the caller may read. Strictly [sub] outside the dev bypass."""
    if dev_bypass_enabled():
        return list(dict.fromkeys([user["sub"], DEV_USER_ID, *_DEV_LEGACY_USER_IDS]))
    return [user["sub"]]


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(
        HTTPBearer(auto_error=False)
    ),
) -> dict:
    """FastAPI dependency — injects decoded token payload into route handlers. 401 on missing/invalid token."""
    if credentials and credentials.credentials:
        try:
            return decode_token(credentials.credentials)
        except HTTPException:
            if not dev_bypass_enabled():
                raise
    if dev_bypass_enabled():
        return _dev_user()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(
        HTTPBearer(auto_error=False)
    ),
) -> Optional[dict]:
    """Same as get_current_user but returns None instead of raising for public routes."""
    if credentials and credentials.credentials:
        try:
            return decode_token(credentials.credentials)
        except HTTPException:
            pass
    return _dev_user() if dev_bypass_enabled() else None
