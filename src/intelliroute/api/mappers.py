"""API request → domain inputs (spec FR-001.6, FR-001.8, FR-001.9; data-model.md §2.5).

Builds the routing view (`RoutingRequest`, counts only) and the execution view (`ProviderRequest`,
the messages and supported parameters) from one validated request. Counting uses the shared
`count_message_parts` (research R11) so mapping, mock usage and evaluation agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from intelliroute.api.errors import ImageLimitExceeded, MessageLimitExceeded
from intelliroute.api.schemas.chat import ChatCompletionRequest, ChatMessage
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.tokens import count_message_parts, select_max_output_tokens

# Forwarded to the provider when present; `stream` and `user` are never params (`user` has its
# own `ProviderRequest` field), and unknown fields were already dropped by the schema.
FORWARDED_PARAMS = frozenset(
    {
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "stop",
        "n",
        "seed",
        "presence_penalty",
        "frequency_penalty",
        "response_format",
        "tools",
        "tool_choice",
    }
)
STRUCTURED_FORMATS = frozenset({"json_object", "json_schema"})


@dataclass(frozen=True)
class RequestLimits:
    max_messages: int
    max_images: int


def _check_limits(messages: list[ChatMessage], limits: RequestLimits) -> None:
    if len(messages) > limits.max_messages:
        raise MessageLimitExceeded(limits.max_messages)
    images = 0
    for i, message in enumerate(messages):
        if not isinstance(message.content, list):
            continue
        for j, part in enumerate(message.content):
            if part.type == "image_url":
                images += 1
                if images > limits.max_images:
                    raise ImageLimitExceeded(limits.max_images, i, j)


def _message_dict(message: ChatMessage) -> dict[str, Any]:
    data = message.model_dump(exclude_none=True)
    data.setdefault("content", None)
    return data


def to_domain(
    chat: ChatCompletionRequest, limits: RequestLimits
) -> tuple[RoutingRequest, ProviderRequest]:
    _check_limits(chat.messages, limits)
    messages = tuple(_message_dict(m) for m in chat.messages)
    parts = count_message_parts(messages)
    response_format = chat.response_format
    routing = RoutingRequest(
        requested_model=chat.model,
        user_texts=parts.user_texts,
        text_part_chars=parts.text_part_chars,
        message_count=parts.message_count,
        turn_count=parts.turn_count,
        image_count=parts.image_count,
        has_tools=bool(chat.tools),
        structured_output_requested=(
            response_format is not None and response_format.type in STRUCTURED_FORMATS
        ),
        max_output_tokens=select_max_output_tokens(chat.max_completion_tokens, chat.max_tokens),
    )
    params = chat.model_dump(include=set(FORWARDED_PARAMS), exclude_none=True)
    return routing, ProviderRequest(messages=messages, params=params, user=chat.user)
