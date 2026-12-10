"""Per-brand API-key auth for B2B routes (D-030).

`BRAND_API_KEYS` maps brand ids to API keys. Brand-scoped routes (`POST /eligibility/check`)
REQUIRE a valid `X-API-Key` header and run as the matching brand; when `BRAND_API_KEYS` is
unset or empty the routes fail CLOSED with `403 brand_auth_not_configured` — a blank value
must never silently make the paid endpoint public (audit H3), so there is no implicit
`"dev"` brand anymore. The public B2C routes (`/ask`, `/locations`, `/usage`) stay
anonymous and always count as the `"b2c"` brand in the rate-limit keys, so B2B and B2C
traffic never collide (D-030).

Keys are compared in constant time ON BYTES: Starlette decodes header values as latin-1, so
`provided.encode("latin-1")` round-trips the raw header bytes exactly and never raises —
a non-ASCII key is a plain mismatch, never a `TypeError` 500 (audit H3). A missing or
unknown key is a single `401` with no hint about which brands exist.
"""

import secrets
from dataclasses import dataclass

from fastapi import HTTPException, Request

from app.config import get_settings


@dataclass(frozen=True)
class Brand:
    brand_id: str


def get_brand(http_request: Request) -> Brand:
    """Resolve the calling brand from `X-API-Key`: `403` when brand auth is not configured,
    `401` when the header is missing, unknown or non-ASCII."""
    keys = get_settings().brand_api_keys
    if not keys:
        # Fail closed (audit H3): an unset/empty BRAND_API_KEYS must not open the paid
        # B2B endpoint to everyone.
        raise HTTPException(status_code=403, detail="brand_auth_not_configured")
    # BYTES, not str (audit H3): Starlette decodes header values as latin-1, so encoding
    # back to latin-1 recovers the raw header bytes and never raises; a non-ASCII key is
    # a mismatch (401), not a TypeError (500). Same pattern as `app.ask.client_ip`.
    provided = http_request.headers.get("x-api-key", "").encode("latin-1")
    for brand_id, key in keys.items():
        if secrets.compare_digest(key.get_secret_value().encode("utf-8"), provided):
            return Brand(brand_id)
    raise HTTPException(status_code=401, detail="invalid_api_key")
