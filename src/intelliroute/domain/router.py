"""The routing engine: steps a–h of plan.md §Routing workflow (spec FR-004, FR-005)."""

from __future__ import annotations

from intelliroute.domain.capabilities import resolve_required_capabilities
from intelliroute.domain.classification import RuleBasedClassifier
from intelliroute.domain.eligibility import evaluate_candidates
from intelliroute.domain.explanation import build_reason
from intelliroute.domain.models import ClientContext, RoutingRules
from intelliroute.domain.ranking import rank
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.routing_types import (
    ClassificationResult,
    RoutingDecision,
    RoutingRequest,
)
from intelliroute.domain.tokens import TokenEstimator, reserved_output_tokens
from intelliroute.domain.types import Capability, DecidingFactor


class RoutingEngine:
    """Deterministic model selection over an immutable registry; it holds no per-request state."""

    def __init__(self, registry: ModelRegistry, estimator: TokenEstimator | None = None) -> None:
        self._registry = registry
        self._classifier = RuleBasedClassifier(estimator)

    def analyze(
        self, request: RoutingRequest, rules: RoutingRules
    ) -> tuple[ClassificationResult, frozenset[Capability]]:
        """Classification and required capabilities (steps a–b); never raises a routing error."""
        classification = self._classifier.classify(request, rules)
        required = resolve_required_capabilities(
            classification.classification, request, classification.estimated_input_tokens, rules
        )
        return classification, required

    def route(
        self, request: RoutingRequest, client: ClientContext, rules: RoutingRules
    ) -> RoutingDecision:
        classification, required = self.analyze(request, rules)
        tokens = classification.estimated_input_tokens
        evaluation = evaluate_candidates(
            self._registry,
            client,
            request.requested_model,
            classification.classification,
            required,
            tokens,
            reserved_output_tokens(request, rules),
        )

        if evaluation.mode == "explicit":
            (chosen,) = evaluation.eligible
            factor = DecidingFactor.EXPLICIT_REQUEST
        else:
            chosen, factor = rank(evaluation.candidates)
        selected = self._registry.get(chosen.model_id)
        if selected is None:  # pragma: no cover - candidates always come from the registry
            raise LookupError(chosen.model_id)

        return RoutingDecision(
            classification=classification,
            required_capabilities=required,
            mode=evaluation.mode,
            selected=selected,
            deciding_factor=factor,
            candidates=evaluation.candidates,
            considered_count=evaluation.considered_count,
            excluded_counts=evaluation.excluded_counts,
            policy_restricted_count=evaluation.policy_restricted_count,
            reason=build_reason(
                classification,
                required,
                evaluation.considered_count,
                evaluation.excluded_counts,
                chosen,
                factor,
            ),
        )
