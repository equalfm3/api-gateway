"""Per-service circuit breaker registry and configuration.

Manages a collection of circuit breakers, one per backend service,
with support for per-service configuration overrides.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from .breaker import BreakerConfig, CircuitBreaker, CircuitState


@dataclass
class ServiceHealth:
    """Health summary for a registered service.

    Args:
        name: Service identifier.
        state: Current circuit breaker state.
        failure_rate: Current failure rate.
        total_requests: Requests in the observation window.
    """

    name: str
    state: CircuitState
    failure_rate: float
    total_requests: int


class BreakerRegistry:
    """Registry of per-service circuit breakers.

    Provides a centralized place to manage circuit breakers for all
    backend services. Breakers are created lazily on first access
    with either per-service or default configuration.

    Args:
        default_config: Default configuration for new breakers.
    """

    def __init__(self, default_config: BreakerConfig | None = None) -> None:
        self._default = default_config or BreakerConfig()
        self._breakers: dict[str, CircuitBreaker] = {}
        self._configs: dict[str, BreakerConfig] = {}
        self._lock = threading.Lock()

    def configure(self, service: str, config: BreakerConfig) -> None:
        """Set a specific configuration for a service.

        If the breaker already exists, it is replaced with a new one
        using the updated configuration.

        Args:
            service: Service identifier.
            config: Circuit breaker configuration.
        """
        with self._lock:
            self._configs[service] = config
            # Replace existing breaker with new config
            self._breakers[service] = CircuitBreaker(service, config)

    def get(self, service: str) -> CircuitBreaker:
        """Get or create a circuit breaker for a service.

        Args:
            service: Service identifier.

        Returns:
            The circuit breaker for this service.
        """
        with self._lock:
            if service not in self._breakers:
                config = self._configs.get(service, self._default)
                self._breakers[service] = CircuitBreaker(service, config)
            return self._breakers[service]

    def allow_request(self, service: str, now: float | None = None) -> bool:
        """Check if a request to a service should be allowed.

        Args:
            service: Service identifier.
            now: Current timestamp.

        Returns:
            True if the request is allowed.
        """
        return self.get(service).allow_request(now=now)

    def record_success(self, service: str, now: float | None = None) -> None:
        """Record a successful request to a service.

        Args:
            service: Service identifier.
            now: Current timestamp.
        """
        self.get(service).record_success(now=now)

    def record_failure(self, service: str, now: float | None = None) -> None:
        """Record a failed request to a service.

        Args:
            service: Service identifier.
            now: Current timestamp.
        """
        self.get(service).record_failure(now=now)

    def health(self, now: float | None = None) -> list[ServiceHealth]:
        """Get health summaries for all registered services.

        Args:
            now: Current timestamp.

        Returns:
            List of ServiceHealth for each registered service.
        """
        if now is None:
            now = time.monotonic()
        with self._lock:
            results = []
            for name, breaker in sorted(self._breakers.items()):
                snap = breaker._metrics.snapshot(now=now)
                results.append(
                    ServiceHealth(
                        name=name,
                        state=breaker.state,
                        failure_rate=snap.failure_rate,
                        total_requests=snap.total_requests,
                    )
                )
            return results

    def reset(self, service: str) -> None:
        """Reset a service's circuit breaker to closed.

        Args:
            service: Service identifier.
        """
        with self._lock:
            if service in self._breakers:
                self._breakers[service].force_close()

    def reset_all(self) -> None:
        """Reset all circuit breakers to closed."""
        with self._lock:
            for breaker in self._breakers.values():
                breaker.force_close()

    @property
    def services(self) -> list[str]:
        """List of all registered service names."""
        with self._lock:
            return sorted(self._breakers.keys())


if __name__ == "__main__":
    import random

    print("Circuit Breaker Registry Demo")
    print("=" * 50)

    registry = BreakerRegistry(
        BreakerConfig(failure_threshold=0.5, recovery_timeout=5.0, min_requests=3)
    )

    # Configure services with different thresholds
    registry.configure(
        "user-service",
        BreakerConfig(failure_threshold=0.3, recovery_timeout=10.0, min_requests=3),
    )
    registry.configure(
        "order-service",
        BreakerConfig(failure_threshold=0.6, recovery_timeout=5.0, min_requests=3),
    )

    t = time.monotonic()
    random.seed(42)

    print("\nSimulating mixed traffic:")
    services = ["user-service", "order-service", "payment-service"]
    failure_rates = {"user-service": 0.4, "order-service": 0.7, "payment-service": 0.2}

    for i in range(20):
        now = t + i * 0.3
        svc = random.choice(services)
        allowed = registry.allow_request(svc, now=now)
        if allowed:
            if random.random() < failure_rates[svc]:
                registry.record_failure(svc, now=now)
                outcome = "FAIL"
            else:
                registry.record_success(svc, now=now)
                outcome = "OK"
        else:
            outcome = "REJECTED"
        print(f"  t={i * 0.3:4.1f}s  {svc:<20s}  {outcome}")

    print("\nService Health:")
    for h in registry.health(now=t + 6.0):
        print(f"  {h.name:<20s}  state={h.state.value:<10s}  "
              f"failure_rate={h.failure_rate:.1%}  requests={h.total_requests}")
