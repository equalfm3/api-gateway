"""Role-based access control: role → permission mapping.

Maps user roles to permissions and checks whether a user with
given roles is authorized to access a specific endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Permission(Enum):
    """Standard API permissions."""

    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    ADMIN = "admin"


@dataclass
class EndpointPolicy:
    """Access policy for an API endpoint.

    Args:
        path_pattern: URL path pattern this policy applies to.
        method: HTTP method (or '*' for all methods).
        required_roles: Roles that grant access (any one suffices).
        required_permissions: Permissions needed (all must be present).
        public: If True, no authentication required.
    """

    path_pattern: str
    method: str = "*"
    required_roles: set[str] = field(default_factory=set)
    required_permissions: set[Permission] = field(default_factory=set)
    public: bool = False


@dataclass
class AuthorizationResult:
    """Result of an authorization check.

    Args:
        allowed: Whether access is granted.
        reason: Explanation of the decision.
        matched_role: The role that granted access (if any).
    """

    allowed: bool
    reason: str
    matched_role: str = ""


class RBACEngine:
    """Role-based access control engine.

    Manages role-to-permission mappings and endpoint policies.
    Checks whether a user's roles grant access to a specific endpoint.

    Example:
        rbac = RBACEngine()
        rbac.define_role("admin", {Permission.READ, Permission.WRITE, Permission.ADMIN})
        rbac.add_policy(EndpointPolicy("/api/admin/*", required_roles={"admin"}))
        result = rbac.authorize(["user"], "/api/admin/dashboard", "GET")
    """

    def __init__(self) -> None:
        self._role_permissions: dict[str, set[Permission]] = {}
        self._policies: list[EndpointPolicy] = []

    def define_role(self, role: str, permissions: set[Permission]) -> None:
        """Define a role with its associated permissions.

        Args:
            role: Role name.
            permissions: Set of permissions granted by this role.
        """
        self._role_permissions[role] = permissions

    def get_permissions(self, roles: list[str]) -> set[Permission]:
        """Get the combined permissions for a set of roles.

        Args:
            roles: List of role names.

        Returns:
            Union of all permissions from the given roles.
        """
        perms: set[Permission] = set()
        for role in roles:
            perms |= self._role_permissions.get(role, set())
        return perms

    def add_policy(self, policy: EndpointPolicy) -> None:
        """Add an endpoint access policy.

        Args:
            policy: The endpoint policy to add.
        """
        self._policies.append(policy)

    def _match_path(self, pattern: str, path: str) -> bool:
        """Check if a path matches a pattern with wildcard support.

        Args:
            pattern: URL pattern (supports trailing /* for prefix match).
            path: Actual request path.

        Returns:
            True if the path matches the pattern.
        """
        if pattern.endswith("/*"):
            prefix = pattern[:-2]
            return path == prefix or path.startswith(prefix + "/")
        return path == pattern

    def _find_policy(self, path: str, method: str) -> EndpointPolicy | None:
        """Find the most specific matching policy for a request.

        Args:
            path: Request URL path.
            method: HTTP method.

        Returns:
            The matching policy, or None if no policy matches.
        """
        best: EndpointPolicy | None = None
        best_specificity = -1

        for policy in self._policies:
            if not self._match_path(policy.path_pattern, path):
                continue
            if policy.method != "*" and policy.method.upper() != method.upper():
                continue
            # More specific patterns (longer, no wildcard) take priority
            specificity = len(policy.path_pattern)
            if not policy.path_pattern.endswith("/*"):
                specificity += 1000
            if specificity > best_specificity:
                best = policy
                best_specificity = specificity

        return best

    def authorize(
        self, user_roles: list[str], path: str, method: str = "GET"
    ) -> AuthorizationResult:
        """Check if a user with given roles can access an endpoint.

        Args:
            user_roles: Roles assigned to the user.
            path: Request URL path.
            method: HTTP method.

        Returns:
            AuthorizationResult indicating whether access is granted.
        """
        policy = self._find_policy(path, method)

        if policy is None:
            # No policy = deny by default
            return AuthorizationResult(
                allowed=False, reason="No access policy defined for this endpoint"
            )

        if policy.public:
            return AuthorizationResult(allowed=True, reason="Public endpoint")

        # Check role-based access
        if policy.required_roles:
            for role in user_roles:
                if role in policy.required_roles:
                    return AuthorizationResult(
                        allowed=True,
                        reason=f"Role '{role}' grants access",
                        matched_role=role,
                    )

        # Check permission-based access
        if policy.required_permissions:
            user_perms = self.get_permissions(user_roles)
            if policy.required_permissions.issubset(user_perms):
                return AuthorizationResult(
                    allowed=True,
                    reason="User has required permissions",
                )

        # If policy has roles but user doesn't match any
        if policy.required_roles:
            return AuthorizationResult(
                allowed=False,
                reason=f"Requires one of roles: {sorted(policy.required_roles)}",
            )

        return AuthorizationResult(
            allowed=False,
            reason=f"Missing permissions: {policy.required_permissions}",
        )


def build_demo_rbac() -> RBACEngine:
    """Build an RBAC engine with sample roles and policies."""
    rbac = RBACEngine()

    # Define roles
    rbac.define_role("admin", {Permission.READ, Permission.WRITE, Permission.DELETE, Permission.ADMIN})
    rbac.define_role("editor", {Permission.READ, Permission.WRITE})
    rbac.define_role("viewer", {Permission.READ})

    # Define policies
    rbac.add_policy(EndpointPolicy("/health", public=True))
    rbac.add_policy(EndpointPolicy("/api/v1/users", method="GET", required_roles={"admin", "viewer", "editor"}))
    rbac.add_policy(EndpointPolicy("/api/v1/users", method="POST", required_roles={"admin"}))
    rbac.add_policy(EndpointPolicy("/api/v1/admin/*", required_roles={"admin"}))
    rbac.add_policy(EndpointPolicy("/api/v1/content/*", method="GET", required_roles={"viewer", "editor", "admin"}))
    rbac.add_policy(EndpointPolicy("/api/v1/content/*", method="PUT", required_roles={"editor", "admin"}))

    return rbac


if __name__ == "__main__":
    print("RBAC Engine Demo")
    print("=" * 50)

    rbac = build_demo_rbac()

    test_cases = [
        (["viewer"], "/health", "GET"),
        (["viewer"], "/api/v1/users", "GET"),
        (["viewer"], "/api/v1/users", "POST"),
        (["admin"], "/api/v1/users", "POST"),
        (["editor"], "/api/v1/content/article-1", "PUT"),
        (["viewer"], "/api/v1/content/article-1", "PUT"),
        (["viewer"], "/api/v1/admin/dashboard", "GET"),
        (["admin"], "/api/v1/admin/dashboard", "GET"),
    ]

    for roles, path, method in test_cases:
        result = rbac.authorize(roles, path, method)
        status = "✓ ALLOW" if result.allowed else "✗ DENY "
        print(f"  {status}  roles={roles!s:<20s}  {method:4s} {path:<35s}  {result.reason}")
