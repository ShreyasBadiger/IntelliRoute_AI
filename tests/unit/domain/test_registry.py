"""ModelRegistry behavior (T014; data-model.md §2.2)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.types import AvailabilityReason, Capability, Classification, Provider


def make_model(
    model_id: str, policies: tuple[str, ...] = ("general",), available: bool = True
) -> ModelDefinition:
    return ModelDefinition(
        model_id=model_id,
        provider=Provider.MOCK,
        provider_model=f"mock/{model_id}",
        capabilities=frozenset({Capability.CHAT}),
        context_window=8192,
        input_price_per_mtok=Decimal("0"),
        output_price_per_mtok=Decimal("0"),
        available=available,
        availability_reason=(
            AvailabilityReason.ENABLED if available else AvailabilityReason.DISABLED_IN_CONFIG
        ),
        priorities={Classification.SIMPLE: 100},
        allowed_policies=frozenset(policies),
        timeout_s=30.0,
    )


def test_registry_is_sorted_regardless_of_input_order() -> None:
    registry = ModelRegistry(
        [make_model("zeta"), make_model("alpha"), make_model("mid")], policies={"general"}
    )
    assert [m.model_id for m in registry.models] == ["alpha", "mid", "zeta"]


def test_empty_registry_is_valid() -> None:
    registry = ModelRegistry([], policies={"general"})
    assert registry.models == ()
    assert registry.available_count() == 0
    assert registry.authorized_for({"general"}) == ()


def test_available_count_ignores_unavailable_models() -> None:
    registry = ModelRegistry(
        [make_model("a"), make_model("b", available=False), make_model("c")], policies={"general"}
    )
    assert registry.available_count() == 2


def test_authorized_for_returns_intersecting_policies_in_sorted_order() -> None:
    registry = ModelRegistry(
        [
            make_model("z-internal", ("internal-only",)),
            make_model("b-general", ("general",)),
            make_model("a-both", ("general", "internal-only")),
            make_model("c-sensitive", ("sensitive-data",)),
        ],
        policies={"general", "internal-only", "sensitive-data"},
    )
    assert [m.model_id for m in registry.authorized_for({"internal-only"})] == [
        "a-both",
        "z-internal",
    ]
    assert [m.model_id for m in registry.authorized_for({"general", "sensitive-data"})] == [
        "a-both",
        "b-general",
        "c-sensitive",
    ]
    assert registry.authorized_for({"unknown"}) == ()


def test_get_returns_model_or_none() -> None:
    registry = ModelRegistry([make_model("alpha")], policies={"general"})
    assert registry.get("alpha") is not None
    assert registry.get("missing") is None


def test_duplicate_model_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="unique"):
        ModelRegistry([make_model("alpha"), make_model("alpha")], policies={"general"})


def test_model_definition_rejects_the_reserved_auto_id() -> None:
    with pytest.raises(ValueError, match="reserved for automatic routing"):
        make_model("auto")
    assert make_model("auto-fast").model_id == "auto-fast"
