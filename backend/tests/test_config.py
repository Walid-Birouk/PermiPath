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
    override defaults (an empty secret or endpoint would be used otherwise). The same
    `env_ignore_empty` mechanism on `PisteSettings` is covered in `test_legifrance_client.py`."""
    monkeypatch.setenv("IP_HASH_SECRET", "")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("TRACING_MODE", "")
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings.ip_hash_secret is None
    assert settings.langfuse_public_key is None
    assert settings.tracing_mode == "off"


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


def test_typesafe_api_key_and_jev_disabled_loaded_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-040: TYPESAFE_API_KEY and JEV_ROUTER_DISABLED are loaded into Settings from env vars
    (and `.env` via pydantic-settings), so the Jev router activates without manual export."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "sk-test-123")
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "false")
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings.typesafe_api_key is not None
    assert settings.typesafe_api_key.get_secret_value() == "sk-test-123"
    assert settings.jev_router_disabled is False

    monkeypatch.setenv("JEV_ROUTER_DISABLED", "true")
    settings2 = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings2.jev_router_disabled is True


def test_jev_enabled_reads_settings_when_no_os_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-040: when TYPESAFE_API_KEY is only in Settings (from `.env`), `enabled()` is True."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("JEV_ROUTER_DISABLED", raising=False)
    monkeypatch.setenv("TYPESAFE_API_KEY", "from-dotenv")
    from app.config import get_settings

    get_settings.cache_clear()
    from rag.jev_router import enabled

    assert enabled() is True
    get_settings.cache_clear()


def test_supabase_url_is_loaded_and_trailing_slash_stripped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-044: SUPABASE_URL drives the backend's JWKS verification of Supabase Auth JWTs."""
    monkeypatch.setenv("SUPABASE_URL", "https://abc123.supabase.co/")
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings.supabase_url == "https://abc123.supabase.co"


def test_supabase_url_empty_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", "")
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/d")
    assert settings.supabase_url is None


def test_trust_forwarded_for_needs_no_local_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-044: accounts live in Supabase Auth, so TRUST_FORWARDED_FOR=true no longer requires
    a local AUTH_SECRET — forwarded headers are gated by INTERNAL_PROXY_SECRET instead."""
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    settings = Settings(
        _env_file=None, database_url="postgresql://u:p@h/d", trust_forwarded_for=True
    )
    assert settings.trust_forwarded_for is True
    assert settings.supabase_url is None
