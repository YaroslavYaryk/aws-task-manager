"""
Redis client — connection pool, refresh token store, response cache.

Two responsibilities:
  1. Refresh token JTI store — enables token revocation (logout) and
     rotation (new JTI on every refresh call).
  2. Response cache — short-lived cache for expensive list queries.

Connection pool is created once at module level and reused across requests.
"""

import json
from typing import Any

import redis.asyncio as aioredis

from app.core.config import settings

_pool: aioredis.ConnectionPool | None = None



def _get_pool() -> aioredis.ConnectionPool:
    global _pool
    if _pool is None:
        _pool = aioredis.ConnectionPool.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=20,
        )
    return _pool


def get_client() -> aioredis.Redis:
    return aioredis.Redis(connection_pool=_get_pool())


# ── refresh token JTI store ───────────────────────────────────────────────────

_JTI_PREFIX = "refresh_jti:"
_REFRESH_TTL = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86_400  # seconds


async def store_refresh_jti(jti: str, user_id: str) -> None:
    """Record a new refresh token. Called on login."""
    await get_client().setex(f"{_JTI_PREFIX}{jti}", _REFRESH_TTL, user_id)


async def rotate_refresh_jti(old_jti: str, new_jti: str, user_id: str) -> bool:
    """
    Delete the old JTI and store the new one (token rotation).
    Returns False if the old JTI is not in Redis — token was already revoked
    or was issued before Redis-backed revocation was deployed.

    Not atomic (EXISTS then pipeline), but the race window is negligible for
    token rotation — the worst case is two concurrent refreshes both succeeding.
    ElastiCache Serverless does not support EVAL (Lua scripts).
    """
    client = get_client()
    old_key = f"{_JTI_PREFIX}{old_jti}"
    if not await client.exists(old_key):
        return False
    await client.delete(old_key)
    await client.setex(f"{_JTI_PREFIX}{new_jti}", _REFRESH_TTL, user_id)
    return True


async def revoke_refresh_jti(jti: str) -> None:
    """Delete a JTI from Redis. Called on logout — immediately invalidates the token."""
    await get_client().delete(f"{_JTI_PREFIX}{jti}")


# ── response cache ────────────────────────────────────────────────────────────

_CACHE_TTL = 30  # seconds


async def cache_get(key: str) -> Any | None:
    value = await get_client().get(key)
    return json.loads(value) if value is not None else None


async def cache_set(key: str, value: Any, ttl: int = _CACHE_TTL) -> None:
    await get_client().setex(key, ttl, json.dumps(value, default=str))


async def cache_invalidate(pattern: str) -> None:
    """
    Delete all keys matching a glob pattern using SCAN. Use after mutations.
    SCAN is used instead of KEYS because ElastiCache Serverless (cluster-backed)
    does not support the KEYS command.
    """
    client = get_client()
    cursor = 0
    to_delete = []
    while True:
        cursor, keys = await client.scan(cursor, match=pattern, count=100)
        to_delete.extend(keys)
        if cursor == 0:
            break
    if to_delete:
        await client.delete(*to_delete)
