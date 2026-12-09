"""Supabase Auth JWT verification for `Authorization: Bearer <jwt>` headers (D-044).

The Next.js frontend (`@supabase/ssr`, cookie-based SSR) issues the tokens; this module
verifies them against the Supabase project's JWKS endpoint
`{SUPABASE_URL}/auth/v1/.well-known/jwks.json` with a process-local key cache (refreshed
on TTL expiry or an unknown `kid`), and maps the `sub` claim to the account user id used by
the two-tier rate limit (`app.limits`). No account PII is stored locally: Supabase Auth is
the system of record (AGENTS.md rule 5).

Any verification failure (malformed token, bad signature, expired, wrong issuer or
audience, unknown key) resolves to None: the request falls back to the anonymous tier —
fail closed, never a 500.
"""

import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx2
import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

log = logging.getLogger(__name__)

JWKS_PATH = "/auth/v1/.well-known/jwks.json"
JWKS_CACHE_TTL_S = 3600.0
MIN_REFETCH_S = 60.0
"""Minimum interval between any two JWKS fetches (success or failure): an unauthenticated
caller sending `Authorization: Bearer` headers with random `kid`s must not turn each request
into an outbound fetch (request amplifier), and an endpoint outage must not become a retry
storm — one fetch per minute maximum, whatever the trigger."""
FETCH_TIMEOUT_S = 10.0
ALLOWED_ALGORITHMS = ("RS256", "ES256")
"""Supabase signs access tokens with RS256 (legacy projects) or ES256 (current)."""
EXPECTED_AUDIENCE = "authenticated"
LEEWAY_S = 30


def jwks_url(supabase_url: str) -> str:
    return f"{supabase_url.rstrip('/')}{JWKS_PATH}"


def issuer_url(supabase_url: str) -> str:
    return f"{supabase_url.rstrip('/')}/auth/v1"


def _key_from_jwk(jwk: Mapping[str, Any]) -> Any:
    kty = jwk.get("kty")
    if kty == "RSA":
        return RSAAlgorithm.from_jwk(json.dumps(dict(jwk)))
    if kty == "EC":
        return ECAlgorithm.from_jwk(json.dumps(dict(jwk)))
    raise ValueError(f"unsupported JWK kty {kty!r}")


def fetch_jwks(url: str) -> dict[str, Any]:
    """Fetch the JWKS document (blocking, short timeout). Raises on any HTTP/parse error."""
    with httpx2.Client(timeout=FETCH_TIMEOUT_S) as client:
        response = client.get(url)
        response.raise_for_status()
        document = response.json()
    if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
        raise ValueError("malformed JWKS document")
    return document


class JwksCache:
    """Thread-safe JWKS key cache. Normal refresh: one fetch per `ttl_s`. A forced refetch
    happens on an unknown `kid` (key rotation) — but ALL fetches (timed, forced, retry after
    a failure) are throttled to one per `min_refetch_s`, and the network call runs OUTSIDE the
    lock so concurrent token verifications never queue behind it. On a failed fetch the stale
    keys stay in service (availability during a Supabase blip). `fetcher` and `clock` are
    injectable for tests."""

    def __init__(
        self,
        url: str,
        ttl_s: float = JWKS_CACHE_TTL_S,
        min_refetch_s: float = MIN_REFETCH_S,
        fetcher: Callable[[str], dict[str, Any]] = fetch_jwks,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url
        self._ttl_s = ttl_s
        self._min_refetch_s = min_refetch_s
        self._fetcher = fetcher
        self._clock = clock
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0
        """Last SUCCESSFUL fetch (drives the TTL)."""
        self._attempt_at: float | None = None
        """Last fetch ATTEMPT, success or failure (drives the refetch throttle)."""

    def _load(self, *, force: bool = False) -> None:
        now = self._clock()
        with self._lock:
            if self._keys and not force and now - self._fetched_at < self._ttl_s:
                return
            if self._attempt_at is not None and now - self._attempt_at < self._min_refetch_s:
                return  # throttled: serve the current (possibly stale) keys
            self._attempt_at = now
        # Network I/O outside the lock.
        document = self._fetcher(self._url)
        keys: dict[str, Any] = {}
        for jwk in document["keys"]:
            kid = jwk.get("kid")
            if not kid:
                continue
            try:
                keys[str(kid)] = _key_from_jwk(jwk)
            except Exception:
                log.warning("skipping unusable JWK kid=%s", kid)
        if not keys:
            raise ValueError("JWKS document has no usable keys")
        with self._lock:
            self._keys = keys
            self._fetched_at = self._clock()

    def key_for(self, kid: str | None) -> Any | None:
        """The verification key for `kid`, or None when unknown (the forced refetch on an
        unknown kid is throttled by `min_refetch_s`)."""
        if not kid:
            return None
        try:
            self._load()
        except Exception:
            log.exception("JWKS fetch failed")
        with self._lock:
            key = self._keys.get(kid)
        if key is None:
            try:
                self._load(force=True)  # unknown kid: the project may have rotated keys
            except Exception:
                log.exception("JWKS forced refetch failed")
            with self._lock:
                key = self._keys.get(kid)
        return key


_caches: dict[str, JwksCache] = {}
_caches_lock = threading.Lock()


def get_jwks_cache(url: str) -> JwksCache:
    """The process-wide cache for one JWKS URL (one per Supabase project)."""
    with _caches_lock:
        cache = _caches.get(url)
        if cache is None:
            cache = _caches[url] = JwksCache(url)
        return cache


def decode_access_token(
    token: str,
    *,
    supabase_url: str,
    cache: JwksCache | None = None,
) -> str | None:
    """Verify a Supabase access token and return its `sub` (the user id), or None on any
    failure (malformed, bad signature, expired, wrong issuer/audience, unknown key)."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return None
    cache = cache or get_jwks_cache(jwks_url(supabase_url))
    key = cache.key_for(header.get("kid"))
    if key is None:
        return None
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=list(ALLOWED_ALGORITHMS),
            audience=EXPECTED_AUDIENCE,
            issuer=issuer_url(supabase_url),
            leeway=LEEWAY_S,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        # Debug only: a misconfigured project shows up as "every token rejected", and the
        # error class says why — the token itself is never logged.
        log.debug("supabase access token rejected: %s", type(exc).__name__)
        return None
    sub = claims.get("sub")
    return sub if isinstance(sub, str) and sub else None


def user_id_from_authorization(header: str | None) -> str | None:
    """The Supabase user id (`sub`) behind an `Authorization: Bearer <jwt>` header; None when
    absent or unverifiable (the request then uses the anonymous tier). When `SUPABASE_URL`
    is not configured a presented token cannot be verified and is treated as anonymous."""
    if not header:
        return None
    scheme, separator, token = header.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return None
    from app.config import get_settings

    supabase_url = get_settings().supabase_url
    if supabase_url is None:
        log.warning("Authorization header present but SUPABASE_URL is unset; treating as anonymous")
        return None
    return decode_access_token(token.strip(), supabase_url=supabase_url)
