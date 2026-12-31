"""`GET /v1/models` schemas (contracts/openapi.yaml `ModelList`, `ModelInfo`).

Never includes credential references, endpoints, or provider model strings.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from intelliroute.domain.models import ModelDefinition


class Pricing(BaseModel):
    input_per_mtok: str
    output_per_mtok: str


class ModelExtension(BaseModel):
    provider: str
    capabilities: list[str]
    context_window: int
    pricing: Pricing
    billing: Literal["free", "paid"]
    available: bool
    priorities: dict[str, int]


class ModelInfo(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str
    intelliroute: ModelExtension

    @classmethod
    def from_definition(cls, model: ModelDefinition, created: int) -> ModelInfo:
        return cls(
            id=model.model_id,
            created=created,
            owned_by=model.provider.value,
            intelliroute=ModelExtension(
                provider=model.provider.value,
                capabilities=sorted(c.value for c in model.capabilities),
                context_window=model.context_window,
                pricing=Pricing(
                    input_per_mtok=format(model.input_price_per_mtok, "f"),
                    output_per_mtok=format(model.output_price_per_mtok, "f"),
                ),
                billing=model.billing.value,
                available=model.available,
                priorities={c.value: p for c, p in model.priorities.items()},
            ),
        )


class ModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[ModelInfo]
