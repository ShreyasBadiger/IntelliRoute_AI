"""Dispatches each execution by the model's configured provider (research R11, spec NFR-014)."""

from __future__ import annotations

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.ports import ModelExecutor, ProviderRequest
from intelliroute.domain.routing_types import ExecutionResult
from intelliroute.domain.types import Provider


class CompositeExecutor:
    """`mock` → the mock executor; every other provider → the LiteLLM executor.

    Driven only by `ModelDefinition.provider`: no provider-specific branches, so a new provider
    needs configuration only.
    """

    def __init__(self, *, mock: ModelExecutor, litellm: ModelExecutor) -> None:
        self._mock = mock
        self._litellm = litellm

    async def execute(
        self, model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        executor = self._mock if model.provider is Provider.MOCK else self._litellm
        return await executor.execute(model, request, timeout_s)
