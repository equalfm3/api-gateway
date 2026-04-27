"""Auth middleware: extract token, verify, inject user context.

Provides a middleware pipeline that extracts JWT tokens from requests,
verifies them, checks RBAC permissions, and injects user context
for downstream handlers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .jwt_auth import (
    JWTClaims,
    JWTConfig,
    JWTError,
    InvalidClaims,
    InvalidSignature,
    TokenExpired,
    verify_token,
)
from .rbac import AuthorizationResult, RBACEngine


@dataclass
class Request:
    """Simplified HTTP request representation.

    Args:
        path: URL path.
        method: HTTP method.
        headers: Request headers (case-insensitive keys).
        body: Request body.
    """

    path: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def get_header(self, name: str) -> str | None:
        """Get a header value (case-insensitive).

        Args:
            name: Header name.

        Returns:
            Header value or None if not present.
        """
        name_lower = name.lower()
        for key, value in self.headers.items():
            if key.lower() == name_lower:
                return value
        return None


@dataclass
class Response:
    """Simplified HTTP response representation.

    Args:
        status_code: HTTP status code.
        body: Response body.
        headers: Response headers.
    """

    status_code: int = 200
    body: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class AuthContext:
    """Authentication context injected into the request pipeline.

    Args:
        authenticated: Whether the user is authenticated.
        claims: Verified JWT claims (None if not authenticated).
        authorization: RBAC authorization result.
        error: Error message if authentication/authorization failed.
    """

    authenticated: bool = False
    claims: JWTClaims | None = None
    authorization: AuthorizationResult | None = None
    error: str = ""


class AuthMiddleware:
    """Authentication and authorization middleware.

    Extracts JWT from the Authorization header, verifies it,
    checks RBAC permissions, and produces an AuthContext.

    Args:
        jwt_config: JWT verification configuration.
        rbac: RBAC engine for permission checks. None to skip RBAC.
        header_name: Header containing the token (default: Authorization).
        scheme: Authentication scheme prefix (default: Bearer).
    """

    def __init__(
        self,
        jwt_config: JWTConfig,
        rbac: RBACEngine | None = None,
        header_name: str = "Authorization",
        scheme: str = "Bearer",
    ) -> None:
        self._jwt_config = jwt_config
        self._rbac = rbac
        self._header_name = header_name
        self._scheme = scheme

    def _extract_token(self, request: Request) -> str | None:
        """Extract the JWT token from the request header.

        Args:
            request: The incoming request.

        Returns:
            The token string, or None if not present.
        """
        auth_header = request.get_header(self._header_name)
        if auth_header is None:
            return None
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0] != self._scheme:
            return None
        return parts[1]

    def authenticate(self, request: Request) -> AuthContext:
        """Authenticate a request and check authorization.

        Args:
            request: The incoming request.

        Returns:
            AuthContext with authentication and authorization results.
        """
        token = self._extract_token(request)
        if token is None:
            return AuthContext(error="Missing or malformed Authorization header")

        try:
            claims = verify_token(token, self._jwt_config)
        except TokenExpired as e:
            return AuthContext(error=f"Token expired: {e}")
        except InvalidSignature:
            return AuthContext(error="Invalid token signature")
        except InvalidClaims as e:
            return AuthContext(error=f"Invalid claims: {e}")
        except JWTError as e:
            return AuthContext(error=f"Authentication failed: {e}")

        context = AuthContext(authenticated=True, claims=claims)

        # Check RBAC if configured
        if self._rbac is not None:
            auth_result = self._rbac.authorize(
                claims.roles, request.path, request.method
            )
            context.authorization = auth_result
            if not auth_result.allowed:
                context.error = f"Forbidden: {auth_result.reason}"

        return context

    def process(self, request: Request) -> Response | None:
        """Process a request through the auth middleware.

        Returns None if the request is authorized (pass to next middleware).
        Returns a Response if the request should be rejected.

        Args:
            request: The incoming request.

        Returns:
            None if authorized, or an error Response.
        """
        context = self.authenticate(request)

        if not context.authenticated:
            return Response(
                status_code=401,
                body={"error": "Unauthorized", "detail": context.error},
            )

        if context.authorization and not context.authorization.allowed:
            return Response(
                status_code=403,
                body={"error": "Forbidden", "detail": context.error},
            )

        # Inject auth context into request headers for downstream use
        if context.claims:
            request.headers["X-User-ID"] = context.claims.sub
            request.headers["X-User-Roles"] = ",".join(context.claims.roles)

        return None  # Pass to next middleware


if __name__ == "__main__":
    from .jwt_auth import create_token
    from .rbac import EndpointPolicy, Permission, build_demo_rbac

    SECRET = "demo-secret-key-for-testing-only"

    print("Auth Middleware Demo")
    print("=" * 50)

    jwt_config = JWTConfig(secret_key=SECRET, issuer="api-gateway", audience="api-gateway")
    rbac = build_demo_rbac()
    middleware = AuthMiddleware(jwt_config, rbac=rbac)

    # Create test tokens
    admin_token = create_token("admin-user", SECRET, roles=["admin"])
    viewer_token = create_token("viewer-user", SECRET, roles=["viewer"])
    expired_token = create_token("old-user", SECRET, ttl_seconds=-3600)

    test_cases = [
        ("No token", Request(path="/api/v1/users", method="GET")),
        (
            "Admin GET /users",
            Request(
                path="/api/v1/users",
                method="GET",
                headers={"Authorization": f"Bearer {admin_token}"},
            ),
        ),
        (
            "Viewer POST /users",
            Request(
                path="/api/v1/users",
                method="POST",
                headers={"Authorization": f"Bearer {viewer_token}"},
            ),
        ),
        (
            "Admin POST /users",
            Request(
                path="/api/v1/users",
                method="POST",
                headers={"Authorization": f"Bearer {admin_token}"},
            ),
        ),
        (
            "Expired token",
            Request(
                path="/api/v1/users",
                method="GET",
                headers={"Authorization": f"Bearer {expired_token}"},
            ),
        ),
        (
            "Bad signature",
            Request(
                path="/api/v1/users",
                method="GET",
                headers={"Authorization": f"Bearer {admin_token[:-5]}XXXXX"},
            ),
        ),
    ]

    for label, request in test_cases:
        response = middleware.process(request)
        if response is None:
            user_id = request.headers.get("X-User-ID", "?")
            print(f"  ✓ PASS  {label:<30s}  → user={user_id}")
        else:
            print(f"  ✗ {response.status_code}   {label:<30s}  → {response.body.get('detail', '')}")
