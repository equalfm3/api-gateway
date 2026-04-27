"""Trie-based path matching with wildcards and parameterized segments.

Supports static segments (/users), parameterized segments (/:id),
and wildcard segments (/*). Priority: static > parameterized > wildcard.
Path matching is O(k) where k is the number of segments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any


class SegmentType(Enum):
    """Type of a path segment in the trie."""

    STATIC = auto()
    PARAM = auto()
    WILDCARD = auto()


@dataclass
class TrieNode:
    """A node in the routing trie.

    Each node represents a path segment. Children are organized by
    segment type for priority-based matching.

    Args:
        segment: The path segment string.
        segment_type: Type of this segment.
    """

    segment: str = ""
    segment_type: SegmentType = SegmentType.STATIC
    static_children: dict[str, TrieNode] = field(default_factory=dict)
    param_child: TrieNode | None = None
    wildcard_child: TrieNode | None = None
    handler: Any | None = None
    param_name: str | None = None
    methods: set[str] = field(default_factory=set)

    @property
    def is_endpoint(self) -> bool:
        """Whether this node has a registered handler."""
        return self.handler is not None


@dataclass
class RouteMatch:
    """Result of a successful route match.

    Args:
        handler: The matched route handler/value.
        params: Extracted path parameters.
        path: The matched route pattern.
    """

    handler: Any
    params: dict[str, str]
    path: str


class RouteTrie:
    """Trie (prefix tree) for efficient URL path matching.

    Routes are inserted as path patterns and matched against request
    paths. Supports three segment types with priority ordering:
    static > parameterized > wildcard.

    Example:
        trie = RouteTrie()
        trie.insert("/api/users/:id", handler="get_user")
        match = trie.search("/api/users/42")
        # match.params == {"id": "42"}
    """

    def __init__(self) -> None:
        self._root = TrieNode()
        self._routes: list[str] = []

    @staticmethod
    def _parse_segments(path: str) -> list[str]:
        """Split a path into segments, stripping leading/trailing slashes."""
        return [s for s in path.strip("/").split("/") if s]

    @staticmethod
    def _classify_segment(segment: str) -> tuple[SegmentType, str]:
        """Classify a segment and extract parameter name if applicable.

        Args:
            segment: Path segment string.

        Returns:
            Tuple of (segment type, parameter name or segment value).
        """
        if segment == "*":
            return SegmentType.WILDCARD, "*"
        if segment.startswith(":"):
            return SegmentType.PARAM, segment[1:]
        return SegmentType.STATIC, segment

    def insert(self, path: str, handler: Any, methods: set[str] | None = None) -> None:
        """Insert a route pattern into the trie.

        Args:
            path: URL path pattern (e.g., '/api/users/:id').
            handler: Value to associate with this route.
            methods: Allowed HTTP methods. None means all methods.

        Raises:
            ValueError: If the route conflicts with an existing route.
        """
        segments = self._parse_segments(path)
        node = self._root

        for segment in segments:
            seg_type, name = self._classify_segment(segment)

            if seg_type == SegmentType.STATIC:
                if name not in node.static_children:
                    node.static_children[name] = TrieNode(
                        segment=name, segment_type=SegmentType.STATIC
                    )
                node = node.static_children[name]

            elif seg_type == SegmentType.PARAM:
                if node.param_child is None:
                    node.param_child = TrieNode(
                        segment=segment, segment_type=SegmentType.PARAM, param_name=name
                    )
                elif node.param_child.param_name != name:
                    raise ValueError(
                        f"Conflicting param names: :{node.param_child.param_name} vs :{name}"
                    )
                node = node.param_child

            elif seg_type == SegmentType.WILDCARD:
                if node.wildcard_child is None:
                    node.wildcard_child = TrieNode(
                        segment="*", segment_type=SegmentType.WILDCARD
                    )
                node = node.wildcard_child

        if node.is_endpoint:
            raise ValueError(f"Route already registered: {path}")

        node.handler = handler
        node.methods = methods or set()
        self._routes.append(path)

    def search(self, path: str, method: str | None = None) -> RouteMatch | None:
        """Search for a matching route for the given path.

        Uses priority ordering: static > parameterized > wildcard.

        Args:
            path: Request URL path.
            method: HTTP method (optional, for method filtering).

        Returns:
            RouteMatch if found, None otherwise.
        """
        segments = self._parse_segments(path)
        params: dict[str, str] = {}
        result = self._search_recursive(self._root, segments, 0, params)

        if result is None:
            return None

        node, matched_params = result
        if method and node.methods and method.upper() not in node.methods:
            return None

        return RouteMatch(handler=node.handler, params=matched_params, path=path)

    def _search_recursive(
        self,
        node: TrieNode,
        segments: list[str],
        index: int,
        params: dict[str, str],
    ) -> tuple[TrieNode, dict[str, str]] | None:
        """Recursively search the trie with priority-based backtracking."""
        if index == len(segments):
            if node.is_endpoint:
                return node, dict(params)
            return None

        segment = segments[index]

        # Priority 1: Static match
        if segment in node.static_children:
            result = self._search_recursive(
                node.static_children[segment], segments, index + 1, params
            )
            if result is not None:
                return result

        # Priority 2: Parameterized match
        if node.param_child is not None:
            param_name = node.param_child.param_name or "param"
            params[param_name] = segment
            result = self._search_recursive(node.param_child, segments, index + 1, params)
            if result is not None:
                return result
            del params[param_name]

        # Priority 3: Wildcard match (consumes rest of path)
        if node.wildcard_child is not None and node.wildcard_child.is_endpoint:
            return node.wildcard_child, dict(params)

        return None

    @property
    def routes(self) -> list[str]:
        """List of all registered route patterns."""
        return list(self._routes)


if __name__ == "__main__":
    print("Route Trie Demo")
    print("=" * 50)

    trie = RouteTrie()

    # Register routes
    routes = [
        ("/api/v1/users", "list_users"),
        ("/api/v1/users/:id", "get_user"),
        ("/api/v1/users/:id/orders", "user_orders"),
        ("/api/v1/orders/:order_id", "get_order"),
        ("/api/v1/admin/*", "admin_catchall"),
        ("/health", "health_check"),
    ]

    for path, handler in routes:
        trie.insert(path, handler)
        print(f"  Registered: {path} → {handler}")

    # Test matching
    print("\nRoute Matching:")
    test_paths = [
        "/api/v1/users",
        "/api/v1/users/42",
        "/api/v1/users/42/orders",
        "/api/v1/orders/abc-123",
        "/api/v1/admin/dashboard",
        "/api/v1/admin/settings/advanced",
        "/health",
        "/not/found",
    ]

    for path in test_paths:
        match = trie.search(path)
        if match:
            params = f" params={match.params}" if match.params else ""
            print(f"  {path:<40s} → {match.handler}{params}")
        else:
            print(f"  {path:<40s} → (no match)")
