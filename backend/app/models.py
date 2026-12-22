"""Model catalog shared with the frontend: ids, providers and hosting regions.

`GET /models` exposes the answer models the `/ask` endpoint accepts (`app.ask.AllowedModel`)
together with their provider and hosting region, so the UI and any client can show where
each model runs without hardcoding the list twice.
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from rag.answer import ANSWER_MODEL

router = APIRouter()

DEEPSEEK_MODEL_ID = "deepseek"
"""Catalog id of the direct DeepSeek API answerer (fallback default when only
`DEEPSEEK_API_KEY` is set)."""

Region = Literal["EU", "CN"]
Provider = Literal["deepseek", "mistral"]


class ModelInfo(BaseModel):
    """One selectable answer model."""

    id: str
    label: str
    provider: Provider
    region: Region = Field(description="Where the model is hosted: EU (Mistral API) or CN.")
    default: bool = Field(description="True for the id `/ask` currently defaults to.")


class ModelsResponse(BaseModel):
    default: str = Field(description="The id used when `/ask` gets no explicit model.")
    models: list[ModelInfo]


# Catalog order = selector order (mirrors the frontend's MODEL_IDS).
CATALOG: tuple[tuple[str, str, Provider, Region], ...] = (
    (
        "mistral-5-flash",
        "Mistral 5 Flash (Mistral API)",
        "mistral",
        "EU",
    ),
    (
        DEEPSEEK_MODEL_ID,
        "DeepSeek V4.1 Flash (DeepSeek API)",
        "deepseek",
        "CN",
    ),
    (
        "mistral-large-4-0",
        "Mistral Large 4 (Mistral API)",
        "mistral",
        "EU",
    ),
    (
        "zai-glm-5-3",
        "GLM 5.3 (Mistral API)",
        "mistral",
        "EU",
    ),
    (
        "deepseek-v4-1-flash-1017",
        "DeepSeek Flash (Mistral API)",
        "mistral",
        "EU",
    ),
)


def default_model_id() -> str:
    """The default answer model id: the Mistral EU default (`ANSWER_MODEL`, `mistral-5-flash`)
    whenever `MISTRAL_API_KEY` is set, else direct DeepSeek (`DEEPSEEK_MODEL_ID`) when
    `DEEPSEEK_API_KEY` is set."""
    from app.config import get_settings

    settings = get_settings()
    if settings.mistral_api_key is not None:
        return ANSWER_MODEL
    if settings.deepseek_api_key is not None:
        return DEEPSEEK_MODEL_ID
    return ANSWER_MODEL


@router.get("/models", response_model=ModelsResponse)
def models() -> ModelsResponse:
    default = default_model_id()
    return ModelsResponse(
        default=default,
        models=[
            ModelInfo(
                id=model_id,
                label=label,
                provider=provider,
                region=region,
                default=model_id == default,
            )
            for model_id, label, provider, region in CATALOG
        ],
    )
