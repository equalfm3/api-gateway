"""JWT verification: signature check, claims validation, expiry.

Implements JWT token verification using HMAC-SHA256 signatures.
Validates standard claims (exp, iss, aud) and extracts custom claims.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from enum import Enum


class JWTError(Exception):
    """Base exception for JWT verification errors."""


class TokenExpired(JWTError):
    """Token has expired."""


class InvalidSignature(JWTError):
    """Token signature is invalid."""


class InvalidClaims(JWTError):
    """Token claims are invalid."""


@dataclass
class JWTConfig:
    """Configuration for JWT verification.

    Args:
        secret_key: HMAC secret key for signature verification.
        issuer: Expected token issuer (iss claim). None to skip check.
        audience: Expected audience (aud claim). None to skip check.
        clock_skew: Allowed clock skew in seconds for expiry check.
        algorithms: Allowed signing algorithms.
    """

    secret_key: str
    issuer: str | None = None
    audience: str | None = None
    clock_skew: int = 30
    algorithms: frozenset[str] = field(
        default_factory=lambda: frozenset({"HS256"})
    )


@dataclass
class JWTClaims:
    """Decoded and validated JWT claims.

    Args:
        sub: Subject (user identifier).
        iss: Issuer.
        aud: Audience.
        exp: Expiration timestamp.
        iat: Issued-at timestamp.
        roles: User roles extracted from custom claims.
        raw: All raw claims from the token payload.
    """

    sub: str
    iss: str
    aud: str
    exp: int
    iat: int
    roles: list[str]
    raw: dict


def _b64url_encode(data: bytes) -> str:
    """Base64url encode without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    """Base64url decode with padding restoration."""
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def _compute_signature(header_b64: str, payload_b64: str, secret: str) -> str:
    """Compute HMAC-SHA256 signature for a JWT.

    Args:
        header_b64: Base64url-encoded header.
        payload_b64: Base64url-encoded payload.
        secret: HMAC secret key.

    Returns:
        Base64url-encoded signature.
    """
    message = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return _b64url_encode(sig)


def create_token(
    sub: str,
    secret: str,
    roles: list[str] | None = None,
    issuer: str = "api-gateway",
    audience: str = "api-gateway",
    ttl_seconds: int = 3600,
    extra_claims: dict | None = None,
) -> str:
    """Create a signed JWT token.

    Args:
        sub: Subject (user identifier).
        secret: HMAC secret key.
        roles: User roles.
        issuer: Token issuer.
        audience: Token audience.
        ttl_seconds: Token time-to-live in seconds.
        extra_claims: Additional custom claims.

    Returns:
        Signed JWT string (header.payload.signature).
    """
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict = {
        "sub": sub,
        "iss": issuer,
        "aud": audience,
        "iat": now,
        "exp": now + ttl_seconds,
        "roles": roles or [],
    }
    if extra_claims:
        payload.update(extra_claims)

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode())
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode())
    signature = _compute_signature(header_b64, payload_b64, secret)

    return f"{header_b64}.{payload_b64}.{signature}"


def verify_token(token: str, config: JWTConfig) -> JWTClaims:
    """Verify a JWT token and extract claims.

    Checks signature, expiration, issuer, and audience.

    Args:
        token: JWT string (header.payload.signature).
        config: Verification configuration.

    Returns:
        Validated JWTClaims.

    Raises:
        InvalidSignature: If the signature doesn't match.
        TokenExpired: If the token has expired.
        InvalidClaims: If required claims are missing or invalid.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise JWTError("Token must have 3 parts (header.payload.signature)")

    header_b64, payload_b64, signature_b64 = parts

    # Verify header
    try:
        header = json.loads(_b64url_decode(header_b64))
    except (json.JSONDecodeError, Exception) as e:
        raise JWTError(f"Invalid header: {e}")

    alg = header.get("alg", "")
    if alg not in config.algorithms:
        raise JWTError(f"Unsupported algorithm: {alg}")

    # Verify signature
    expected_sig = _compute_signature(header_b64, payload_b64, config.secret_key)
    if not hmac.compare_digest(signature_b64, expected_sig):
        raise InvalidSignature("Token signature verification failed")

    # Decode payload
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except (json.JSONDecodeError, Exception) as e:
        raise JWTError(f"Invalid payload: {e}")

    # Validate expiration
    now = int(time.time())
    exp = payload.get("exp", 0)
    if now > exp + config.clock_skew:
        raise TokenExpired(f"Token expired at {exp}, current time is {now}")

    # Validate issuer
    if config.issuer and payload.get("iss") != config.issuer:
        raise InvalidClaims(f"Invalid issuer: {payload.get('iss')}")

    # Validate audience
    if config.audience and payload.get("aud") != config.audience:
        raise InvalidClaims(f"Invalid audience: {payload.get('aud')}")

    return JWTClaims(
        sub=payload.get("sub", ""),
        iss=payload.get("iss", ""),
        aud=payload.get("aud", ""),
        exp=exp,
        iat=payload.get("iat", 0),
        roles=payload.get("roles", []),
        raw=payload,
    )


if __name__ == "__main__":
    SECRET = "demo-secret-key-for-testing-only"

    print("JWT Authentication Demo")
    print("=" * 50)

    # Create tokens
    admin_token = create_token("admin-user", SECRET, roles=["admin", "user"])
    user_token = create_token("regular-user", SECRET, roles=["user"])
    expired_token = create_token("old-user", SECRET, ttl_seconds=-3600)

    config = JWTConfig(secret_key=SECRET, issuer="api-gateway", audience="api-gateway")

    print("\n1. Valid admin token:")
    claims = verify_token(admin_token, config)
    print(f"   Subject: {claims.sub}")
    print(f"   Roles: {claims.roles}")
    print(f"   Expires: {claims.exp}")

    print("\n2. Valid user token:")
    claims = verify_token(user_token, config)
    print(f"   Subject: {claims.sub}")
    print(f"   Roles: {claims.roles}")

    print("\n3. Expired token:")
    try:
        verify_token(expired_token, config)
    except TokenExpired as e:
        print(f"   Rejected: {e}")

    print("\n4. Tampered token:")
    tampered = admin_token[:-5] + "XXXXX"
    try:
        verify_token(tampered, config)
    except InvalidSignature as e:
        print(f"   Rejected: {e}")
