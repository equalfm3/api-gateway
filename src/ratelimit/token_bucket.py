"""Token bucket rate limiting algorithm.

Allows bursts up to bucket capacity while enforcing a sustained average rate.
Tokens are added at a constant rate and each request consumes one token.
If the bucket is empty, the request is rejected.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field


@dataclass
class TokenBucketConfig:
    """Configuration for a token bucket rate limiter.

    Args:
        rate: Tokens added per second (sustained rate).
        capacity: Maximum tokens the bucket can hold (burst size).
    """

    rate: float
    capacity: float

    def __post_init__(self) -> None:
        if self.rate <= 0:
            raise ValueError(f"Rate must be positive, got {self.rate}")
        if self.capacity <= 0:
            raise ValueError(f"Capacity must be positive, got {self.capacity}")


@dataclass
class TokenBucket:
    """Token bucket rate limiter with thread-safe token management.

    Tokens refill at a constant rate up to the bucket capacity.
    Each allowed request consumes one token. Requests are rejected
    when the bucket is empty.

    Args:
        config: Bucket configuration (rate and capacity).
    """

    config: TokenBucketConfig
    _tokens: float = field(init=False)
    _last_refill: float = field(init=False)
    _lock: threading.Lock = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._tokens = self.config.capacity
        self._last_refill = time.monotonic()
        self._lock = threading.Lock()

    def _refill(self, now: float) -> None:
        """Add tokens based on elapsed time since last refill."""
        elapsed = now - self._last_refill
        if elapsed > 0:
            added = elapsed * self.config.rate
            self._tokens = min(self.config.capacity, self._tokens + added)
            self._last_refill = now

    def allow(self, now: float | None = None) -> bool:
        """Check if a request is allowed and consume a token if so.

        Args:
            now: Current timestamp (monotonic). Uses time.monotonic() if None.

        Returns:
            True if the request is allowed, False if rate limited.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._refill(now)
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return True
            return False

    @property
    def tokens(self) -> float:
        """Current number of available tokens (approximate, no refill)."""
        return self._tokens

    def peek(self, now: float | None = None) -> float:
        """Check available tokens after refill without consuming any.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            Number of tokens currently available.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._refill(now)
            return self._tokens

    def wait_time(self, now: float | None = None) -> float:
        """Estimate seconds until the next token is available.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            Seconds to wait. 0.0 if a token is already available.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._refill(now)
            if self._tokens >= 1.0:
                return 0.0
            deficit = 1.0 - self._tokens
            return deficit / self.config.rate


def simulate_traffic(rate: float, capacity: float, num_requests: int) -> dict[str, int]:
    """Simulate a burst of requests against a token bucket.

    Args:
        rate: Token refill rate (tokens/sec).
        capacity: Bucket capacity.
        num_requests: Total requests to send instantly.

    Returns:
        Dict with 'allowed' and 'rejected' counts.
    """
    bucket = TokenBucket(TokenBucketConfig(rate=rate, capacity=capacity))
    now = time.monotonic()
    allowed = 0
    rejected = 0
    for _ in range(num_requests):
        if bucket.allow(now=now):
            allowed += 1
        else:
            rejected += 1
    return {"allowed": allowed, "rejected": rejected}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Token bucket rate limiter demo")
    parser.add_argument("--rate", type=float, default=100.0, help="Tokens per second")
    parser.add_argument("--burst", type=float, default=20.0, help="Bucket capacity")
    parser.add_argument("--simulate", type=int, default=200, help="Requests to simulate")
    args = parser.parse_args()

    print(f"Token Bucket: rate={args.rate}/s, capacity={args.burst}")
    print(f"Simulating {args.simulate} instant requests...\n")

    result = simulate_traffic(args.rate, args.burst, args.simulate)
    print(f"  Allowed:  {result['allowed']}")
    print(f"  Rejected: {result['rejected']}")

    print("\nDrip-feed simulation (1 request every 0.005s):")
    bucket = TokenBucket(TokenBucketConfig(rate=args.rate, capacity=args.burst))
    t = time.monotonic()
    allowed = 0
    for i in range(args.simulate):
        t += 0.005
        if bucket.allow(now=t):
            allowed += 1
    elapsed = 0.005 * args.simulate
    print(f"  Allowed {allowed}/{args.simulate} over {elapsed:.2f}s")
    print(f"  Effective rate: {allowed / elapsed:.1f} req/s")
