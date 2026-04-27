"""Rate limiter facade: per-client, per-route, and global rate limiting.

Combines token bucket and sliding window algorithms into a unified
interface that supports multiple limiting strategies simultaneously.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum

from .sliding_window import SlidingWindowConfig, WindowCounter
from .token_bucket import TokenBucket, TokenBucketConfig


class LimitStrategy(Enum):
    """Rate limiting strategy selection."""

    TOKEN_BUCKET = "token_bucket"
    SLIDING_WINDOW = "sliding_window"


@dataclass
class RateLimitConfig:
    """Configuration for a rate limit rule.

    Args:
        strategy: Which algorithm to use.
        requests_per_second: Sustained rate (for token bucket).
        burst_size: Max burst (for token bucket capacity).
        window_seconds: Window duration (for sliding window).
        max_requests: Max requests per window (for sliding window).
    """

    strategy: LimitStrategy = LimitStrategy.TOKEN_BUCKET
    requests_per_second: float = 100.0
    burst_size: float = 20.0
    window_seconds: float = 60.0
    max_requests: int = 1000


@dataclass
class RateLimitResult:
    """Result of a rate limit check.

    Args:
        allowed: Whether the request is allowed.
        limit_name: Name of the limit that was checked.
        remaining: Approximate remaining requests.
        retry_after: Seconds to wait before retrying (0 if allowed).
    """

    allowed: bool
    limit_name: str
    remaining: int = 0
    retry_after: float = 0.0


class RateLimiter:
    """Unified rate limiter supporting per-client, per-route, and global limits.

    Each limit is identified by a key (e.g., client ID, route path, or 'global').
    Multiple limits can be applied to a single request — all must pass.

    Args:
        default_config: Default configuration for new limit keys.
    """

    def __init__(self, default_config: RateLimitConfig | None = None) -> None:
        self._default = default_config or RateLimitConfig()
        self._buckets: dict[str, TokenBucket] = {}
        self._windows: dict[str, WindowCounter] = {}
        self._configs: dict[str, RateLimitConfig] = {}
        self._lock = threading.Lock()

    def configure(self, key: str, config: RateLimitConfig) -> None:
        """Set a specific configuration for a limit key.

        Args:
            key: Limit identifier (e.g., 'client:user123', 'route:/api/users').
            config: Rate limit configuration for this key.
        """
        with self._lock:
            self._configs[key] = config
            # Remove existing limiter so it gets recreated with new config
            self._buckets.pop(key, None)
            self._windows.pop(key, None)

    def _get_config(self, key: str) -> RateLimitConfig:
        """Get the configuration for a key, falling back to default."""
        return self._configs.get(key, self._default)

    def _get_or_create_bucket(self, key: str, config: RateLimitConfig) -> TokenBucket:
        """Get or create a token bucket for the given key."""
        if key not in self._buckets:
            self._buckets[key] = TokenBucket(
                TokenBucketConfig(rate=config.requests_per_second, capacity=config.burst_size)
            )
        return self._buckets[key]

    def _get_or_create_window(self, key: str, config: RateLimitConfig) -> WindowCounter:
        """Get or create a sliding window counter for the given key."""
        if key not in self._windows:
            self._windows[key] = WindowCounter(
                SlidingWindowConfig(
                    window_seconds=config.window_seconds,
                    max_requests=config.max_requests,
                )
            )
        return self._windows[key]

    def check(self, key: str, now: float | None = None) -> RateLimitResult:
        """Check if a request is allowed for the given key.

        Args:
            key: Limit identifier.
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            RateLimitResult indicating whether the request is allowed.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            config = self._get_config(key)
            if config.strategy == LimitStrategy.TOKEN_BUCKET:
                bucket = self._get_or_create_bucket(key, config)
                allowed = bucket.allow(now=now)
                remaining = int(bucket.peek(now=now))
                retry_after = 0.0 if allowed else bucket.wait_time(now=now)
            else:
                window = self._get_or_create_window(key, config)
                allowed = window.allow(now=now)
                remaining = window.remaining(now=now)
                retry_after = 0.0 if allowed else config.window_seconds * 0.1
            return RateLimitResult(
                allowed=allowed,
                limit_name=key,
                remaining=remaining,
                retry_after=retry_after,
            )

    def check_all(self, keys: list[str], now: float | None = None) -> RateLimitResult:
        """Check multiple limits — all must pass for the request to be allowed.

        Args:
            keys: List of limit identifiers to check.
            now: Current timestamp.

        Returns:
            The first failing result, or the last passing result.
        """
        if now is None:
            now = time.monotonic()
        last_result = RateLimitResult(allowed=True, limit_name="none")
        for key in keys:
            result = self.check(key, now=now)
            last_result = result
            if not result.allowed:
                return result
        return last_result

    def reset(self, key: str) -> None:
        """Remove all state for a limit key.

        Args:
            key: Limit identifier to reset.
        """
        with self._lock:
            self._buckets.pop(key, None)
            self._windows.pop(key, None)


if __name__ == "__main__":
    print("Rate Limiter Facade Demo")
    print("=" * 50)

    limiter = RateLimiter()

    # Configure per-client token bucket
    limiter.configure(
        "client:alice",
        RateLimitConfig(strategy=LimitStrategy.TOKEN_BUCKET, requests_per_second=10, burst_size=5),
    )

    # Configure per-route sliding window
    limiter.configure(
        "route:/api/expensive",
        RateLimitConfig(
            strategy=LimitStrategy.SLIDING_WINDOW, window_seconds=60, max_requests=10
        ),
    )

    print("\n1. Per-client token bucket (rate=10/s, burst=5):")
    t = time.monotonic()
    for i in range(8):
        result = limiter.check("client:alice", now=t)
        status = "✓" if result.allowed else "✗"
        print(f"   Request {i + 1}: {status} (remaining: {result.remaining})")

    print("\n2. Per-route sliding window (10 req/60s):")
    t = time.monotonic()
    for i in range(12):
        result = limiter.check("route:/api/expensive", now=t + i * 0.1)
        status = "✓" if result.allowed else "✗"
        print(f"   Request {i + 1}: {status} (remaining: {result.remaining})")

    print("\n3. Combined check (client + route):")
    limiter.reset("client:alice")
    t = time.monotonic()
    for i in range(3):
        result = limiter.check_all(["client:alice", "route:/api/expensive"], now=t + i)
        status = "✓" if result.allowed else "✗"
        print(f"   Request {i + 1}: {status} (limit: {result.limit_name})")
