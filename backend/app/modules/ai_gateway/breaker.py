"""Redis-backed circuit breaker for the LLM providers (ARCHITECTURE 6.3, PRD FR-AI-08).

All state lives in Redis, so every API and worker replica sees the same breaker:

- ``breaker:v1:<name>:state``     hash: ``state`` (``closed`` or ``open``) and ``opened_at``
- ``breaker:v1:<name>:failures``  counter that expires ``failure_window_s`` after its first failure
- ``breaker:v1:<name>:probe``     probe lock, ``SET NX EX probe_ttl_s``

States as seen by callers:

- ``closed``: every call is allowed. ``failure_threshold`` failures inside the window open it.
- ``open``: calls are refused (``allow`` returns False) until ``cooldown_s`` has passed
  since ``opened_at``.
- ``half_open``: derived, not stored. After the cool-down, exactly one caller wins the probe lock
  (``SET NX``); the others are refused. A successful probe closes the breaker and clears the
  failure count. A failed probe reopens it with a new ``opened_at``, so a new cool-down starts.
  A probe lock expires after ``probe_ttl_s``, so a probe that never reports (for example a
  caller that hit a 4xx and records nothing) cannot hold the breaker half-open forever.

Clock: ``time.time`` by default, because replicas on different hosts share ``opened_at``
and a monotonic clock is per process. Tests inject a clock.

Store errors: if Redis cannot be reached, ``allow`` returns False so the router uses the
fallback model, and the record methods log the exception class and do nothing. The state
is then not updated for that call. Only the exception class name is logged, never a URL.

The transitions are several commands, not one script, so two replicas can race at a transition.
That is acceptable for a breaker: the worst case is one extra failure counted or one extra
open, never two concurrent probes.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Final

from redis import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)

CLOSED: Final[str] = "closed"
OPEN: Final[str] = "open"
HALF_OPEN: Final[str] = "half_open"  # same strings as guardrails/l1_gateway.py

DEFAULT_PROBE_TTL_S: Final[float] = 120.0  # longer than one Claude call with retries


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


class RedisCircuitBreaker:
    """Same public surface as ``l1_gateway.CircuitBreaker``: ``state``, ``allow``, ``record_*``."""

    def __init__(
        self,
        client: Redis,
        *,
        name: str = "claude",
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        failure_window_s: float | None = None,
        probe_ttl_s: float = DEFAULT_PROBE_TTL_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if cooldown_s <= 0 or probe_ttl_s <= 0:
            raise ValueError("cooldown_s and probe_ttl_s must be > 0")
        window = cooldown_s if failure_window_s is None else failure_window_s
        if window <= 0:
            raise ValueError("failure_window_s must be > 0")
        self._redis = client
        self._threshold = failure_threshold
        self._cooldown = cooldown_s
        self._window = window
        self._probe_ttl = probe_ttl_s
        self._clock = clock
        self._state_key = f"breaker:v1:{name}:state"
        self._failures_key = f"breaker:v1:{name}:failures"
        self._probe_key = f"breaker:v1:{name}:probe"

    # ------------------------------------------------------------------ reads
    def _read(self) -> tuple[str, float]:
        raw = self._redis.hgetall(self._state_key)
        fields = {_text(k): _text(v) for k, v in raw.items()}
        if fields.get("state") != OPEN:
            return CLOSED, 0.0
        try:
            opened_at = float(fields.get("opened_at") or 0.0)
        except ValueError:
            opened_at = 0.0
        return OPEN, opened_at

    def _is_half_open(self, opened_at: float) -> bool:
        return self._clock() - opened_at >= self._cooldown

    @property
    def state(self) -> str:
        try:
            stored, opened_at = self._read()
        except RedisError as exc:
            log.warning("breaker store unavailable (%s); reporting open", type(exc).__name__)
            return OPEN
        if stored == CLOSED:
            return CLOSED
        return HALF_OPEN if self._is_half_open(opened_at) else OPEN

    # ----------------------------------------------------------- decisions
    def allow(self) -> bool:
        """True if this caller may call the provider.

        In half-open, only the probe winner gets True.
        """
        try:
            stored, opened_at = self._read()
            if stored == CLOSED:
                return True
            if not self._is_half_open(opened_at):
                return False
            probe_ttl = max(1, round(self._probe_ttl))  # Redis EX takes whole seconds
            return bool(self._redis.set(self._probe_key, "1", nx=True, ex=probe_ttl))
        except RedisError as exc:
            log.warning("breaker store unavailable (%s); using fallback", type(exc).__name__)
            return False

    def record_success(self) -> None:
        try:
            pipe = self._redis.pipeline(transaction=True)
            pipe.hset(self._state_key, mapping={"state": CLOSED})
            pipe.hdel(self._state_key, "opened_at")
            pipe.delete(self._failures_key, self._probe_key)
            pipe.execute()
        except RedisError as exc:
            log.warning("breaker success not recorded (%s)", type(exc).__name__)

    def record_failure(self) -> None:
        try:
            stored, opened_at = self._read()
            if stored == OPEN:
                if self._is_half_open(opened_at):
                    # The probe failed: reopen for a fresh cool-down.
                    self._open()
                # Otherwise the breaker is already open; a late failure changes nothing.
                return
            pipe = self._redis.pipeline(transaction=True)
            pipe.set(self._failures_key, 0, ex=max(1, round(self._window)), nx=True)
            pipe.incr(self._failures_key)
            _, count = pipe.execute()
            if int(count) >= self._threshold:
                self._open()
        except RedisError as exc:
            log.warning("breaker failure not recorded (%s)", type(exc).__name__)

    def _open(self) -> None:
        pipe = self._redis.pipeline(transaction=True)
        pipe.hset(
            self._state_key,
            mapping={"state": OPEN, "opened_at": repr(float(self._clock()))},
        )
        pipe.delete(self._failures_key, self._probe_key)
        pipe.execute()
