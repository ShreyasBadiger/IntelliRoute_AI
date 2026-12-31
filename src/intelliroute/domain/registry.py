"""The immutable model registry (data-model.md §2.2 `ModelRegistry`)."""

from __future__ import annotations

from collections.abc import Iterable

from intelliroute.domain.models import ModelDefinition


class ModelRegistry:
    """Every configured model, sorted by `model_id`, so configuration order never affects routing.

    The registry may be empty. It is never changed after it is built.
    """

    __slots__ = ("_by_id", "_models", "_policies")

    def __init__(self, models: Iterable[ModelDefinition], policies: Iterable[str]) -> None:
        ordered = tuple(sorted(models, key=lambda m: m.model_id))
        by_id = {m.model_id: m for m in ordered}
        if len(by_id) != len(ordered):
            raise ValueError("ModelRegistry model ids must be unique")
        self._models = ordered
        self._by_id = by_id
        self._policies = frozenset(policies)

    @property
    def models(self) -> tuple[ModelDefinition, ...]:
        return self._models

    @property
    def policies(self) -> frozenset[str]:
        return self._policies

    def get(self, model_id: str) -> ModelDefinition | None:
        return self._by_id.get(model_id)

    def available_count(self) -> int:
        return sum(1 for m in self._models if m.available)

    def authorized_for(self, policies: Iterable[str]) -> tuple[ModelDefinition, ...]:
        """Models whose allowed policies intersect the caller's, in `model_id` order."""
        caller = frozenset(policies)
        return tuple(m for m in self._models if m.allowed_policies & caller)
