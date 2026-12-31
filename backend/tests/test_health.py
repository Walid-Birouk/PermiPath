import logging

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import get_settings
from app.main import create_app
from app.retention import RetentionSummary


@pytest.fixture(autouse=True)
def _isolate_lifespan_retention(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep health/lifespan tests strictly offline: never touch live `.env` `DATABASE_URL`."""

    async def _noop_loop() -> None:
        return None

    monkeypatch.setattr(main, "api_engine", lambda: object())
    monkeypatch.setattr(main, "run_retention_pass", lambda _engine: RetentionSummary())
    monkeypatch.setattr(main, "retention_loop", _noop_loop)


def test_health_returns_ok() -> None:
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(main, "get_agent", lambda: calls.append("agent"))
    monkeypatch.setattr(main, "get_guard", lambda: calls.append("guard"))
    return calls


@pytest.fixture
def warm_start(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    monkeypatch.setenv("WARM_START", request.param)
    get_settings.cache_clear()
    request.addfinalizer(get_settings.cache_clear)


@pytest.mark.parametrize("warm_start", ["true"], indirect=True)
@pytest.mark.usefixtures("warm_start")
def test_warm_start_builds_agent_and_guard_before_serving(builds: list[str]) -> None:
    with TestClient(create_app()) as client:
        assert builds == ["agent", "guard"]
        assert client.get("/health").status_code == 200


@pytest.mark.parametrize("warm_start", ["false"], indirect=True)
@pytest.mark.usefixtures("warm_start")
def test_without_warm_start_nothing_is_built_at_startup(builds: list[str]) -> None:
    with TestClient(create_app()):
        assert builds == []


@pytest.mark.parametrize("warm_start", ["true"], indirect=True)
@pytest.mark.usefixtures("warm_start")
def test_warm_start_failure_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_key() -> None:
        raise RuntimeError("MISTRAL_API_KEY is not set")

    monkeypatch.setattr(main, "get_agent", missing_key)
    with pytest.raises(RuntimeError, match="MISTRAL_API_KEY"), TestClient(create_app()):
        pass


def test_startup_logs_effective_enabled_topics_and_fallback_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Startup logs the effective config (never secrets): enabled topics and, when set,
    the fallback answer model id (D-032/D-033 observability)."""
    monkeypatch.setenv("WARM_START", "false")
    monkeypatch.setenv("ENABLED_TOPICS", "naturalisation,family_reunification")
    monkeypatch.setenv("FALLBACK_ANSWER_MODEL", "deepseek")
    get_settings.cache_clear()
    try:
        with (
            caplog.at_level(logging.INFO, logger="uvicorn.error"),
            TestClient(create_app()),
        ):
            pass
        messages = [record.getMessage() for record in caplog.records]
        assert any(
            "enabled_topics" in m and "naturalisation,family_reunification" in m for m in messages
        )
        assert "fallback answer model enabled: deepseek" in messages
        assert not any("KEY" in m.upper() for m in messages)
    finally:
        get_settings.cache_clear()


def test_startup_logs_no_fallback_model_line_when_unset(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("WARM_START", "false")
    monkeypatch.setenv("FALLBACK_ANSWER_MODEL", "")
    get_settings.cache_clear()
    try:
        with (
            caplog.at_level(logging.INFO, logger="uvicorn.error"),
            TestClient(create_app()),
        ):
            pass
        messages = [record.getMessage() for record in caplog.records]
        assert any("enabled_topics" in m for m in messages)
        assert not any("fallback answer model" in m for m in messages)
    finally:
        get_settings.cache_clear()
