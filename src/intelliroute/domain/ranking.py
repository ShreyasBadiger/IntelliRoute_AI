"""Ranking, tie-breaks, and cost estimation (spec FR-005.3, FR-005.7, research R7)."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.routing_types import CandidateEvaluation
from intelliroute.domain.types import DecidingFactor


def estimate_cost(model: ModelDefinition, input_tokens: int, reserved_output: int) -> Decimal:
    """Exact USD cost; prices are per one million tokens (data-model.md §2.7)."""
    per_mtok = (
        Decimal(input_tokens) * model.input_price_per_mtok
        + Decimal(reserved_output) * model.output_price_per_mtok
    )
    return per_mtok.scaleb(-6)


def _sort_key(candidate: CandidateEvaluation) -> tuple[int, Decimal, str]:
    if candidate.priority is None or candidate.estimated_cost_usd is None:
        raise ValueError("eligible candidates must carry a priority and an estimated cost")
    return (-candidate.priority, candidate.estimated_cost_usd, candidate.model_id)


def rank(
    candidates: Iterable[CandidateEvaluation],
) -> tuple[CandidateEvaluation, DecidingFactor]:
    """Pick the best eligible candidate by `(-priority, cost, model_id)` and say why it won."""
    ordered = sorted((c for c in candidates if c.eligible), key=_sort_key)
    if not ordered:
        raise ValueError("rank() needs at least one eligible candidate")
    top = ordered[0]
    if len(ordered) == 1:
        return top, DecidingFactor.SINGLE_CANDIDATE
    top_priority, top_cost, _ = _sort_key(top)
    runner_priority, runner_cost, _ = _sort_key(ordered[1])
    if top_priority < runner_priority:
        return top, DecidingFactor.PRIORITY
    if top_cost < runner_cost:
        return top, DecidingFactor.COST_TIEBREAK
    return top, DecidingFactor.IDENTIFIER_TIEBREAK
