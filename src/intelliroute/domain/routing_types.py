"""Per-request domain entities (data-model.md §2.5–§2.9).

These carry no client `user` value and, apart from `RoutingRequest.user_texts` (used only for
keyword rules), no message content.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Literal

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.types import (
    Capability,
    Classification,
    DecidingFactor,
    ExclusionReason,
)


@dataclass(frozen=True)
class RoutingRequest:
    """The parts of a chat request the domain may see (data-model.md §2.5 `RoutingRequest`)."""

    requested_model: str
    user_texts: tuple[str, ...] = field(repr=False)
    text_part_chars: tuple[int, ...]
    message_count: int
    turn_count: int
    image_count: int
    has_tools: bool
    structured_output_requested: bool
    max_output_tokens: int | None

    def __post_init__(self) -> None:
        if any(c < 0 for c in self.text_part_chars):
            raise ValueError("RoutingRequest.text_part_chars values must be >= 0")
        object.__setattr__(self, "user_texts", tuple(self.user_texts))
        object.__setattr__(self, "text_part_chars", tuple(self.text_part_chars))

    @property
    def all_text_chars(self) -> int:
        return sum(self.text_part_chars)


@dataclass(frozen=True)
class ClassificationResult:
    """data-model.md §2.6."""

    classification: Classification
    matched_rules: tuple[str, ...]
    estimated_input_tokens: int


@dataclass(frozen=True)
class CandidateEvaluation:
    """data-model.md §2.7."""

    model_id: str
    eligible: bool
    exclusion: ExclusionReason | None
    priority: int | None
    estimated_cost_usd: Decimal | None


@dataclass(frozen=True)
class RoutingDecision:
    """A successful routing outcome (data-model.md §2.8 `RoutingDecision`).

    `policy_restricted_count` is operator-only and is never serialized to clients.
    """

    classification: ClassificationResult
    required_capabilities: frozenset[Capability]
    mode: Literal["auto", "explicit"]
    selected: ModelDefinition
    deciding_factor: DecidingFactor
    candidates: tuple[CandidateEvaluation, ...]
    considered_count: int
    excluded_counts: Mapping[ExclusionReason, int]
    policy_restricted_count: int
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "excluded_counts", MappingProxyType(dict(self.excluded_counts)))


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class AssistantMessage:
    """The provider's assistant message; content and tool calls are passed through unchanged."""

    role: str = "assistant"
    content: str | None = field(default=None, repr=False)
    tool_calls: tuple[Mapping[str, Any], ...] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ExecutionResult:
    """The result of one provider attempt (data-model.md §2.9 `ExecutionResult`)."""

    message: AssistantMessage
    finish_reason: str
    usage: TokenUsage | None
    attempt_latency_ms: float
    provider_response_id: str | None = None
