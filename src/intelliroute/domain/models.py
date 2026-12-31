"""Entities loaded from configuration at startup (data-model.md §2.1, §2.3, §2.4).

All entities are frozen. Each one validates its own data-model.md constraints when it is built, so
an invalid object can't exist even if it is created outside the configuration loader.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import TypeVar

from intelliroute.domain.types import (
    AvailabilityReason,
    BillingTier,
    Capability,
    Classification,
    MockBehaviorKind,
    Provider,
)

IDENTIFIER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
# The `model` value that requests automatic routing (spec FR-001.2); no model may use it as its id.
AUTO_MODEL_ID = "auto"
PRIORITY_MIN = 0
PRIORITY_MAX = 1000
KEY_SHA256_BYTES = 32

K = TypeVar("K")
V = TypeVar("V")


def _frozen_mapping(values: Mapping[K, V]) -> Mapping[K, V]:
    return MappingProxyType(dict(values))


@dataclass(frozen=True)
class MockBehavior:
    """Simulated behavior of a `mock` provider model (data-model.md §2.1 `MockBehavior`)."""

    kind: MockBehaviorKind
    latency_ms: int = 0
    fixed_content: str | None = None
    retry_after_s: float | None = None

    def __post_init__(self) -> None:
        if self.latency_ms < 0:
            raise ValueError("MockBehavior.latency_ms must be >= 0")
        if self.fixed_content is not None and self.kind is not MockBehaviorKind.FIXED:
            raise ValueError("MockBehavior.fixed_content is only allowed with kind 'fixed'")
        if self.retry_after_s is not None:
            if self.kind is not MockBehaviorKind.RATE_LIMITED:
                raise ValueError(
                    "MockBehavior.retry_after_s is only allowed with kind 'rate_limited'"
                )
            if self.retry_after_s < 0:
                raise ValueError("MockBehavior.retry_after_s must be >= 0")


@dataclass(frozen=True)
class ExecutionTarget:
    """Infrastructure-only execution details; never serialized to clients."""

    api_key_env: str | None = None
    api_base: str | None = None
    mock: MockBehavior | None = None


@dataclass(frozen=True)
class ModelDefinition:
    """One routable model (data-model.md §2.1 `ModelDefinition`)."""

    model_id: str
    provider: Provider
    provider_model: str
    capabilities: frozenset[Capability]
    context_window: int
    input_price_per_mtok: Decimal
    output_price_per_mtok: Decimal
    available: bool
    availability_reason: AvailabilityReason
    priorities: Mapping[Classification, int]
    allowed_policies: frozenset[str]
    timeout_s: float
    billing: BillingTier = BillingTier.PAID
    execution: ExecutionTarget = field(default_factory=ExecutionTarget, repr=False)

    def __post_init__(self) -> None:
        if not IDENTIFIER_PATTERN.match(self.model_id):
            raise ValueError("ModelDefinition.model_id does not match the identifier pattern")
        if self.model_id == AUTO_MODEL_ID:
            raise ValueError("ModelDefinition.model_id 'auto' is reserved for automatic routing")
        if not self.provider_model:
            raise ValueError("ModelDefinition.provider_model must not be empty")
        if Capability.CHAT not in self.capabilities:
            raise ValueError("ModelDefinition.capabilities must include 'chat'")
        if self.context_window <= 0:
            raise ValueError("ModelDefinition.context_window must be > 0")
        if self.input_price_per_mtok < 0 or self.output_price_per_mtok < 0:
            raise ValueError("ModelDefinition prices must be >= 0")
        if not self.priorities:
            raise ValueError("ModelDefinition.priorities must not be empty")
        if any(not PRIORITY_MIN <= p <= PRIORITY_MAX for p in self.priorities.values()):
            raise ValueError("ModelDefinition.priorities values must be between 0 and 1000")
        if not self.allowed_policies:
            raise ValueError("ModelDefinition.allowed_policies must not be empty")
        if self.timeout_s <= 0:
            raise ValueError("ModelDefinition.timeout_s must be > 0")
        if self.available != (self.availability_reason is AvailabilityReason.ENABLED):
            raise ValueError("ModelDefinition.available must match availability_reason")
        # Mock models never bill anything; their synthetic prices only exercise cost ranking.
        if (
            self.billing is BillingTier.FREE
            and self.provider is not Provider.MOCK
            and (self.input_price_per_mtok != 0 or self.output_price_per_mtok != 0)
        ):
            raise ValueError("ModelDefinition with billing 'free' must have zero prices")
        object.__setattr__(self, "capabilities", frozenset(self.capabilities))
        object.__setattr__(self, "allowed_policies", frozenset(self.allowed_policies))
        object.__setattr__(self, "priorities", _frozen_mapping(self.priorities))


@dataclass(frozen=True)
class ApiClient:
    """A configured API client (data-model.md §2.3 `ApiClient`).

    `client_id` is also the tenant identifier for the single-organization MVP. Uniqueness of ids
    and hashes, and the existence of every policy, are checked by the configuration loader.
    """

    client_id: str
    key_sha256: bytes = field(repr=False)
    enabled: bool
    policies: frozenset[str]

    def __post_init__(self) -> None:
        if not IDENTIFIER_PATTERN.match(self.client_id):
            raise ValueError("ApiClient.client_id does not match the identifier pattern")
        if len(self.key_sha256) != KEY_SHA256_BYTES:
            raise ValueError("ApiClient.key_sha256 must be a 32-byte SHA-256 digest")
        object.__setattr__(self, "policies", frozenset(self.policies))


@dataclass(frozen=True)
class ClientContext:
    """The only client information handed to inner layers after authentication."""

    client_id: str
    policies: frozenset[str]


DEFAULT_CLASSIFICATION_CAPABILITIES: Mapping[Classification, frozenset[Capability]] = (
    MappingProxyType(
        {
            Classification.SIMPLE: frozenset(),
            Classification.MODERATE: frozenset(),
            Classification.STRUCTURED_EXTRACTION: frozenset({Capability.STRUCTURED_OUTPUT}),
            Classification.COMPLEX_REASONING: frozenset({Capability.ADVANCED_REASONING}),
        }
    )
)


def _check_keywords(name: str, keywords: tuple[str, ...]) -> None:
    if any(not k.strip() for k in keywords):
        raise ValueError(f"RoutingRules.{name} must not contain empty keywords")
    if any(k != k.lower() for k in keywords):
        raise ValueError(f"RoutingRules.{name} keywords must be lowercase")
    if len(set(keywords)) != len(keywords):
        raise ValueError(f"RoutingRules.{name} keywords must be unique")


@dataclass(frozen=True)
class RoutingRules:
    """Classification thresholds and keywords from routing.yaml (data-model.md §2.4)."""

    reasoning_keywords: tuple[str, ...]
    extraction_keywords: tuple[str, ...]
    moderate_min_tokens: int = 300
    moderate_min_turns: int = 3
    complex_min_tokens: int = 2000
    complex_min_turns: int = 8
    long_context_min_tokens: int = 32000
    default_output_reserve_tokens: int = 1024
    classification_capabilities: Mapping[Classification, frozenset[Capability]] = field(
        default_factory=lambda: DEFAULT_CLASSIFICATION_CAPABILITIES
    )

    def __post_init__(self) -> None:
        if not self.moderate_min_tokens < self.complex_min_tokens < self.long_context_min_tokens:
            raise ValueError(
                "RoutingRules requires moderate_min_tokens < complex_min_tokens"
                " < long_context_min_tokens"
            )
        if not self.moderate_min_turns < self.complex_min_turns:
            raise ValueError("RoutingRules requires moderate_min_turns < complex_min_turns")
        _check_keywords("reasoning_keywords", self.reasoning_keywords)
        _check_keywords("extraction_keywords", self.extraction_keywords)
        object.__setattr__(self, "reasoning_keywords", tuple(self.reasoning_keywords))
        object.__setattr__(self, "extraction_keywords", tuple(self.extraction_keywords))
        object.__setattr__(
            self,
            "classification_capabilities",
            _frozen_mapping(
                {c: frozenset(caps) for c, caps in self.classification_capabilities.items()}
            ),
        )
