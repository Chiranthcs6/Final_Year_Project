"""In-memory per-username login brute-force protection (rules.md §3).

Single-node deployment, so a process-local counter is sufficient — no external
store. Locking is per *username* (not per-IP) because the ground station may sit
behind NAT where many clients share one address. The clock is injectable so the
lockout/expiry behaviour is unit-testable without ``time.sleep`` (rules.md §5).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass
class _Attempts:
    failures: deque[float] = field(default_factory=deque)
    locked_until: float = 0.0


class LoginRateLimiter:
    """Tracks failed login attempts and enforces temporary per-username lockout."""

    def __init__(
        self,
        *,
        max_failures: int,
        window_seconds: float,
        lockout_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_failures = max_failures
        self._window = window_seconds
        self._lockout = lockout_seconds
        self._clock = clock
        self._by_user: dict[str, _Attempts] = {}
        self._lock = threading.Lock()

    def _prune(self, state: _Attempts, now: float) -> None:
        cutoff = now - self._window
        while state.failures and state.failures[0] < cutoff:
            state.failures.popleft()

    def seconds_until_unlock(self, username: str) -> float:
        """Return seconds remaining on an active lockout, or 0.0 if not locked."""
        with self._lock:
            state = self._by_user.get(username)
            if state is None:
                return 0.0
            now = self._clock()
            remaining = state.locked_until - now
            return remaining if remaining > 0 else 0.0

    def is_locked(self, username: str) -> bool:
        return self.seconds_until_unlock(username) > 0

    def record_failure(self, username: str) -> float:
        """Record one failed attempt. Returns seconds of lockout now in effect (0 if none)."""
        with self._lock:
            state = self._by_user.setdefault(username, _Attempts())
            now = self._clock()
            if state.locked_until > now:
                return state.locked_until - now
            self._prune(state, now)
            state.failures.append(now)
            if len(state.failures) >= self._max_failures:
                state.locked_until = now + self._lockout
                state.failures.clear()
                return self._lockout
            return 0.0

    def record_success(self, username: str) -> None:
        """Clear all failure/lockout state for a username after a valid login."""
        with self._lock:
            self._by_user.pop(username, None)

    def reset(self) -> None:
        """Forget all tracked state (used to isolate tests)."""
        with self._lock:
            self._by_user.clear()


@lru_cache
def get_login_rate_limiter() -> LoginRateLimiter:
    """Return the process-wide login rate limiter, configured from settings."""
    from .config import get_settings

    settings = get_settings()
    return LoginRateLimiter(
        max_failures=settings.login_max_failed_attempts,
        window_seconds=settings.login_failure_window_seconds,
        lockout_seconds=settings.login_lockout_seconds,
    )
