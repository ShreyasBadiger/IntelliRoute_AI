"""Shared builders for routing tests (T037–T040, T045)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from pathlib import Path

import yaml

from intelliroute.domain.models import ClientContext, ModelDefinition, RoutingRules
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.types import AvailabilityReason, Capability, Classification, Provider
from intelliroute.infrastructure.config.loader import load_configuration
from intelliroute.infrastructure.config.settings import Settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

ALL_PRIORITIES = dict.fromkeys(Classification, 100)


def make_model(
    model_id: str,
    *,
    capabilities: Iterable[Capability] = (),
    priorities: Mapping[Classification, int] | None = None,
    policies: Iterable[str] = ("general",),
    available: bool = True,
    context_window: int = 8192,
    input_price: str = "0",
    output_price: str = "0",
) -> ModelDefinition:
    return ModelDefinition(
        model_id=model_id,
        provider=Provider.MOCK,
        provider_model=f"mock/{model_id}",
        capabilities=frozenset({Capability.CHAT, *capabilities}),
        context_window=context_window,
        input_price_per_mtok=Decimal(input_price),
        output_price_per_mtok=Decimal(output_price),
        available=available,
        availability_reason=(
            AvailabilityReason.ENABLED if available else AvailabilityReason.DISABLED_IN_CONFIG
        ),
        priorities=dict(ALL_PRIORITIES if priorities is None else priorities),
        allowed_policies=frozenset(policies),
        timeout_s=30.0,
    )


def make_request(
    *,
    model: str = "auto",
    text: str = "hello",
    turns: int = 1,
    tools: bool = False,
    images: int = 0,
    structured: bool = False,
    max_output_tokens: int | None = None,
) -> RoutingRequest:
    """A request of `turns` user messages, each containing `text`."""
    return RoutingRequest(
        requested_model=model,
        user_texts=(text,) * turns,
        text_part_chars=(len(text),) * turns,
        message_count=turns,
        turn_count=turns,
        image_count=images,
        has_tools=tools,
        structured_output_requested=structured,
        max_output_tokens=max_output_tokens,
    )


def client(*policies: str) -> ClientContext:
    return ClientContext(client_id="client-test", policies=frozenset(policies))


def load_test_config(
    models_file: Path = FIXTURES / "models.test.yaml",
) -> tuple[ModelRegistry, RoutingRules]:
    """The reference test registry and routing rules, loaded through the real loader."""
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        models_file=models_file,
        routing_file=FIXTURES / "routing.test.yaml",
        clients_file=FIXTURES / "clients.test.yaml",
    )
    loaded = load_configuration(settings, environ={})
    return loaded.registry, loaded.rules


def write_reversed_models_file(target: Path) -> Path:
    """Copy of models.test.yaml with the model entries in reverse order (spec FR-005.4)."""
    document = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    document["models"] = list(reversed(document["models"]))
    target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return target
