"""Circuit breaker state machine: closed, open, half-open.

Prevents cascade failures by stopping traffic to unhealthy backends.
Transitions between states based on failure rate and probe results.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum

from .metrics import FailureMetrics, MetricsConfig, RequestOutcome


class CircuitState(Enum):
    """Circuit breaker states."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class BreakerConfig:
    """Configuration for a circuit breaker.

    Args:
        failure_threshold: Failure rate (0.0-1.0) that trips the breaker.
        recovery_timeout: Seconds to wait in OPEN before probing.
        min_requests: Minimum requests before evaluating failure rate.
        window_seconds: Observation window for failure rate.
        success_threshold: Consecutive successes in HALF_OPEN to close.
        failure_codes: HTTP status codes that count as failures.
    """

    failure_threshold: float = 0.5
    recovery_timeout: float = 30.0
    min_requests: int = 5
    window_seconds: float = 10.0
    success_threshold: int = 1
    failure_codes: frozenset[int] = field(
        default_factory=lambda: frozenset({500, 502, 503, 504})
    )


class CircuitBreaker:
    """Circuit breaker with three-state machine.

    - CLOSED: Traffic flows, failures are monitored.
    - OPEN: All requests rejected immediately (fail fast).
    - HALF_OPEN: One probe request allowed to test recovery.

    Args:
        name: Identifier for this breaker (usually the service name).
        config: Breaker configuration.
    """

    def __init__(self, name: str, config: BreakerConfig | None = None) -> None:
        self.name = name
        self.config = config or BreakerConfig()
        self._state = CircuitState.CLOSED
        self._metrics = FailureMetrics(
            MetricsConfig(
                window_seconds=self.config.window_seconds,
                min_requests=self.config.min_requests,
            )
        )
        self._opened_at: float = 0.0
        self._half_open_successes: int = 0
        self._lock = threading.Lock()

    @property
    def state(self) -> CircuitState:
        """Current circuit state."""
        return self._state

    def allow_request(self, now: float | None = None) -> bool:
        """Check if a request should be allowed through.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.

        Returns:
            True if the request is allowed, False if the circuit is open.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            if self._state == CircuitState.CLOSED:
                return True
            if self._state == CircuitState.OPEN:
                if now - self._opened_at >= self.config.recovery_timeout:
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_successes = 0
                    return True
                return False
            # HALF_OPEN: allow probe requests
            return True

    def record_success(self, now: float | None = None) -> None:
        """Record a successful request.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._metrics.record(RequestOutcome.SUCCESS, now=now)
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_successes += 1
                if self._half_open_successes >= self.config.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._metrics.reset()

    def record_failure(self, now: float | None = None) -> None:
        """Record a failed request.

        Args:
            now: Current timestamp. Uses time.monotonic() if None.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._metrics.record(RequestOutcome.FAILURE, now=now)
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                self._opened_at = now
            elif self._state == CircuitState.CLOSED:
                snap = self._metrics.snapshot(now=now)
                if (
                    snap.total_requests >= self.config.min_requests
                    and snap.failure_rate >= self.config.failure_threshold
                ):
                    self._state = CircuitState.OPEN
                    self._opened_at = now

    def is_failure_status(self, status_code: int) -> bool:
        """Check if an HTTP status code should be counted as a failure.

        Args:
            status_code: HTTP response status code.

        Returns:
            True if this status code counts as a backend failure.
        """
        return status_code in self.config.failure_codes

    def record_response(self, status_code: int, now: float | None = None) -> None:
        """Record a response by its HTTP status code.

        Args:
            status_code: HTTP response status code.
            now: Current timestamp.
        """
        if self.is_failure_status(status_code):
            self.record_failure(now=now)
        else:
            self.record_success(now=now)

    def force_open(self, now: float | None = None) -> None:
        """Manually trip the circuit breaker.

        Args:
            now: Current timestamp.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            self._state = CircuitState.OPEN
            self._opened_at = now

    def force_close(self) -> None:
        """Manually reset the circuit breaker to closed."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._metrics.reset()


def simulate_breaker(failure_rate: float, threshold: float, timeout: float) -> None:
    """Simulate circuit breaker behavior under varying failure rates.

    Args:
        failure_rate: Fraction of requests that fail (0.0-1.0).
        threshold: Failure rate threshold to trip the breaker.
        timeout: Recovery timeout in seconds.
    """
    import random

    config = BreakerConfig(
        failure_threshold=threshold,
        recovery_timeout=timeout,
        min_requests=5,
        window_seconds=10.0,
    )
    breaker = CircuitBreaker("test-service", config)
    t = time.monotonic()

    print(f"Simulating with {failure_rate:.0%} failure rate")
    print(f"Threshold: {threshold:.0%}, Recovery timeout: {timeout}s\n")

    random.seed(42)
    for i in range(30):
        now = t + i * 0.5
        allowed = breaker.allow_request(now=now)
        if allowed:
            if random.random() < failure_rate:
                breaker.record_failure(now=now)
                outcome = "FAIL"
            else:
                breaker.record_success(now=now)
                outcome = "OK"
        else:
            outcome = "REJECTED"
        print(f"  t={i * 0.5:5.1f}s  state={breaker.state.value:<10s}  {outcome}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Circuit breaker demo")
    parser.add_argument("--failure-rate", type=float, default=0.6, help="Failure rate (0-1)")
    parser.add_argument("--threshold", type=float, default=0.5, help="Trip threshold (0-1)")
    parser.add_argument("--timeout", type=float, default=30.0, help="Recovery timeout (s)")
    args = parser.parse_args()

    print("Circuit Breaker Demo")
    print("=" * 50)
    simulate_breaker(args.failure_rate, args.threshold, args.timeout)
