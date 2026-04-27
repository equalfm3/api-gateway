"""Load balancing: round-robin, weighted, and least connections.

Distributes requests across multiple backend instances using
configurable strategies.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum


class Strategy(Enum):
    """Load balancing strategy."""

    ROUND_ROBIN = "round_robin"
    WEIGHTED = "weighted"
    LEAST_CONNECTIONS = "least_connections"


@dataclass
class Backend:
    """A backend service instance.

    Args:
        host: Hostname or IP address.
        port: Port number.
        weight: Relative weight for weighted balancing (default 1).
        healthy: Whether this instance is currently healthy.
    """

    host: str
    port: int
    weight: int = 1
    healthy: bool = True

    @property
    def address(self) -> str:
        """Full address string."""
        return f"{self.host}:{self.port}"


class LoadBalancer(ABC):
    """Abstract base class for load balancers."""

    @abstractmethod
    def next(self) -> Backend | None:
        """Select the next backend instance.

        Returns:
            The selected backend, or None if no healthy backends.
        """

    @abstractmethod
    def release(self, backend: Backend) -> None:
        """Release a backend after request completion.

        Args:
            backend: The backend to release.
        """

    @abstractmethod
    def add(self, backend: Backend) -> None:
        """Add a backend instance.

        Args:
            backend: Backend to add.
        """


class RoundRobinBalancer(LoadBalancer):
    """Round-robin load balancer.

    Distributes requests evenly across healthy backends in order.
    """

    def __init__(self) -> None:
        self._backends: list[Backend] = []
        self._index: int = 0
        self._lock = threading.Lock()

    def add(self, backend: Backend) -> None:
        """Add a backend instance."""
        with self._lock:
            self._backends.append(backend)

    def next(self) -> Backend | None:
        """Select the next healthy backend in round-robin order."""
        with self._lock:
            healthy = [b for b in self._backends if b.healthy]
            if not healthy:
                return None
            self._index = self._index % len(healthy)
            backend = healthy[self._index]
            self._index = (self._index + 1) % len(healthy)
            return backend

    def release(self, backend: Backend) -> None:
        """No-op for round-robin."""


class WeightedBalancer(LoadBalancer):
    """Weighted round-robin load balancer.

    Backends with higher weights receive proportionally more traffic.
    Uses a smooth weighted round-robin algorithm.
    """

    def __init__(self) -> None:
        self._backends: list[Backend] = []
        self._current_weights: list[int] = []
        self._lock = threading.Lock()

    def add(self, backend: Backend) -> None:
        """Add a backend instance with its weight."""
        with self._lock:
            self._backends.append(backend)
            self._current_weights.append(0)

    def next(self) -> Backend | None:
        """Select the next backend using smooth weighted round-robin."""
        with self._lock:
            healthy_indices = [i for i, b in enumerate(self._backends) if b.healthy]
            if not healthy_indices:
                return None

            total_weight = sum(self._backends[i].weight for i in healthy_indices)

            # Increase current weights by effective weight
            for i in healthy_indices:
                self._current_weights[i] += self._backends[i].weight

            # Select the backend with highest current weight
            best_idx = max(healthy_indices, key=lambda i: self._current_weights[i])
            self._current_weights[best_idx] -= total_weight

            return self._backends[best_idx]

    def release(self, backend: Backend) -> None:
        """No-op for weighted round-robin."""


class LeastConnectionsBalancer(LoadBalancer):
    """Least connections load balancer.

    Routes requests to the backend with the fewest active connections.
    Adapts to varying request durations.
    """

    def __init__(self) -> None:
        self._backends: list[Backend] = []
        self._connections: dict[str, int] = {}
        self._lock = threading.Lock()

    def add(self, backend: Backend) -> None:
        """Add a backend instance."""
        with self._lock:
            self._backends.append(backend)
            self._connections[backend.address] = 0

    def next(self) -> Backend | None:
        """Select the healthy backend with fewest active connections."""
        with self._lock:
            healthy = [b for b in self._backends if b.healthy]
            if not healthy:
                return None
            best = min(healthy, key=lambda b: self._connections.get(b.address, 0))
            self._connections[best.address] = self._connections.get(best.address, 0) + 1
            return best

    def release(self, backend: Backend) -> None:
        """Decrement the connection count for a backend.

        Args:
            backend: The backend that completed a request.
        """
        with self._lock:
            addr = backend.address
            if addr in self._connections and self._connections[addr] > 0:
                self._connections[addr] -= 1

    @property
    def connection_counts(self) -> dict[str, int]:
        """Current connection counts per backend."""
        with self._lock:
            return dict(self._connections)


def create_balancer(strategy: Strategy) -> LoadBalancer:
    """Factory function to create a load balancer by strategy.

    Args:
        strategy: The balancing strategy to use.

    Returns:
        A LoadBalancer instance.
    """
    if strategy == Strategy.ROUND_ROBIN:
        return RoundRobinBalancer()
    elif strategy == Strategy.WEIGHTED:
        return WeightedBalancer()
    elif strategy == Strategy.LEAST_CONNECTIONS:
        return LeastConnectionsBalancer()
    raise ValueError(f"Unknown strategy: {strategy}")


if __name__ == "__main__":
    print("Load Balancer Demo")
    print("=" * 50)

    backends = [
        Backend("10.0.0.1", 8080, weight=3),
        Backend("10.0.0.2", 8080, weight=1),
        Backend("10.0.0.3", 8080, weight=2),
    ]

    for name, strategy in [
        ("Round Robin", Strategy.ROUND_ROBIN),
        ("Weighted", Strategy.WEIGHTED),
        ("Least Connections", Strategy.LEAST_CONNECTIONS),
    ]:
        print(f"\n{name}:")
        lb = create_balancer(strategy)
        for b in backends:
            lb.add(b)

        counts: dict[str, int] = {}
        for _ in range(12):
            b = lb.next()
            if b:
                counts[b.address] = counts.get(b.address, 0) + 1
                lb.release(b)

        for addr, count in sorted(counts.items()):
            print(f"  {addr}: {count} requests")
