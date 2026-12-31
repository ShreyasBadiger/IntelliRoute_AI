"""Deterministic, provider-independent token estimation (spec FR-005.7, research R4, R11).

`count_message_parts` is the single place that walks OpenAI-shaped messages; the API mapper, the
mock executor, and the evaluation helpers all reuse it (research R11, analysis finding L1).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest

CHARS_PER_TOKEN = 4
MESSAGE_OVERHEAD_TOKENS = 4
IMAGE_TOKENS = 85
USER_ROLE = "user"


@dataclass(frozen=True)
class MessageParts:
    """Per-request counts; same meaning as the data-model.md §2.5 `RoutingRequest` fields."""

    text_part_chars: tuple[int, ...]
    user_texts: tuple[str, ...]
    message_count: int
    turn_count: int
    image_count: int


def _parts(content: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(content, str):
        return ({"type": "text", "text": content},)
    if isinstance(content, Sequence):
        return (part for part in content if isinstance(part, Mapping))
    return ()


def text_parts(content: Any) -> tuple[str, ...]:
    """The text parts of one message's `content`, in order (string, list, or null content)."""
    return tuple(
        str(part.get("text", "")) for part in _parts(content) if part.get("type") == "text"
    )


def count_message_parts(messages: Sequence[Mapping[str, Any]]) -> MessageParts:
    """Count text and image parts across all roles; `tool_calls`, `name`, etc. are not counted."""
    text_part_chars: list[int] = []
    user_texts: list[str] = []
    image_count = 0
    turn_count = 0
    for message in messages:
        is_user = message.get("role") == USER_ROLE
        turn_count += is_user
        for part in _parts(message.get("content")):
            kind = part.get("type")
            if kind == "text":
                text = str(part.get("text", ""))
                text_part_chars.append(len(text))
                if is_user:
                    user_texts.append(text)
            elif kind == "image_url":
                image_count += 1
    return MessageParts(
        text_part_chars=tuple(text_part_chars),
        user_texts=tuple(user_texts),
        message_count=len(messages),
        turn_count=turn_count,
        image_count=image_count,
    )


def estimate_text_tokens(text: str) -> int:
    """⌈characters ÷ 4⌉, computed with integers only."""
    return -(-len(text) // CHARS_PER_TOKEN)


def estimate_tokens(text_part_chars: Iterable[int], message_count: int, image_count: int) -> int:
    """The FR-005.7 input estimate: ⌈chars ÷ 4⌉ per text part, + 4 per message, + 85 per image."""
    text_tokens = sum(-(-chars // CHARS_PER_TOKEN) for chars in text_part_chars)
    return text_tokens + MESSAGE_OVERHEAD_TOKENS * message_count + IMAGE_TOKENS * image_count


class TokenEstimator(Protocol):
    """Estimates input tokens for a request; must be deterministic."""

    def estimate_input_tokens(self, request: RoutingRequest) -> int: ...


class HeuristicTokenEstimator:
    """⌈chars ÷ 4⌉ per text part, plus 4 per message, plus 85 per image part."""

    def estimate_input_tokens(self, request: RoutingRequest) -> int:
        return estimate_tokens(request.text_part_chars, request.message_count, request.image_count)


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
