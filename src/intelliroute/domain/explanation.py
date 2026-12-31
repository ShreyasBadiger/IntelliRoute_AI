"""The deterministic routing reason (spec FR-005.5, data-model.md §2.8)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal

from intelliroute.domain.routing_types import CandidateEvaluation, ClassificationResult
from intelliroute.domain.types import Capability, DecidingFactor, ExclusionReason

COST_QUANTUM = Decimal("0.000001")
# Only steps 2–5 are client-facing; restricted models are never named or counted.
CLIENT_FACING_EXCLUSIONS = tuple(
    r for r in ExclusionReason if r is not ExclusionReason.POLICY_RESTRICTED
)


def format_cost(cost: Decimal) -> str:
    return format(cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


def build_reason(
    classification: ClassificationResult,
    required_capabilities: frozenset[Capability],
    considered_count: int,
    excluded_counts: Mapping[ExclusionReason, int],
    selected: CandidateEvaluation,
    deciding_factor: DecidingFactor,
) -> str:
    rules = ", ".join(classification.matched_rules)
    capabilities = ", ".join(sorted(c.value for c in required_capabilities))
    exclusions = ", ".join(
        f"{reason.value}={excluded_counts[reason]}"
        for reason in CLIENT_FACING_EXCLUSIONS
        if excluded_counts.get(reason, 0) > 0
    )
    explicit = deciding_factor is DecidingFactor.EXPLICIT_REQUEST
    priority = "n/a" if explicit or selected.priority is None else str(selected.priority)
    cost = format_cost(selected.estimated_cost_usd or Decimal(0))
    return (
        f"Classified as {classification.classification.value} ({rules});"
        f" required capabilities: {capabilities}."
        f" {considered_count} authorized candidate(s) considered;"
        f" excluded: {exclusions or 'none'}."
        f" Selected {selected.model_id} by {deciding_factor.value}"
        f" (priority {priority}, est. cost ${cost})."
    )
