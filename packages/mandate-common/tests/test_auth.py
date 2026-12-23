from __future__ import annotations

from datetime import timedelta

import jwt
import pytest
from mandate_common.auth import AuthError, Principal, decode_token, issue_token
from mandate_common.domain import Role
from mandate_common.passwords import hash_password, verify_password
from mandate_common.settings import Settings

S = Settings(jwt_secret="x" * 40, tenant_id="t_default")
P = Principal(sub="u_mgr_na", role=Role.REGIONAL_MANAGER, region="NA", tenant_id="t_default", name="M")


def test_roundtrip_preserves_claims():
    p = decode_token(issue_token(P, settings=S), settings=S)
    assert (p.sub, p.role, p.region, p.tenant_id, p.typ) == (
        "u_mgr_na",
        Role.REGIONAL_MANAGER,
        "NA",
        "t_default",
        "access",
    )


def test_expired_token_rejected():
    tok = issue_token(P, ttl=timedelta(seconds=-1), settings=S)
    with pytest.raises(AuthError, match="expired"):
        decode_token(tok, settings=S)


def test_wrong_secret_and_tampering_rejected():
    tok = issue_token(P, settings=S)
    with pytest.raises(AuthError):
        decode_token(tok, settings=Settings(jwt_secret="y" * 40, tenant_id="t_default"))
    header, payload, sig = tok.split(".")
    forged = jwt.encode(
        {**jwt.decode(tok, options={"verify_signature": False}), "role": "finance_approver"},
        "z" * 40,
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        decode_token(forged, settings=S)
    with pytest.raises(AuthError):
        decode_token(f"{header}.{payload}.{sig[::-1]}", settings=S)


def test_alg_none_rejected():
    claims = jwt.decode(issue_token(P, settings=S), options={"verify_signature": False})
    unsigned = jwt.encode(claims, key=None, algorithm="none")
    with pytest.raises(AuthError):
        decode_token(unsigned, settings=S)


def test_wrong_audience_issuer_or_tenant_rejected():
    tok = issue_token(P, settings=S)
    with pytest.raises(AuthError):
        decode_token(tok, settings=Settings(jwt_secret="x" * 40, jwt_audience="other"))
    with pytest.raises(AuthError):
        decode_token(tok, settings=Settings(jwt_secret="x" * 40, jwt_issuer="other"))
    with pytest.raises(AuthError, match="tenant"):
        decode_token(tok, settings=Settings(jwt_secret="x" * 40, tenant_id="t_other"))


def test_unknown_role_claim_rejected():
    claims = jwt.decode(issue_token(P, settings=S), options={"verify_signature": False})
    tok = jwt.encode({**claims, "role": "superuser"}, "x" * 40, algorithm="HS256")
    with pytest.raises(AuthError, match="claims"):
        decode_token(tok, settings=S)


def test_short_secret_refused():
    with pytest.raises(RuntimeError):
        issue_token(P, settings=Settings(jwt_secret="short"))


def test_password_hash_verify():
    h = hash_password("s3cret!")
    assert h.startswith("scrypt$") and "s3cret" not in h
    assert verify_password("s3cret!", h)
    assert not verify_password("wrong", h)
    assert not verify_password("s3cret!", "garbage")
    assert hash_password("same") != hash_password("same")  # salted
