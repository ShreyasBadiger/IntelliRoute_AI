"""Eligibility steps 0–5 (spec FR-005.2, research R6–R8).

Automatic routing evaluates every registry model; an explicit request evaluates only the named
model after authorization, with no fallback. Restricted models are counted only in the
operator-only `policy_restricted_count`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoAuthorizedModelsError,
    NoAvailableModelsError,
    NoEligibleModelError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import AUTO_MODEL_ID, ClientContext, ModelDefinition
from intelliroute.domain.ranking import estimate_cost
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.routing_types import CandidateEvaluation
from intelliroute.domain.types import Capability, Classification, ExclusionReason


@dataclass(frozen=True)
class Eligibility:
    mode: Literal["auto", "explicit"]
    candidates: tuple[CandidateEvaluation, ...]
    considered_count: int
    excluded_counts: Mapping[ExclusionReason, int]
    policy_restricted_count: int

    @property
    def eligible(self) -> tuple[CandidateEvaluation, ...]:
        return tuple(c for c in self.candidates if c.eligible)


@dataclass(frozen=True)
class _Request:
    classification: Classification
    required: frozenset[Capability]
    input_tokens: int
    reserved_output: int


def evaluate_candidates(
    registry: ModelRegistry,
    client: ClientContext,
    requested_model: str,
    classification: Classification,
    required: frozenset[Capability],
    estimated_input_tokens: int,
    reserved_output: int,
) -> Eligibility:
    if registry.available_count() == 0:
        raise NoAvailableModelsError()
    request = _Request(classification, required, estimated_input_tokens, reserved_output)
    if requested_model == AUTO_MODEL_ID:
        return _evaluate_auto(registry, client, request)
    return _evaluate_explicit(registry, client, requested_model, request)


def _first_exclusion(
    model: ModelDefinition, request: _Request, *, check_priority: bool
) -> ExclusionReason | None:
    """Steps 2–5 in order; the first failing step is the recorded reason."""
    if not request.required <= model.capabilities:
        return ExclusionReason.MISSING_CAPABILITY
    if not model.available:
        return ExclusionReason.UNAVAILABLE
    if check_priority and request.classification not in model.priorities:
        return ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION
    if model.context_window < request.input_tokens + request.reserved_output:
        return ExclusionReason.CONTEXT_WINDOW_EXCEEDED
    return None


def _evaluation(
    model: ModelDefinition, exclusion: ExclusionReason | None, request: _Request
) -> CandidateEvaluation:
    eligible = exclusion is None
    return CandidateEvaluation(
        model_id=model.model_id,
        eligible=eligible,
        exclusion=exclusion,
        priority=model.priorities.get(request.classification),
        estimated_cost_usd=(
            estimate_cost(model, request.input_tokens, request.reserved_output)
            if eligible
            else None
        ),
    )


def _client_facing_counts(
    candidates: tuple[CandidateEvaluation, ...],
) -> Mapping[ExclusionReason, int]:
    counts = {
        reason: sum(1 for c in candidates if c.exclusion is reason)
        for reason in ExclusionReason
        if reason is not ExclusionReason.POLICY_RESTRICTED
    }
    return MappingProxyType({reason: n for reason, n in counts.items() if n})


def _evaluate_auto(
    registry: ModelRegistry, client: ClientContext, request: _Request
) -> Eligibility:
    authorized = registry.authorized_for(client.policies)
    if not authorized:
        raise NoAuthorizedModelsError()

    if not any(request.required <= m.capabilities for m in authorized):
        offered = frozenset().union(*(m.capabilities for m in authorized))
        # Name what no authorized model offers; if every capability exists somewhere but no
        # single model has them all, name the whole combination (research R6).
        raise UnsupportedCapabilityError((request.required - offered) or request.required)

    authorized_ids = {m.model_id for m in authorized}
    candidates = tuple(
        _evaluation(
            model,
            _first_exclusion(model, request, check_priority=True)
            if model.model_id in authorized_ids
            else ExclusionReason.POLICY_RESTRICTED,
            request,
        )
        for model in registry.models
    )
    excluded_counts = _client_facing_counts(candidates)
    if not any(c.eligible for c in candidates):
        raise NoEligibleModelError(excluded_counts)
    return Eligibility(
        mode="auto",
        candidates=candidates,
        considered_count=len(authorized),
        excluded_counts=excluded_counts,
        policy_restricted_count=len(registry.models) - len(authorized),
    )


def _evaluate_explicit(
    registry: ModelRegistry, client: ClientContext, model_id: str, request: _Request
) -> Eligibility:
    model = registry.get(model_id)
    if model is None or not model.allowed_policies & client.policies:
        # Identical for unknown and unauthorized ids, so existence is never disclosed (R8).
        raise ModelNotFoundError(model_id)

    missing = request.required - model.capabilities
    if missing:
        raise UnsupportedCapabilityError(missing)
    exclusion = _first_exclusion(model, request, check_priority=False)
    if exclusion is not None:
        raise NoEligibleModelError({exclusion: 1})
    return Eligibility(
        mode="explicit",
        candidates=(_evaluation(model, None, request),),
        considered_count=1,
        excluded_counts=MappingProxyType({}),
        policy_restricted_count=0,
    )
