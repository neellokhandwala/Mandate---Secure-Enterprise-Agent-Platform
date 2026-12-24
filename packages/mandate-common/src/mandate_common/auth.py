"""JWT issuing and verification with Ed25519 (EdDSA).

agent-api signs with the private key. The MCP server (and agent-api) verify with public keys only, so a compromised
verifier cannot mint tokens. Every token carries a `kid` (key id = hash of the public key); verification accepts the
current public key and any keys listed in JWT_PREVIOUS_PUBLIC_KEYS, which allows key rotation without logging
everyone out.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, ValidationError

from mandate_common.domain import Role
from mandate_common.settings import Settings, get_settings

ALGORITHM = "EdDSA"
TokenType = Literal["access", "exec"]


class AuthError(Exception):
    """Raised for any invalid, expired or malformed token. Message is safe to show to clients."""


class Principal(BaseModel):
    sub: str
    role: Role
    region: str
    tenant_id: str
    name: str = ""
    typ: TokenType = "access"
    # Execution tokens only: the approval this token may execute, and who approved it.
    apr: str | None = None
    act: str | None = None


def _pem(value: str) -> bytes:
    value = value.strip()
    if not value:
        return b""
    if value.startswith("-----BEGIN"):
        return value.replace("\\n", "\n").encode()
    return base64.b64decode(value)


def key_id(public_pem: bytes) -> str:
    return hashlib.sha256(public_pem.strip()).hexdigest()[:16]


@lru_cache(maxsize=8)
def _private_key(raw: str) -> tuple[Ed25519PrivateKey, str]:
    key = serialization.load_pem_private_key(_pem(raw), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise RuntimeError("JWT_PRIVATE_KEY must be an Ed25519 private key")
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return key, key_id(public_pem)


@lru_cache(maxsize=8)
def _public_keys(current: str, previous: str) -> dict[str, Ed25519PublicKey]:
    keys: dict[str, Ed25519PublicKey] = {}
    for raw in [current, *previous.split(",")]:
        pem = _pem(raw)
        if not pem:
            continue
        key = serialization.load_pem_public_key(pem)
        if not isinstance(key, Ed25519PublicKey):
            raise RuntimeError("JWT public keys must be Ed25519 keys")
        keys[key_id(pem)] = key
    return keys


def issue_token(principal: Principal, ttl: timedelta | None = None, settings: Settings | None = None) -> str:
    s = settings or get_settings()
    raw = s.jwt_private_key.get_secret_value()
    if not raw:
        raise RuntimeError("JWT_PRIVATE_KEY is not configured for this service")
    key, kid = _private_key(raw)
    now = datetime.now(UTC)
    claims = {
        **principal.model_dump(exclude_none=True),
        "role": principal.role.value,
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": now + (ttl or timedelta(minutes=s.jwt_ttl_minutes)),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, key, algorithm=ALGORITHM, headers={"kid": kid})


def decode_token(token: str, settings: Settings | None = None) -> Principal:
    s = settings or get_settings()
    keys = _public_keys(s.jwt_public_key, s.jwt_previous_public_keys)
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthError("invalid token") from exc
    # The algorithm is fixed server-side; the header can only select which trusted public key to use.
    key = keys.get(str(header.get("kid", "")))
    if key is None or header.get("alg") != ALGORITHM:
        raise AuthError("invalid token")
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            audience=s.jwt_audience,
            issuer=s.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("token expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("invalid token") from exc
    try:
        principal = Principal.model_validate(claims)
    except ValidationError as exc:
        raise AuthError("invalid token claims") from exc
    if principal.tenant_id != s.tenant_id:
        raise AuthError("invalid tenant")
    return principal


def generate_keypair() -> tuple[str, str]:
    """New Ed25519 keypair as (private PEM base64, public PEM base64), one line each for .env files."""
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(private_pem).decode(), base64.b64encode(public_pem).decode()
