"""Request routing: path + method → backend service.

Combines trie-based path matching with load balancing to route
incoming requests to the appropriate backend service instance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .load_balancer import Backend, LoadBalancer, Strategy, create_balancer
from .trie import RouteMatch, RouteTrie


@dataclass
class RouteConfig:
    """Configuration for a single route.

    Args:
        path: URL path pattern (e.g., '/api/v1/users/:id').
        service: Backend service name.
        methods: Allowed HTTP methods (empty = all).
        strip_prefix: Path prefix to strip before forwarding.
        backends: List of backend instances.
        strategy: Load balancing strategy.
    """

    path: str
    service: str
    methods: set[str] = field(default_factory=set)
    strip_prefix: str = ""
    backends: list[Backend] = field(default_factory=list)
    strategy: Strategy = Strategy.ROUND_ROBIN


@dataclass
class RoutingResult:
    """Result of routing a request.

    Args:
        service: Backend service name.
        backend: Selected backend instance.
        params: Extracted path parameters.
        forwarded_path: Path after prefix stripping.
        matched: Whether a route was found.
    """

    service: str
    backend: Backend | None
    params: dict[str, str]
    forwarded_path: str
    matched: bool = True


class RequestRouter:
    """Routes incoming requests to backend services.

    Combines trie-based path matching with per-service load balancing.
    Routes are registered with path patterns and backend configurations.

    Example:
        router = RequestRouter()
        router.add_route(RouteConfig(
            path="/api/v1/users/*",
            service="user-service",
            backends=[Backend("10.0.0.1", 8080)],
        ))
        result = router.route("/api/v1/users/42", method="GET")
    """

    def __init__(self) -> None:
        self._trie = RouteTrie()
        self._balancers: dict[str, LoadBalancer] = {}
        self._configs: dict[str, RouteConfig] = {}

    def add_route(self, config: RouteConfig) -> None:
        """Register a route with its backend configuration.

        Args:
            config: Route configuration including path, service, and backends.
        """
        self._trie.insert(config.path, config.service, config.methods or None)
        self._configs[config.service] = config

        balancer = create_balancer(config.strategy)
        for backend in config.backends:
            balancer.add(backend)
        self._balancers[config.service] = balancer

    def route(self, path: str, method: str = "GET") -> RoutingResult | None:
        """Route a request to a backend service.

        Args:
            path: Request URL path.
            method: HTTP method.

        Returns:
            RoutingResult with the selected backend, or None if no match.
        """
        match = self._trie.search(path, method=method)
        if match is None:
            return None

        service = match.handler
        config = self._configs.get(service)
        if config is None:
            return None

        balancer = self._balancers.get(service)
        backend = balancer.next() if balancer else None

        forwarded_path = path
        if config.strip_prefix and path.startswith(config.strip_prefix):
            forwarded_path = path[len(config.strip_prefix):] or "/"

        return RoutingResult(
            service=service,
            backend=backend,
            params=match.params,
            forwarded_path=forwarded_path,
        )

    def release(self, service: str, backend: Backend) -> None:
        """Release a backend after request completion.

        Args:
            service: Service name.
            backend: The backend to release.
        """
        balancer = self._balancers.get(service)
        if balancer:
            balancer.release(backend)

    @property
    def routes(self) -> list[str]:
        """List of all registered route patterns."""
        return self._trie.routes

    def services(self) -> list[str]:
        """List of all registered service names."""
        return sorted(self._configs.keys())


def build_demo_router() -> RequestRouter:
    """Build a router with sample routes for demonstration."""
    router = RequestRouter()

    router.add_route(RouteConfig(
        path="/api/v1/users",
        service="user-service",
        methods={"GET", "POST"},
        strip_prefix="/api/v1",
        backends=[
            Backend("10.0.0.1", 8080),
            Backend("10.0.0.2", 8080),
        ],
        strategy=Strategy.ROUND_ROBIN,
    ))

    router.add_route(RouteConfig(
        path="/api/v1/users/:id",
        service="user-service-detail",
        methods={"GET", "PUT", "DELETE"},
        strip_prefix="/api/v1",
        backends=[
            Backend("10.0.0.1", 8080),
            Backend("10.0.0.2", 8080),
        ],
    ))

    router.add_route(RouteConfig(
        path="/api/v1/orders/*",
        service="order-service",
        strip_prefix="/api/v1",
        backends=[
            Backend("10.0.1.1", 8081, weight=3),
            Backend("10.0.1.2", 8081, weight=1),
        ],
        strategy=Strategy.WEIGHTED,
    ))

    router.add_route(RouteConfig(
        path="/api/v1/payments/:payment_id",
        service="payment-service",
        methods={"GET", "POST"},
        strip_prefix="/api/v1",
        backends=[Backend("10.0.2.1", 8082)],
    ))

    router.add_route(RouteConfig(
        path="/health",
        service="health-check",
        backends=[Backend("127.0.0.1", 8080)],
    ))

    return router


if __name__ == "__main__":
    print("Request Router Demo")
    print("=" * 50)

    router = build_demo_router()

    print(f"\nRegistered routes: {router.routes}")
    print(f"Services: {router.services()}")

    test_requests = [
        ("GET", "/api/v1/users"),
        ("GET", "/api/v1/users/42"),
        ("POST", "/api/v1/users"),
        ("DELETE", "/api/v1/users/42"),
        ("GET", "/api/v1/orders/abc-123"),
        ("POST", "/api/v1/payments/pay-456"),
        ("GET", "/health"),
        ("GET", "/not/found"),
        ("PATCH", "/api/v1/users"),  # Method not allowed
    ]

    print("\nRouting Results:")
    for method, path in test_requests:
        result = router.route(path, method=method)
        if result:
            backend_addr = result.backend.address if result.backend else "none"
            print(
                f"  {method:6s} {path:<35s} → {result.service} "
                f"({backend_addr}) path={result.forwarded_path}"
            )
        else:
            print(f"  {method:6s} {path:<35s} → (no match)")
