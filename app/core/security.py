"""
JWT utilities and password hashing.

Key concepts demonstrated here:
- Access tokens: short-lived (minutes), carry the user's identity.
- Refresh tokens: long-lived (days), used only to obtain new access tokens.
- Passwords are never stored in plain text — bcrypt hashes them with a salt.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings

# CryptContext selects the hashing algorithm.
# deprecated="auto" means older hashes are transparently upgraded on verify.
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def _create_token(subject: Any, token_type: str, expires_delta: timedelta, jti: str | None = None) -> str:
    expire = datetime.now(timezone.utc) + expires_delta
    payload: dict[str, Any] = {
        "sub": str(subject),   # subject — conventionally the user id
        "type": token_type,    # "access" or "refresh" — guards against token misuse
        "exp": expire,
    }
    if jti is not None:
        payload["jti"] = jti   # JWT ID — used to revoke refresh tokens via Redis
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_access_token(user_id: Any) -> str:
    return _create_token(
        subject=user_id,
        token_type="access",
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def create_refresh_token(user_id: Any, jti: str) -> str:
    return _create_token(
        subject=user_id,
        token_type="refresh",
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        jti=jti,
    )


def decode_token(token: str) -> dict:
    """Decode and verify a JWT.  Raises JWTError on any failure."""
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
