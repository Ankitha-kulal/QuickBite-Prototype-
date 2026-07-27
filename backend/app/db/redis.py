"""Redis: sessions, rate limits and the per-conversation turn lock."""

import secrets
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from redis.asyncio import Redis
from redis.exceptions import WatchError

from app.config import get_settings


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


RedisDep = Annotated[Redis, Depends(get_redis)]


async def retry_after(redis: Redis, key: str, limit: int, window_seconds: int) -> int | None:
    """Count one attempt. Seconds to wait if that is over `limit` per window, else None."""
    async with redis.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        pipe.ttl(key)
        count, _, ttl = await pipe.execute()
    return max(ttl, 1) if count > limit else None


async def acquire_lock(redis: Redis, key: str, ttl_seconds: int) -> str | None:
    """A token if the lock was free, else None. The TTL frees a lock left by a crash."""
    token = secrets.token_hex(16)
    return token if await redis.set(key, token, nx=True, ex=ttl_seconds) else None


async def release_lock(redis: Redis, key: str, token: str) -> None:
    """Delete the lock only if it is still ours."""
    async with redis.pipeline() as pipe:
        try:
            await pipe.watch(key)
            if await pipe.get(key) != token:
                return
            pipe.multi()
            pipe.delete(key)
            await pipe.execute()
        except WatchError:
            return  # it expired and someone else took it
