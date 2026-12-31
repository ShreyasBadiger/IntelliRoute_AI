"""Deterministic, provider-independent token estimation (spec FR-005.7, research R4)."""

from __future__ import annotations

from typing import Protocol

from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest

CHARS_PER_TOKEN = 4
MESSAGE_OVERHEAD_TOKENS = 4
IMAGE_TOKENS = 85


class TokenEstimator(Protocol):
    """Estimates input tokens for a request; must be deterministic."""

    def estimate_input_tokens(self, request: RoutingRequest) -> int: ...


class HeuristicTokenEstimator:
    """⌈chars ÷ 4⌉ per text part, plus 4 per message, plus 85 per image part."""

    def estimate_input_tokens(self, request: RoutingRequest) -> int:
        text_tokens = sum(-(-chars // CHARS_PER_TOKEN) for chars in request.text_part_chars)
        return (
            text_tokens
            + MESSAGE_OVERHEAD_TOKENS * request.message_count
            + IMAGE_TOKENS * request.image_count
        )


def select_max_output_tokens(
    max_completion_tokens: int | None, max_tokens: int | None
) -> int | None:
    """`max_completion_tokens` takes precedence over `max_tokens` (data-model.md §2.5)."""
    return max_completion_tokens if max_completion_tokens is not None else max_tokens


def reserved_output_tokens(request: RoutingRequest, rules: RoutingRules) -> int:
    """The request's output limit, otherwise the configured default reserve."""
    if request.max_output_tokens is not None:
        return request.max_output_tokens
    return rules.default_output_reserve_tokens
