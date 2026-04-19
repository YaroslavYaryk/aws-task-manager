"""
Auth endpoints.

- POST /register — create a new account
- POST /login    — OAuth2 password flow; returns access + refresh tokens
                   Refresh token JTI is stored in Redis to enable revocation.
- POST /refresh  — exchange a refresh token for a new pair (token rotation)
                   Old JTI is deleted from Redis, new JTI is stored atomically.
- POST /logout   — revoke the refresh token by deleting its JTI from Redis
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from jose import JWTError
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_db
from app.core.security import create_access_token, create_refresh_token, decode_token
from app.schemas.token import RefreshRequest, Token
from app.schemas.user import UserCreate, UserRead
from app.services import redis_client

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(user_in: UserCreate, db: AsyncSession = Depends(get_db)):
    if await crud.user.get_by_email(db, email=user_in.email):
        raise HTTPException(status_code=400, detail="Email already registered")
    if await crud.user.get_by_username(db, username=user_in.username):
        raise HTTPException(status_code=400, detail="Username already taken")
    return await crud.user.create(db, obj_in=user_in)


@router.post("/login", response_model=Token)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    """
    OAuth2 password flow — expects form fields `username` and `password`.
    We treat `username` as the email here.
    """
    user = await crud.user.authenticate(db, email=form_data.username, password=form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")

    jti = str(uuid.uuid4())
    await redis_client.store_refresh_jti(jti, str(user.id))

    return Token(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id, jti=jti),
    )


@router.post("/refresh", response_model=Token)
async def refresh_token(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid refresh token",
    )
    try:
        payload = decode_token(body.refresh_token)
        if payload.get("type") != "refresh":
            raise credentials_exc
        user_id: str | None = payload.get("sub")
        old_jti: str | None = payload.get("jti")
    except JWTError:
        raise credentials_exc

    if not user_id or not old_jti:
        raise credentials_exc

    user = await crud.user.get(db, id=user_id)
    if not user or not user.is_active:
        raise credentials_exc

    new_jti = str(uuid.uuid4())
    rotated = await redis_client.rotate_refresh_jti(old_jti, new_jti, user_id)
    if not rotated:
        raise credentials_exc

    return Token(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id, jti=new_jti),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(body: RefreshRequest):
    """
    Revoke a refresh token by deleting its JTI from Redis.
    The token cannot be used for future refreshes after this call.
    Access tokens remain valid until they expire (30 min) — this is acceptable
    for stateless JWTs; use short expiry to limit the window.
    """
    try:
        payload = decode_token(body.refresh_token)
        jti = payload.get("jti")
        if jti:
            await redis_client.revoke_refresh_jti(jti)
    except JWTError:
        pass  # invalid token — nothing to revoke, treat as successful logout
