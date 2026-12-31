"""Domain errors (data-model.md §2.8 error table, §2.10 `ProviderError`).

Messages never carry provider text or any model id other than the one the caller requested.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from intelliroute.domain.types import Capability, ExclusionReason, ProviderErrorCategory

# `ProviderError.error_class` for a response with no choices or no message (research R12). The
# retry policy reports it as `ProviderExecutionStatus.malformed_response`.
MALFORMED_RESPONSE_ERROR_CLASS = "MalformedResponse"


class RoutingError(Exception):
    """Base class for the errors raised when routing fails (spec FR-005.2)."""


class NoAvailableModelsError(RoutingError):
    """Step 0: the registry has no available model."""

    def __init__(self) -> None:
        super().__init__("No models are configured or available.")


class ModelNotFoundError(RoutingError):
    """Step 1, explicit request: the model doesn't exist or the caller may not use it."""

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        super().__init__(f"The model '{model_id}' does not exist.")


class NoAuthorizedModelsError(RoutingError):
    """Step 1, automatic routing: the caller is authorized for no model."""

    def __init__(self) -> None:
        super().__init__("The caller is not authorized to use any model.")


class UnsupportedCapabilityError(RoutingError):
    """Step 2: no authorized model has every required capability."""

    def __init__(self, unsatisfied: frozenset[Capability]) -> None:
        self.unsatisfied = frozenset(unsatisfied)
        names = ", ".join(sorted(c.value for c in self.unsatisfied))
        super().__init__(f"No authorized model supports required capabilities: {names}")


class NoEligibleModelError(RoutingError):
    """Steps 3–5: authorized, capable models exist but none is currently eligible."""

    def __init__(self, excluded_counts: Mapping[ExclusionReason, int]) -> None:
        self.excluded_counts: Mapping[ExclusionReason, int] = MappingProxyType(
            dict(excluded_counts)
        )
        super().__init__("No eligible model is currently available for this request.")


class ProviderError(Exception):
    """Raised by a model executor (data-model.md §2.10 `ProviderError`).

    Carries only a category, an optional HTTP status, the exception class name, and an optional
    Retry-After; never the provider's message text.
    """

    def __init__(
        self,
        category: ProviderErrorCategory,
        error_class: str,
        status_code: int | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        if retry_after_s is not None and retry_after_s < 0:
            raise ValueError("ProviderError.retry_after_s must not be negative")
        self.category = category
        self.status_code = status_code
        self.error_class = error_class
        self.retry_after_s = retry_after_s
        status = "none" if status_code is None else str(status_code)
        super().__init__(f"Provider error: category={category.value}, status={status}")

    @property
    def retryable(self) -> bool:
        return self.category is not ProviderErrorCategory.PERMANENT
