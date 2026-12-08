import pytest

from app.config import Settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgresql://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgres://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql+psycopg://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
    ],
)
def test_database_url_uses_psycopg_driver(raw: str, expected: str) -> None:
    assert Settings(database_url=raw).database_url == expected


def test_empty_values_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` lists optional variables with empty values; copied as is, they must not
    override defaults (an empty secret or endpoint would be used otherwise)."""
    from ingestion.legifrance.settings import PisteSettings

    monkeypatch.setenv("IP_HASH_SECRET", "")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("TRACING_MODE", "")
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings.ip_hash_secret is None
    assert settings.langfuse_public_key is None
    assert settings.tracing_mode == "off"
    monkeypatch.setenv("PISTE_OAUTH_URL", "")
    piste = PisteSettings(_env_file=None, client_id="i", client_secret="s")
    assert piste.endpoints().oauth_url.startswith("https://sandbox-oauth.piste.gouv.fr")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('["https://permipath.vercel.app"]', ["https://permipath.vercel.app"]),
        ("https://permipath.vercel.app", ["https://permipath.vercel.app"]),
        ("https://permipath.vercel.app/", ["https://permipath.vercel.app"]),
        ("https://a.app, https://b.app", ["https://a.app", "https://b.app"]),
        ('["https://a.app/", "http://localhost:3000"]', ["https://a.app", "http://localhost:3000"]),
    ],
)
def test_cors_origins_accept_json_or_plain_urls(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str]
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", raw)
    assert Settings(_env_file=None, database_url="postgresql://u:p@h/d").cors_origins == expected


def test_ask_returns_503_on_upstream_error_without_leaking_question(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from types import SimpleNamespace
    from typing import Any

    from fastapi import HTTPException

    from app.ask import AskRequest, CircuitBreaker, ask
    from app.limits import Admission

    class Allow:
        def admit(self, client_ip: str, *, brand: str = "b2c") -> Admission:
            return Admission("ok")

    def boom(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("secret-upstream-detail")

    fake_http = SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"))
    with caplog.at_level("ERROR"), pytest.raises(HTTPException) as exc_info:
        ask(
            AskRequest(question="Ma question sensible sur Zorglub ?"),
            fake_http,  # type: ignore[arg-type]
            agent=boom,
            query_logger=lambda _: None,
            guard=Allow(),
            breaker=CircuitBreaker(),
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "upstream_unavailable"
    assert exc_info.value.headers == {"Retry-After": "30"}
    assert "Zorglub" not in caplog.text
    assert "secret-upstream-detail" not in caplog.text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", []),
        ("naturalisation, family_reunification", ["naturalisation", "family_reunification"]),
        ('["naturalisation", "other_permit"]', ["naturalisation", "other_permit"]),
    ],
)
def test_enabled_topics_accepts_csv_or_json(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str]
) -> None:
    monkeypatch.setenv("ENABLED_TOPICS", raw)
    assert Settings(_env_file=None, database_url="postgresql://u:p@h/d").enabled_topics == expected
