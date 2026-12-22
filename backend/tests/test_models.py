"""`GET /models`: the catalog shared with the frontend (ids, providers, regions, default)."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import create_app


def _fake_settings(
    monkeypatch: pytest.MonkeyPatch, deepseek: bool, mistral: bool = True
) -> None:
    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(
            deepseek_api_key=SecretStr("ds-key") if deepseek else None,
            mistral_api_key=SecretStr("mi-key") if mistral else None,
        ),
    )


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_models_lists_catalog_with_region_tags(client: TestClient) -> None:
    body = client.get("/models").json()
    assert [m["id"] for m in body["models"]] == [
        "mistral-5-flash",
        "deepseek",
        "mistral-large-4-0",
        "zai-glm-5-3",
        "deepseek-v4-1-flash-1017",
    ]
    assert {m["id"]: m["region"] for m in body["models"]} == {
        "deepseek": "CN",
        "mistral-5-flash": "EU",
        "mistral-large-4-0": "EU",
        "zai-glm-5-3": "EU",
        "deepseek-v4-1-flash-1017": "EU",
    }
    assert {m["id"]: m["provider"] for m in body["models"]} == {
        "deepseek": "deepseek",
        "mistral-5-flash": "mistral",
        "mistral-large-4-0": "mistral",
        "zai-glm-5-3": "mistral",
        "deepseek-v4-1-flash-1017": "mistral",
    }


def test_models_defaults_to_mistral_5_flash_when_mistral_key_present(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for deepseek in (True, False):
        _fake_settings(monkeypatch, deepseek=deepseek, mistral=True)
        body = client.get("/models").json()
        assert body["default"] == "mistral-5-flash"
        defaults = [m["id"] for m in body["models"] if m["default"]]
        assert defaults == ["mistral-5-flash"]


def test_models_defaults_to_deepseek_without_mistral_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_settings(monkeypatch, deepseek=True, mistral=False)
    body = client.get("/models").json()
    assert body["default"] == "deepseek"
    defaults = [m["id"] for m in body["models"] if m["default"]]
    assert defaults == ["deepseek"]


def test_default_model_id_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models import default_model_id

    for mistral, deepseek, expected in (
        (True, True, "mistral-5-flash"),
        (True, False, "mistral-5-flash"),
        (False, True, "deepseek"),
        (False, False, "mistral-5-flash"),
    ):
        _fake_settings(monkeypatch, deepseek=deepseek, mistral=mistral)
        assert default_model_id() == expected


def test_models_response_schema_roundtrip() -> None:
    from app.models import ModelsResponse

    body: Any = {
        "default": "deepseek",
        "models": [
            {
                "id": "deepseek",
                "label": "DeepSeek Flash (DeepSeek API, China)",
                "provider": "deepseek",
                "region": "CN",
                "default": True,
            }
        ],
    }
    parsed = ModelsResponse.model_validate(body)
    assert parsed.models[0].region == "CN"
    assert parsed.models[0].default is True
