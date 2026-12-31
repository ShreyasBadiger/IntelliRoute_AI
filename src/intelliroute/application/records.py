"""The per-request routing record (data-model.md §2.11; spec FR-007).

The application layer assembles it; the request middleware finalizes its latency and emits it as
the single `routing_decision` event (research R20). It never holds prompt or response content,
keys, credentials, or the client's `user` value.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from intelliroute.application.retry import ExecutionOutcome
from intelliroute.domain.explanation import format_cost
from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.routing_types import ClassificationResult, RoutingDecision, TokenUsage
from intelliroute.domain.types import (
    BillingTier,
    Capability,
    Classification,
    DecidingFactor,
    ExclusionReason,
    ExecutionStatus,
    Provider,
    ProviderExecutionStatus,
)

FREE_COST = "0.000000"


def usage_cost(model: ModelDefinition, usage: TokenUsage | None) -> str | None:
    """Usage-based USD cost, six decimals; free models never cost anything (spec FR-007.1, M1)."""
    if usage is None:
        return None
    if model.billing is BillingTier.FREE:
        return FREE_COST
    per_mtok = (
        Decimal(usage.prompt_tokens) * model.input_price_per_mtok
        + Decimal(usage.completion_tokens) * model.output_price_per_mtok
    )
    return format_cost(per_mtok.scaleb(-6))


@dataclass
class RoutingRecord:
    request_id: str
    client_id: str
    status: ExecutionStatus
    requested_model: str = ""
    classification: Classification | None = None
    matched_rules: tuple[str, ...] | None = None
    required_capabilities: frozenset[Capability] | None = None
    selected_model: str | None = None
    provider: Provider | None = None
    deciding_factor: DecidingFactor | None = None
    routing_reason: str | None = None
    excluded_counts: Mapping[ExclusionReason, int] | None = None
    policy_restricted_count: int | None = None
    attempts: int = 0
    provider_execution_status: ProviderExecutionStatus = ProviderExecutionStatus.NOT_EXECUTED
    provider_status_code: int | None = None
    latency_ms: float = 0.0
    provider_latency_ms: float = 0.0
    overhead_ms: float = 0.0
    usage: TokenUsage | None = None
    estimated_cost_usd: str | None = None

    @classmethod
    def minimal(
        cls, request_id: str, client_id: str, status: ExecutionStatus, requested_model: str = ""
    ) -> RoutingRecord:
        """For authenticated requests that fail before (or outside) the service."""
        return cls(
            request_id=request_id,
            client_id=client_id,
            status=status,
            requested_model=requested_model,
        )

    def apply_classification(
        self, classification: ClassificationResult, required: frozenset[Capability]
    ) -> None:
        self.classification = classification.classification
        self.matched_rules = classification.matched_rules
        self.required_capabilities = required

    def apply_decision(self, decision: RoutingDecision) -> None:
        self.apply_classification(decision.classification, decision.required_capabilities)
        self.selected_model = decision.selected.model_id
        self.provider = decision.selected.provider
        self.deciding_factor = decision.deciding_factor
        self.routing_reason = decision.reason
        self.excluded_counts = dict(decision.excluded_counts)
        self.policy_restricted_count = decision.policy_restricted_count

    def apply_execution(self, outcome: ExecutionOutcome) -> None:
        self.attempts = outcome.attempts
        self.provider_execution_status = outcome.provider_execution_status
        self.provider_status_code = outcome.provider_status_code
        self.provider_latency_ms = outcome.provider_phase_ms

    # --- middleware hook (FinalizableRecord) ---------------------------------------------------

    def finalize(self, latency_ms: float) -> dict[str, Any]:
        self.latency_ms = latency_ms
        self.overhead_ms = latency_ms - self.provider_latency_ms
        return self.to_log_dict()

    # --- projections ---------------------------------------------------------------------------

    def to_log_dict(self) -> dict[str, Any]:
        """The operator view: allowlisted fields only, JSON-serializable, no content or secrets."""
        log: dict[str, Any] = {
            "request_id": self.request_id,
            "client_id": self.client_id,
            "requested_model": self.requested_model,
        }
        optional: dict[str, Any] = {
            "classification": _value(self.classification),
            "matched_rules": list(self.matched_rules) if self.matched_rules is not None else None,
            "required_capabilities": _capabilities(self.required_capabilities),
            "selected_model": self.selected_model,
            "provider": _value(self.provider),
            "deciding_factor": _value(self.deciding_factor),
            "routing_reason": self.routing_reason,
            "excluded_counts": (
                {reason.value: count for reason, count in self.excluded_counts.items()}
                if self.excluded_counts is not None
                else None
            ),
            "policy_restricted_count": self.policy_restricted_count,
        }
        log.update({k: v for k, v in optional.items() if v is not None})
        log.update(
            attempts=self.attempts,
            provider_execution_status=self.provider_execution_status.value,
            latency_ms=self.latency_ms,
            provider_latency_ms=self.provider_latency_ms,
            overhead_ms=self.overhead_ms,
            status=self.status.value,
        )
        if self.provider_status_code is not None:
            log["provider_status_code"] = self.provider_status_code
        if self.usage is not None:
            log["usage"] = _usage(self.usage)
        if self.estimated_cost_usd is not None:
            log["estimated_cost_usd"] = self.estimated_cost_usd
        return log

    def to_client_metadata(self, latency_ms: float) -> dict[str, Any]:
        """The `intelliroute` body object (`RoutingMetadata`); `latency_ms` is provisional."""
        return {
            "request_id": self.request_id,
            "selected_model": self.selected_model,
            "provider": _value(self.provider),
            "classification": _value(self.classification),
            "required_capabilities": _capabilities(self.required_capabilities) or [],
            "deciding_factor": _value(self.deciding_factor),
            "routing_reason": self.routing_reason,
            "attempts": self.attempts,
            "latency_ms": latency_ms,
            "provider_latency_ms": self.provider_latency_ms,
            "estimated_cost_usd": self.estimated_cost_usd,
        }

    def headers(self) -> dict[str, str]:
        """`X-IntelliRoute-*` headers whose values are known (spec FR-007.3)."""
        values = {
            "X-IntelliRoute-Model": self.selected_model,
            "X-IntelliRoute-Provider": _value(self.provider),
            "X-IntelliRoute-Classification": _value(self.classification),
        }
        return {name: value for name, value in values.items() if value}


def _value(member: Any) -> str | None:
    return None if member is None else str(member.value)


def _capabilities(capabilities: frozenset[Capability] | None) -> list[str] | None:
    return None if capabilities is None else sorted(c.value for c in capabilities)


def _usage(usage: TokenUsage) -> dict[str, int]:
    return {
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
    }
