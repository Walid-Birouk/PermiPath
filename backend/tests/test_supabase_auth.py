"""Tests for `app.supabase_auth`: Supabase Bearer JWT verification against the project JWKS.

A real RSA keypair is generated per test (via `cryptography`, already a dependency through
`pyjwt[crypto]`); the JWKS fetch is stubbed, so no network is involved.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.supabase_auth import (
    JwksCache,
    decode_access_token,
    issuer_url,
    jwks_url,
    user_id_from_authorization,
)

SUPABASE_URL = "https://testproj.supabase.co"
USER_ID = "0f8d2c10-9b6a-4f0e-9c1d-2a3b4c5d6e7f"


def _b64u_uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return jwt.utils.base64url_encode(raw).decode()


def _public_jwk(private_key: Any, kid: str) -> dict[str, Any]:
    public = private_key.public_key()
    pem = public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    numbers = public.public_numbers()
    assert pem  # keep the PEM export honest; the JWK carries the numbers
    return {
        "kty": "RSA",
        "use": "sig",
        "kid": kid,
        "alg": "RS256",
        "n": _b64u_uint(numbers.n),
        "e": _b64u_uint(numbers.e),
    }


def _mint(
    private_key: Any,
    kid: str,
    *,
    sub: str = USER_ID,
    audience: str = "authenticated",
    issuer: str | None = None,
    expires_in_s: int = 3600,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(UTC)
    payload = {
        "sub": sub,
        "aud": audience,
        "iss": issuer if issuer is not None else issuer_url(SUPABASE_URL),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in_s)).timestamp()),
        "role": "authenticated",
    }
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def rsa_key() -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _cache_with(
    jwks_docs: list[dict[str, Any]],
    *,
    ttl_s: float = 3600.0,
    clock: Any = None,
) -> tuple[JwksCache, list[int]]:
    """A JwksCache whose fetcher serves `jwks_docs` in order and counts the calls."""
    calls: list[int] = []

    def fetcher(url: str) -> dict[str, Any]:
        assert url == jwks_url(SUPABASE_URL)
        calls.append(1)
        if len(calls) > len(jwks_docs):
            raise RuntimeError("JWKS endpoint down")
        return jwks_docs[min(len(calls), len(jwks_docs)) - 1]

    cache = JwksCache(
        jwks_url(SUPABASE_URL), ttl_s=ttl_s, fetcher=fetcher, clock=clock or (lambda: 0.0)
    )
    return cache, calls


def test_jwks_url_and_issuer_are_derived_from_supabase_url() -> None:
    assert jwks_url(SUPABASE_URL) == f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json"
    assert jwks_url(SUPABASE_URL + "/") == f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json"
    assert issuer_url(SUPABASE_URL) == f"{SUPABASE_URL}/auth/v1"


def test_valid_access_token_returns_sub(rsa_key: Any) -> None:
    cache, calls = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    token = _mint(rsa_key, "kid-1")
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    assert len(calls) == 1
    # The JWKS is cached: a second token with the same kid does not refetch.
    assert (
        decode_access_token(
            _mint(rsa_key, "kid-1", sub="other"), supabase_url=SUPABASE_URL, cache=cache
        )
        == "other"
    )
    assert len(calls) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"audience": "wrong-audience"},
        {"issuer": "https://evil.example/auth/v1"},
        {"expires_in_s": -120},  # already expired (beyond the 30 s leeway)
    ],
)
def test_invalid_claims_are_rejected(rsa_key: Any, kwargs: dict[str, Any]) -> None:
    cache, _ = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    token = _mint(rsa_key, "kid-1", **kwargs)
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) is None


def test_tampered_signature_is_rejected(rsa_key: Any) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cache, _ = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    token = _mint(other_key, "kid-1")  # signed with a different key
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) is None


def test_malformed_token_is_rejected(rsa_key: Any) -> None:
    cache, calls = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    assert decode_access_token("not-a-jwt", supabase_url=SUPABASE_URL, cache=cache) is None
    assert decode_access_token("", supabase_url=SUPABASE_URL, cache=cache) is None
    assert calls == []  # malformed before any JWKS fetch


def test_unknown_kid_forces_one_refetch_and_then_succeeds(rsa_key: Any) -> None:
    """Key rotation: an unknown `kid` triggers exactly one forced refetch (past the refetch
    throttle); the rotated-in key then verifies."""
    now = [0.0]
    cache, calls = _cache_with(
        [
            {"keys": [_public_jwk(rsa_key, "kid-old")]},
            {"keys": [_public_jwk(rsa_key, "kid-new")]},
        ],
        clock=lambda: now[0],
    )
    assert (
        decode_access_token(_mint(rsa_key, "kid-old"), supabase_url=SUPABASE_URL, cache=cache)
        == USER_ID
    )
    assert len(calls) == 1
    now[0] += 120.0  # past MIN_REFETCH_S: the forced refetch is allowed
    assert (
        decode_access_token(_mint(rsa_key, "kid-new"), supabase_url=SUPABASE_URL, cache=cache)
        == USER_ID
    )
    assert len(calls) == 2  # exactly one forced refetch


def test_repeated_unknown_kids_are_refetch_throttled(rsa_key: Any) -> None:
    """DoS bound: a flood of Bearer headers with random `kid`s must NOT turn into a fetch per
    request — unknown kids within MIN_REFETCH_S of the last attempt trigger no fetch."""
    now = [0.0]
    cache, calls = _cache_with(
        [{"keys": [_public_jwk(rsa_key, "kid-1")]}, {"keys": [_public_jwk(rsa_key, "kid-1")]}],
        clock=lambda: now[0],
    )
    assert (
        decode_access_token(_mint(rsa_key, "kid-1"), supabase_url=SUPABASE_URL, cache=cache)
        == USER_ID
    )
    assert len(calls) == 1
    for i in range(50):
        now[0] += 1.0  # each request 1 s later, all inside the 60 s throttle window
        assert (
            decode_access_token(
                _mint(rsa_key, f"random-{i}"), supabase_url=SUPABASE_URL, cache=cache
            )
            is None
        )
    assert len(calls) == 1  # no refetch for any of the 50 unknown kids
    now[0] += 120.0  # past the window: one more fetch is allowed, then throttled again
    assert (
        decode_access_token(_mint(rsa_key, "random-999"), supabase_url=SUPABASE_URL, cache=cache)
        is None
    )
    assert len(calls) == 2


def test_failed_fetch_is_retried_at_most_once_per_minute(rsa_key: Any) -> None:
    """Outage backoff: after a failed fetch, requests within the throttle window serve the
    stale cache without hammering the endpoint; the next attempt happens only after the
    window."""
    now = [0.0]
    # The fetcher raises once its documents are exhausted.
    cache, calls = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}], clock=lambda: now[0])
    token = _mint(rsa_key, "kid-1")
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    now[0] += 3600.0 + 10.0  # cache TTL expired -> a refetch is attempted and fails
    assert (
        decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    )  # stale served
    assert len(calls) == 2
    now[0] += 5.0  # inside the throttle window: no new attempt even though the TTL is stale
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    assert len(calls) == 2


def test_es256_tokens_verify() -> None:
    """ES256 (the current Supabase signing alg) works alongside RS256."""
    from cryptography.hazmat.primitives.asymmetric import ec

    ec_key = ec.generate_private_key(ec.SECP256R1())
    numbers = ec_key.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "use": "sig",
        "kid": "ec-kid",
        "alg": "ES256",
        "crv": "P-256",
        "x": _b64u_uint(numbers.x),
        "y": _b64u_uint(numbers.y),
    }
    cache, _ = _cache_with([{"keys": [jwk]}])
    now = datetime.now(UTC)
    payload = {
        "sub": USER_ID,
        "aud": "authenticated",
        "iss": issuer_url(SUPABASE_URL),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "role": "authenticated",
    }
    token = jwt.encode(payload, ec_key, algorithm="ES256", headers={"kid": "ec-kid"})
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID


def test_hs256_alg_confusion_is_rejected(rsa_key: Any) -> None:
    """Algorithm confusion: an HS256 token signed with the RSA PUBLIC key as HMAC secret must
    be rejected (the algorithms allowlist excludes HS256). The token is crafted by hand
    because pyjwt refuses to mint an HS256 token with an asymmetric key."""
    import base64
    import hashlib
    import hmac as hmac_mod
    import json

    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    public_pem = rsa_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    cache, _ = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    now = datetime.now(UTC)

    def b64u(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = {"alg": "HS256", "typ": "JWT", "kid": "kid-1"}
    payload = {
        "sub": USER_ID,
        "aud": "authenticated",
        "iss": issuer_url(SUPABASE_URL),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    signing = f"{b64u(json.dumps(header).encode())}.{b64u(json.dumps(payload).encode())}"
    signature = hmac_mod.new(public_pem, signing.encode(), hashlib.sha256).digest()
    token = f"{signing}.{b64u(signature)}"
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) is None


def test_token_without_sub_is_rejected(rsa_key: Any) -> None:
    cache, _ = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    now = datetime.now(UTC)
    payload = {
        "aud": "authenticated",
        "iss": issuer_url(SUPABASE_URL),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    token = jwt.encode(payload, rsa_key, algorithm="RS256", headers={"kid": "kid-1"})
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) is None


def test_expired_cache_refetches(rsa_key: Any) -> None:
    now = [1000.0]

    def clock() -> float:
        return now[0]

    cache, calls = _cache_with(
        [
            {"keys": [_public_jwk(rsa_key, "kid-1")]},
            {"keys": [_public_jwk(rsa_key, "kid-1")]},
        ],
        ttl_s=60.0,
        clock=clock,
    )
    assert (
        decode_access_token(_mint(rsa_key, "kid-1"), supabase_url=SUPABASE_URL, cache=cache)
        == USER_ID
    )
    now[0] += 120.0  # past the TTL
    assert (
        decode_access_token(_mint(rsa_key, "kid-1"), supabase_url=SUPABASE_URL, cache=cache)
        == USER_ID
    )
    assert len(calls) == 2


def test_stale_cache_is_served_when_the_jwks_endpoint_is_down(rsa_key: Any) -> None:
    cache, calls = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    token = _mint(rsa_key, "kid-1")
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    now = [100.0]
    cache._clock = lambda: now[0]
    now[0] += 7200.0  # cache expired; the next fetch raises (fetcher exhausted)
    assert decode_access_token(token, supabase_url=SUPABASE_URL, cache=cache) == USER_ID
    assert len(calls) == 2  # the failed refetch was attempted, then the stale key served


def test_user_id_from_authorization_header_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        assert user_id_from_authorization(None) is None
        assert user_id_from_authorization("") is None
        assert user_id_from_authorization("Basic abc") is None
        assert user_id_from_authorization("Bearer") is None
        # SUPABASE_URL unset: a presented token is unverifiable -> anonymous, never an error.
        assert user_id_from_authorization("Bearer some.jwt") is None
    finally:
        get_settings.cache_clear()


def test_user_id_from_authorization_verifies_against_the_project_jwks(
    rsa_key: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    get_settings.cache_clear()
    cache, _ = _cache_with([{"keys": [_public_jwk(rsa_key, "kid-1")]}])
    monkeypatch.setattr("app.supabase_auth.get_jwks_cache", lambda url: cache)
    try:
        token = _mint(rsa_key, "kid-1")
        assert user_id_from_authorization(f"Bearer {token}") == USER_ID
        assert user_id_from_authorization("Bearer garbage") is None
        assert user_id_from_authorization(None) is None
    finally:
        get_settings.cache_clear()
