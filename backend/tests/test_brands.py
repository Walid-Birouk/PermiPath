"""Tests for the multi-brand surface (D-030): `BRAND_API_KEYS` parsing, `X-API-Key`
auth on `POST /eligibility/check`, comma-separated `CORS_ORIGINS` for multi-frontend support,
and `(brand, client IP)` rate-limit scoping so B2B and B2C traffic never collide.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.ask import get_agent, get_guard, get_query_logger
from app.config import Settings, get_settings
from app.eligibility import EligibilityEngine, get_eligibility_engine
from app.main import create_app
from rag.graph import Deps, build_graph
from tests.test_eligibility import CaptureGuard, make_deps, payload
from tests.test_graph import SHEET, SHEET_2, SUPPORTED, FakeAnswerer, FakeRetriever

QUESTION = "Quelle est la durée de la carte étudiant fictive pour Zorglub ?"

DB = "postgresql://u:p@h/d"


def settings(**env: str) -> Settings:
    return Settings.model_validate({"database_url": DB, **env})


# -------------------------------------------------------------------------------------------
# BRAND_API_KEYS parsing
# -------------------------------------------------------------------------------------------


def test_brand_api_keys_parse_comma_separated_pairs() -> None:
    parsed = settings(BRAND_API_KEYS="acme:k-acme, inrocks:k-inrocks").brand_api_keys
    assert set(parsed) == {"acme", "inrocks"}
    assert parsed["acme"].get_secret_value() == "k-acme"
    assert isinstance(parsed["inrocks"], SecretStr)


def test_brand_api_keys_default_to_empty() -> None:
    assert settings().brand_api_keys == {}
    assert settings(BRAND_API_KEYS="").brand_api_keys == {}


@pytest.mark.parametrize("value", ["justakey", "acme:", ":k-acme", "Acme:k-acme", "a,b"])
def test_brand_api_keys_reject_malformed_entries(value: str) -> None:
    with pytest.raises(ValidationError):
        settings(BRAND_API_KEYS=value)


# -------------------------------------------------------------------------------------------
# CORS_ORIGINS: comma-separated origins for multiple frontends (parsing covered in
# `test_config.py::test_cors_origins_accept_json_or_plain_urls`)
# -------------------------------------------------------------------------------------------


def test_cors_accepts_a_second_frontend_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", DB)
    monkeypatch.setenv("CORS_ORIGINS", "https://acme.app")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        preflight = client.options(
            "/ask",
            headers={"Origin": "https://acme.app", "Access-Control-Request-Method": "POST"},
        )
        assert preflight.headers["access-control-allow-origin"] == "https://acme.app"
        assert "x-api-key" in preflight.headers["access-control-allow-headers"].lower()
        unknown = client.options(
            "/ask",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in unknown.headers
    finally:
        get_settings.cache_clear()


# -------------------------------------------------------------------------------------------
# X-API-Key auth on /eligibility/check
# -------------------------------------------------------------------------------------------


@pytest.fixture
def keys_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DATABASE_URL", DB)
    monkeypatch.setenv("BRAND_API_KEYS", "acme:k-acme,inrocks:k-inrocks")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_app_client(logs: list[dict[str, Any]], guard: CaptureGuard) -> TestClient:
    application = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    application.dependency_overrides[get_agent] = lambda: graph.invoke
    application.dependency_overrides[get_query_logger] = lambda: logs.append
    application.dependency_overrides[get_guard] = lambda: guard
    application.dependency_overrides[get_eligibility_engine] = lambda: EligibilityEngine(
        make_deps()
    )
    return TestClient(application)


@pytest.fixture
def logs() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def guard() -> CaptureGuard:
    return CaptureGuard()


def test_missing_api_key_is_401_when_configured(
    keys_env: None, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    client = make_app_client(logs, guard)
    assert client.post("/eligibility/check", json=payload()).status_code == 401
    assert guard.seen == []  # refused before any guard counter or engine call


def test_invalid_api_key_is_401(
    keys_env: None, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    client = make_app_client(logs, guard)
    response = client.post("/eligibility/check", json=payload(), headers={"X-API-Key": "wrong"})
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_api_key"}


def test_valid_api_key_passes_and_scopes_the_brand(
    keys_env: None, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    client = make_app_client(logs, guard)
    response = client.post("/eligibility/check", json=payload(), headers={"X-API-Key": "k-inrocks"})
    assert response.status_code == 200
    # The rate-limit key is scoped by the brand resolved from the key, not "b2c"/"dev".
    # TestClient's peer host ("testclient") is not an IP, so client_ip canonicalizes to
    # "unknown" (candidates are validated, never returned raw).
    assert guard.seen == [("unknown", "inrocks")]
    assert logs[0]["eval_flags"]["brand_id"] == "inrocks"


def test_unset_keys_fail_closed_before_any_guard_or_engine_call(
    monkeypatch: pytest.MonkeyPatch, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    """Audit H3: an unset/empty BRAND_API_KEYS must never open the paid endpoint with an
    implicit "dev" brand — the route fails closed with 403 before any guard counter or
    engine call. (`app.brands.get_settings` is stubbed so a developer's real `.env`
    BRAND_API_KEYS cannot leak into the test.)"""
    from types import SimpleNamespace

    monkeypatch.setattr("app.brands.get_settings", lambda: SimpleNamespace(brand_api_keys={}))
    client = make_app_client(logs, guard)
    response = client.post("/eligibility/check", json=payload())
    assert response.status_code == 403
    assert response.json() == {"detail": "brand_auth_not_configured"}
    assert guard.seen == [] and logs == []


def test_non_ascii_api_key_is_401_not_500(
    keys_env: None, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    """Audit H3: the key comparison happens on BYTES (latin-1 round-trip of the raw header),
    so a non-ASCII X-API-Key is a plain 401 mismatch, never a TypeError 500. The header is
    sent as raw latin-1 bytes — what a real client puts on the wire and uvicorn decodes
    back with latin-1 (Starlette's header decoding)."""
    client = make_app_client(logs, guard)
    response = client.post(
        "/eligibility/check",
        json=payload(),
        headers=[(b"x-api-key", "clé-sécrète".encode("latin-1"))],
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_api_key"}
    assert guard.seen == []


def test_b2c_ask_stays_public_with_keys_configured(
    keys_env: None, logs: list[dict[str, Any]], guard: CaptureGuard
) -> None:
    client = make_app_client(logs, guard)
    # No X-API-Key: the public B2C endpoint still answers and counts as "b2c".
    response = client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert guard.seen == [("unknown", "b2c")]
