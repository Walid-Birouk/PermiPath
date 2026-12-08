"""Per-brand API-key auth for B2B routes (Phase 3, D-030).

`BRAND_API_KEYS` maps brand ids to API keys. When it is configured, brand-scoped routes
(`POST /eligibility/check`) require a valid `X-API-Key` header and run as the matching brand;
when it is unset (local dev), the same routes run with `brand_id="dev"`. The public B2C routes
(`/ask`, `/locations`, `/usage`) stay anonymous and always count as the `"b2c"` brand in the
rate-limit keys, so B2B and B2C traffic never collide (D-030).

Keys are compared in constant time; a missing or unknown key is a single `401` with no hint
about which brands exist.
"""

import secrets
from dataclasses import dataclass

from fastapi import HTTPException, Request

from app.config import get_settings

BRAND_B2C = "b2c"
BRAND_DEV = "dev"


@dataclass(frozen=True)
class Brand:
    brand_id: str


def get_brand(http_request: Request) -> Brand:
    """Resolve the calling brand from `X-API-Key`; `401` when keys are configured and the
    header is missing or invalid."""
    keys = get_settings().brand_api_keys
    if not keys:
        return Brand(BRAND_DEV)
    provided = http_request.headers.get("x-api-key", "")
    if provided:
        for brand_id, key in keys.items():
            if secrets.compare_digest(key.get_secret_value(), provided):
                return Brand(brand_id)
    raise HTTPException(status_code=401, detail="invalid_api_key")
