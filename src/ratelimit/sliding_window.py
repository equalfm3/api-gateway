"""Sliding window rate limiting algorithm.

Provides smooth rate limiting by counting requests in a sliding time window.
Uses the sliding window counter approximation for O(1) memory per client.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field


@dataclass
class SlidingWindowConfig:
    """Configuration for sliding window rate limiter.

    Args:
        window_seconds: Duration of the sliding window in seconds.
        max_requests: Maximum requests allowed within the window.
    """

    window_seconds: float
    max_requests: int

    def __post_init__(self) -> None:
        if self.window_seconds <= 0:
            raise ValueError(f"Window must be positive, got {self.window_seconds}")
        if self.max_requests <= 0:
            raise ValueError(f"Max requests must be positive, got {self.max_requests}")


@dataclass
class WindowCounter:
    """Sliding window counter using two fixed windows with weighted interpolation.

    Instead of storing every request timestamp (unbounded memory), this uses
    two fixed-size windows. The approximate count is:

        count ≈ prev_count * (1 - fraction_elapsed) + curr_count

    This provides accuracy within ~1% of the exact sliding window while
    requiring only O(1) space per client.

    Args:
        config: Window configuration.
    """

    config: SlidingWindowConfig
    _prev_count: int = field(init=False, default=0)
    _curr_count: int = field(init=False, default=0)
    _window_start: float = field(init=False)
    _lock: threading.Lock = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._window_start = time.monotonic()
        self._lock = threading.Lock()

    def _advance_windows(self, now: float) -> None:
        """Advance fixed windows if the current window has expired."""
        elapsed = now - self._window_start
        window = self.config.window_seconds
        if elapsed >= 2 * window:
            # Both windows expired
            self._prev_count = 0
            self._curr_count = 0
            self._window_start = now
        elif elapsed >= window:
            # Current window becomes previous, start new current
            self._prev_count = self._curr_count
            self._curr_count = 0
            self._window_start += window

    def _approximate_count(self, now: float) -> float:
        """Calculate the weighted approximate request count."""
        fraction = (now - self._window_start) / self.config.window_seconds
        fraction = min(max(fraction, 0.0), 1.0)
        return self._prev_count * (1.0 - fraction) + self._curr_count

    def allow(self, now: float | None = None) -> bool:
        """Check if a request is allowed under the sliding window limit.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            True if the request is allowed, False if rate limited.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._advance_windows(now)
            count = self._approximate_count(now)
            if count < self.config.max_requests:
                self._curr_count += 1
                return True
            return False

    def current_count(self, now: float | None = None) -> float:
        """Get the approximate request count in the current sliding window.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            Approximate number of requests in the window.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._advance_windows(now)
            return self._approximate_count(now)

    def remaining(self, now: float | None = None) -> int:
        """Get the approximate number of remaining allowed requests.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            Approximate remaining requests before rate limiting.
        """
        count = self.current_count(now)
        return max(0, int(self.config.max_requests - count))


def simulate_traffic(
    window: float, limit: int, num_requests: int, spread_seconds: float = 0.0
) -> dict[str, int | float]:
    """Simulate requests against a sliding window limiter.

    Args:
        window: Window duration in seconds.
        limit: Max requests per window.
        num_requests: Total requests to send.
        spread_seconds: Time to spread requests over (0 = instant burst).

    Returns:
        Dict with allowed/rejected counts and effective rate.
    """
    counter = WindowCounter(SlidingWindowConfig(window_seconds=window, max_requests=limit))
    t = time.monotonic()
    allowed = 0
    rejected = 0
    interval = spread_seconds / num_requests if spread_seconds > 0 else 0.0

    for i in range(num_requests):
        now = t + i * interval
        if counter.allow(now=now):
            allowed += 1
        else:
            rejected += 1

    total_time = max(spread_seconds, 0.001)
    return {
        "allowed": allowed,
        "rejected": rejected,
        "effective_rate": allowed / total_time,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Sliding window rate limiter demo")
    parser.add_argument("--window", type=float, default=60.0, help="Window in seconds")
    parser.add_argument("--limit", type=int, default=1000, help="Max requests per window")
    parser.add_argument("--simulate", type=int, default=1500, help="Requests to simulate")
    args = parser.parse_args()

    print(f"Sliding Window: {args.limit} requests per {args.window}s window")
    print(f"\n1. Instant burst of {args.simulate} requests:")
    result = simulate_traffic(args.window, args.limit, args.simulate)
    print(f"   Allowed:  {result['allowed']}")
    print(f"   Rejected: {result['rejected']}")

    spread = args.window * 1.5
    print(f"\n2. Spread over {spread:.0f}s ({args.simulate} requests):")
    result = simulate_traffic(args.window, args.limit, args.simulate, spread_seconds=spread)
    print(f"   Allowed:  {result['allowed']}")
    print(f"   Rejected: {result['rejected']}")
    print(f"   Effective rate: {result['effective_rate']:.1f} req/s")
