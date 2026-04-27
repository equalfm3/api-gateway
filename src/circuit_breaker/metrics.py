"""Failure rate tracking with a sliding window of success/failure counts.

Tracks request outcomes over a configurable time window to compute
failure rates for circuit breaker decisions.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum


class RequestOutcome(Enum):
    """Outcome of a backend request."""

    SUCCESS = "success"
    FAILURE = "failure"


@dataclass
class MetricsConfig:
    """Configuration for the metrics sliding window.

    Args:
        window_seconds: Duration of the observation window.
        bucket_count: Number of sub-buckets for time granularity.
        min_requests: Minimum requests before failure rate is meaningful.
    """

    window_seconds: float = 10.0
    bucket_count: int = 10
    min_requests: int = 5

    def __post_init__(self) -> None:
        if self.window_seconds <= 0:
            raise ValueError("Window must be positive")
        if self.bucket_count < 1:
            raise ValueError("Bucket count must be at least 1")


@dataclass
class _Bucket:
    """A single time bucket holding success/failure counts."""

    successes: int = 0
    failures: int = 0

    @property
    def total(self) -> int:
        return self.successes + self.failures

    def reset(self) -> None:
        self.successes = 0
        self.failures = 0


@dataclass
class HealthSnapshot:
    """Point-in-time health metrics for a service.

    Args:
        total_requests: Total requests in the window.
        failures: Number of failures in the window.
        failure_rate: Failure rate (0.0 to 1.0).
        is_healthy: Whether the service appears healthy.
    """

    total_requests: int
    failures: int
    failure_rate: float
    is_healthy: bool


class FailureMetrics:
    """Sliding window failure rate tracker using bucketed counters.

    Divides the observation window into fixed-size buckets. As time
    advances, old buckets are cleared and reused. This provides O(1)
    recording and O(bucket_count) aggregation.

    Args:
        config: Metrics configuration.
    """

    def __init__(self, config: MetricsConfig | None = None) -> None:
        self._config = config or MetricsConfig()
        self._bucket_duration = self._config.window_seconds / self._config.bucket_count
        self._buckets: list[_Bucket] = [_Bucket() for _ in range(self._config.bucket_count)]
        self._current_index = 0
        self._last_tick: float = time.monotonic()
        self._lock = threading.Lock()

    def _advance(self, now: float) -> None:
        """Advance the window, clearing expired buckets."""
        elapsed = now - self._last_tick
        buckets_to_advance = int(elapsed / self._bucket_duration)
        if buckets_to_advance <= 0:
            return
        if buckets_to_advance >= self._config.bucket_count:
            for b in self._buckets:
                b.reset()
            self._current_index = 0
        else:
            for _ in range(buckets_to_advance):
                self._current_index = (self._current_index + 1) % self._config.bucket_count
                self._buckets[self._current_index].reset()
        self._last_tick = now

    def record(self, outcome: RequestOutcome, now: float | None = None) -> None:
        """Record a request outcome.

        Args:
            outcome: Whether the request succeeded or failed.
            now: Current timestamp. Uses time.monotonic() if None.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._advance(now)
            bucket = self._buckets[self._current_index]
            if outcome == RequestOutcome.SUCCESS:
                bucket.successes += 1
            else:
                bucket.failures += 1

    def snapshot(self, now: float | None = None) -> HealthSnapshot:
        """Get a point-in-time health snapshot.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            HealthSnapshot with aggregated metrics.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._advance(now)
            total = sum(b.total for b in self._buckets)
            failures = sum(b.failures for b in self._buckets)
            if total < self._config.min_requests:
                return HealthSnapshot(
                    total_requests=total,
                    failures=failures,
                    failure_rate=0.0,
                    is_healthy=True,
                )
            rate = failures / total if total > 0 else 0.0
            return HealthSnapshot(
                total_requests=total,
                failures=failures,
                failure_rate=rate,
                is_healthy=rate < 0.5,
            )

    def reset(self) -> None:
        """Clear all recorded metrics."""
        with self._lock:
            for b in self._buckets:
                b.reset()


if __name__ == "__main__":
    print("Failure Metrics Demo")
    print("=" * 50)

    metrics = FailureMetrics(MetricsConfig(window_seconds=10.0, bucket_count=10, min_requests=3))
    t = time.monotonic()

    # Simulate healthy traffic
    print("\n1. Healthy traffic (10 successes, 1 failure):")
    for i in range(10):
        metrics.record(RequestOutcome.SUCCESS, now=t + i * 0.1)
    metrics.record(RequestOutcome.FAILURE, now=t + 1.0)
    snap = metrics.snapshot(now=t + 1.1)
    print(f"   Total: {snap.total_requests}, Failures: {snap.failures}")
    print(f"   Failure rate: {snap.failure_rate:.1%}, Healthy: {snap.is_healthy}")

    # Simulate degraded traffic
    print("\n2. Degraded traffic (add 8 failures):")
    for i in range(8):
        metrics.record(RequestOutcome.FAILURE, now=t + 1.2 + i * 0.1)
    snap = metrics.snapshot(now=t + 2.1)
    print(f"   Total: {snap.total_requests}, Failures: {snap.failures}")
    print(f"   Failure rate: {snap.failure_rate:.1%}, Healthy: {snap.is_healthy}")
