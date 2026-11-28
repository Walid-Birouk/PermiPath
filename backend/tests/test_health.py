import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import get_settings
from app.main import create_app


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
