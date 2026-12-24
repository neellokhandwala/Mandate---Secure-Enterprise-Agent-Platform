from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import timedelta

import jwt
import pytest
from mandate_common.auth import AuthError, Principal, decode_token, generate_keypair, issue_token
from mandate_common.domain import Role
from mandate_common.passwords import hash_password, verify_password
from mandate_common.settings import Settings

PRIV, PUB = generate_keypair()
PRIV2, PUB2 = generate_keypair()
S = Settings(_env_file=None, jwt_private_key=PRIV, jwt_public_key=PUB, tenant_id="t_default")
P = Principal(sub="u_mgr_na", role=Role.REGIONAL_MANAGER, region="NA", tenant_id="t_default", name="M")


def test_roundtrip_preserves_claims_and_sets_kid():
    tok = issue_token(P, settings=S)
    assert jwt.get_unverified_header(tok)["alg"] == "EdDSA" and jwt.get_unverified_header(tok)["kid"]
    p = decode_token(tok, settings=S)
    assert (p.sub, p.role, p.region, p.tenant_id, p.typ) == (
        "u_mgr_na",
        Role.REGIONAL_MANAGER,
        "NA",
        "t_default",
        "access",
    )


def test_verifier_needs_only_the_public_key():
    verifier = Settings(_env_file=None, jwt_public_key=PUB, tenant_id="t_default")
    assert decode_token(issue_token(P, settings=S), settings=verifier).sub == "u_mgr_na"
    with pytest.raises(RuntimeError, match="JWT_PRIVATE_KEY"):
        issue_token(P, settings=verifier)


def test_expired_token_rejected():
    with pytest.raises(AuthError, match="expired"):
        decode_token(issue_token(P, ttl=timedelta(seconds=-1), settings=S), settings=S)


def test_token_from_another_key_or_tampered_is_rejected():
    other = Settings(_env_file=None, jwt_private_key=PRIV2, jwt_public_key=PUB2, tenant_id="t_default")
    with pytest.raises(AuthError):
        decode_token(issue_token(P, settings=other), settings=S)
    header, payload, sig = issue_token(P, settings=S).split(".")
    forged_payload = (
        base64.urlsafe_b64encode(
            base64.urlsafe_b64decode(payload + "==").replace(b"regional_manager", b"finance_approver")
        )
        .rstrip(b"=")
        .decode()
    )
    with pytest.raises(AuthError):
        decode_token(f"{header}.{forged_payload}.{sig}", settings=S)


def test_algorithm_confusion_and_none_are_rejected():
    claims = jwt.decode(issue_token(P, settings=S), options={"verify_signature": False})
    kid = jwt.get_unverified_header(issue_token(P, settings=S))["kid"]

    # HS256 "signed" with the *public* key bytes (classic key-confusion attack), built by hand.
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = b64(json.dumps(claims).encode())
    sig = b64(hmac.new(base64.b64decode(PUB), f"{head}.{body}".encode(), hashlib.sha256).digest())
    with pytest.raises(AuthError):
        decode_token(f"{head}.{body}.{sig}", settings=S)
    with pytest.raises(AuthError):
        decode_token(jwt.encode(claims, key=None, algorithm="none", headers={"kid": kid}), settings=S)


def test_key_rotation_keeps_previous_tokens_valid_until_removed():
    old_token = issue_token(P, settings=S)
    rotated = Settings(
        _env_file=None, jwt_private_key=PRIV2, jwt_public_key=PUB2, jwt_previous_public_keys=PUB, tenant_id="t_default"
    )
    assert decode_token(old_token, settings=rotated).sub == "u_mgr_na"
    assert decode_token(issue_token(P, settings=rotated), settings=rotated).sub == "u_mgr_na"
    retired = Settings(_env_file=None, jwt_public_key=PUB2, tenant_id="t_default")
    with pytest.raises(AuthError):
        decode_token(old_token, settings=retired)


def test_wrong_audience_issuer_or_tenant_rejected():
    tok = issue_token(P, settings=S)
    with pytest.raises(AuthError):
        decode_token(tok, settings=S.model_copy(update={"jwt_audience": "other"}))
    with pytest.raises(AuthError):
        decode_token(tok, settings=S.model_copy(update={"jwt_issuer": "other"}))
    with pytest.raises(AuthError, match="tenant"):
        decode_token(tok, settings=S.model_copy(update={"tenant_id": "t_other"}))


def test_unknown_role_claim_rejected():
    from mandate_common.auth import _private_key

    claims = jwt.decode(issue_token(P, settings=S), options={"verify_signature": False})
    key, kid = _private_key(PRIV)
    tok = jwt.encode({**claims, "role": "superuser"}, key, algorithm="EdDSA", headers={"kid": kid})
    with pytest.raises(AuthError, match="claims"):
        decode_token(tok, settings=S)


def test_password_hash_verify():
    h = hash_password("s3cret!")
    assert h.startswith("scrypt$") and "s3cret" not in h
    assert verify_password("s3cret!", h)
    assert not verify_password("wrong", h)
    assert not verify_password("s3cret!", "garbage")
    assert hash_password("same") != hash_password("same")  # salted
