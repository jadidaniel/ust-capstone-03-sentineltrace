"""Per-user rate limiter backed by Redis (PRD NFR-05, abuse control on drafting and onboarding).

Algorithm: fixed window. Each (route, user) key holds a counter that expires ``window_s``
seconds after the first request of the window. The first request runs
``SET key 0 NX EX window`` and ``INCR key`` inside one MULTI/EXEC transaction, so the
expiry is set atomically with the counter. A separate ``INCR`` followed by ``EXPIRE`` could
leave a key without a TTL if the process dies between the two commands, and that user
would then be limited forever. Fixed window was chosen over a sliding log (sorted set) because
it costs one key and two round trips per request, and its Retry-After is simply the key's
remaining TTL. Its known trade-off is a burst of up to 2 x ``limit`` across a window boundary.
A Lua script was not used: MULTI with one key needs no script, and Lua behaviour under
fakeredis and Redis Cluster is not verified in this branch.

Fail closed: if the store cannot be reached, ``RateLimiter.allow`` raises
``RateLimiterUnavailableError`` and the dependency answers 503. A request is never admitted
because the counter could not be read.

Keys are built from the route name and the user ID only. The request body is never read.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from fastapi import HTTPException, Request
from redis import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)

KEY_PREFIX: Final[str] = "rl:v1"
DEFAULT_WINDOW_S: Final[int] = 60  # RATE_LIMIT_PER_USER_MIN is a per-minute limit
_ROUTE_SHAPE: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_USER_SHAPE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_SOCKET_TIMEOUT_S: Final[float] = 1.0  # short, so a dead Redis refuses quickly


class RateLimiterUnavailableError(RuntimeError):
    """The Redis store could not be reached. The caller must refuse the request."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int  # whole seconds until the window resets; 0 when allowed


def rate_limit_key(route_name: str, user_id: str) -> str:
    """Build ``rl:v1:<route>:<user>``. Raises ValueError on a value outside the identifier shape."""
    if not _ROUTE_SHAPE.fullmatch(route_name):
        raise ValueError("route_name must be a lowercase identifier")
    if not _USER_SHAPE.fullmatch(user_id):
        raise ValueError("user_id must be a plain identifier")
    return f"{KEY_PREFIX}:{route_name}:{user_id}"


def build_redis_client(url: str) -> Redis:
    """Create a Redis client with short timeouts. ``url`` may carry credentials: do not log it."""
    return Redis.from_url(
        url,
        socket_connect_timeout=_SOCKET_TIMEOUT_S,
        socket_timeout=_SOCKET_TIMEOUT_S,
        decode_responses=True,
    )


class RateLimiter:
    def __init__(self, client: Redis) -> None:
        self._redis = client

    def allow(self, key: str, limit: int, window_s: int) -> RateLimitDecision:
        """Count one request against ``key``. Allows up to ``limit`` requests per window."""
        if limit < 1 or window_s < 1:
            raise ValueError("limit and window_s must be >= 1")
        try:
            pipe = self._redis.pipeline(transaction=True)
            pipe.set(key, 0, ex=window_s, nx=True)
            pipe.incr(key)
            pipe.ttl(key)
            _, count, ttl = pipe.execute()
        except RedisError as exc:
            log.warning("rate limit store unavailable (%s); refusing", type(exc).__name__)
            raise RateLimiterUnavailableError("rate limit store unavailable") from None
        if int(count) <= limit:
            return RateLimitDecision(allowed=True, retry_after=0)
        remaining = int(ttl)
        retry_after = remaining if remaining > 0 else window_s
        return RateLimitDecision(allowed=False, retry_after=retry_after)


def _user_from_state(request: Request) -> str | None:
    value: Any = getattr(request.state, "user_id", None)
    return value if isinstance(value, str) else None


def rate_limit(
    route_name: str,
    limit: int,
    window_s: int = DEFAULT_WINDOW_S,
    *,
    user_id_from: Callable[[Request], str | None] = _user_from_state,
) -> Callable[[Request], Awaitable[None] | None]:
    """FastAPI dependency factory, e.g. ``Depends(rate_limit("drafting", limit))``.

    Responses: 401 when no user ID is known (fail closed), 503 when the limiter store is down,
    429 with ``Retry-After`` when the user is over the limit. The limiter is read from
    ``app.state.rate_limiter``; if the app did not install one, the request is refused (503).
    """
    if not _ROUTE_SHAPE.fullmatch(route_name) or limit < 1 or window_s < 1:
        raise ValueError("rate_limit needs a lowercase route name and positive limit and window")

    def _dependency(request: Request) -> None:
        user_id = user_id_from(request)
        if user_id is None:
            raise HTTPException(status_code=401)
        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            raise HTTPException(status_code=503)
        try:
            key = rate_limit_key(route_name, user_id)
            decision = limiter.allow(key, limit, window_s)
        except RateLimiterUnavailableError:
            raise HTTPException(status_code=503) from None
        except ValueError:
            raise HTTPException(status_code=401) from None
        if not decision.allowed:
            raise HTTPException(
                status_code=429,
                headers={"Retry-After": str(decision.retry_after)},
            )

    return _dependency
