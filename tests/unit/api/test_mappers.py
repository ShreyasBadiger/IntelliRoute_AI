"""API-to-domain mapping (T064; spec FR-001.6, FR-001.8, FR-001.9; findings C2, L1)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from intelliroute.api.errors import ImageLimitExceeded, MessageLimitExceeded
from intelliroute.api.mappers import RequestLimits, to_domain
from intelliroute.api.schemas.chat import ChatCompletionRequest
from tests.support.eval_dataset import load_dataset, routing_request

LIMITS = RequestLimits(max_messages=256, max_images=0)
IMAGE = {"type": "image_url", "image_url": {"url": "https://example.invalid/a.png"}}


def parse(**payload: Any) -> ChatCompletionRequest:
    payload.setdefault("model", "auto")
    payload.setdefault("messages", [{"role": "user", "content": "hi"}])
    return ChatCompletionRequest.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize(("count", "ok"), [(256, True), (257, False)])
def test_message_limit(count: int, ok: bool) -> None:
    request = parse(messages=[{"role": "user", "content": "x"}] * count)
    if ok:
        to_domain(request, LIMITS)
        return
    with pytest.raises(MessageLimitExceeded) as info:
        to_domain(request, LIMITS)
    assert info.value.param == "messages"


def test_image_limit_zero_rejects_the_first_image_part() -> None:
    request = parse(
        messages=[{"role": "user", "content": [{"type": "text", "text": "look"}, IMAGE]}]
    )
    with pytest.raises(ImageLimitExceeded) as info:
        to_domain(request, LIMITS)
    assert info.value.param == "messages.0.content.1"


def test_image_limit_one_allows_one_image_and_points_at_the_second() -> None:
    limits = RequestLimits(max_messages=256, max_images=1)
    one = parse(messages=[{"role": "user", "content": [IMAGE, {"type": "text", "text": "what?"}]}])
    routing, _ = to_domain(one, limits)
    assert routing.image_count == 1
    two = parse(
        messages=[
            {"role": "user", "content": [IMAGE]},
            {"role": "user", "content": [{"type": "text", "text": "and"}, IMAGE]},
        ]
    )
    with pytest.raises(ImageLimitExceeded) as info:
        to_domain(two, limits)
    assert info.value.param == "messages.1.content.1"


def test_user_appears_only_in_the_provider_request() -> None:
    routing, provider = to_domain(parse(user="privacy-marker-123"), LIMITS)
    assert provider.user == "privacy-marker-123"
    assert "privacy-marker-123" not in repr(vars(routing))
    assert "user" not in provider.params


def test_user_texts_hold_only_user_role_text() -> None:
    request = parse(
        messages=[
            {"role": "system", "content": "Always analyze."},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": [{"type": "text", "text": "second"}]},
        ]
    )
    routing, _ = to_domain(request, LIMITS)
    assert routing.user_texts == ("first", "second")


def test_unknown_fields_never_reach_params_and_supported_ones_do() -> None:
    request = parse(
        temperature=0.3,
        max_tokens=50,
        stop=["END"],
        seed=4,
        tool_choice="auto",
        tools=[{"type": "function", "function": {"name": "f"}}],
        response_format={"type": "json_object"},
        stream=False,
        n=1,
        intelliroute={"spoof": True},
        logprobs=True,
    )
    _, provider = to_domain(request, LIMITS)
    assert provider.params == {
        "temperature": 0.3,
        "max_tokens": 50,
        "stop": ["END"],
        "seed": 4,
        "tool_choice": "auto",
        "tools": [{"type": "function", "function": {"name": "f"}}],
        "response_format": {"type": "json_object"},
        "n": 1,
    }


def test_each_request_gets_a_new_provider_request() -> None:
    request = parse()
    assert to_domain(request, LIMITS)[1] is not to_domain(request, LIMITS)[1]


# --- Phase 3 mapping (finding C2) -----------------------------------------------------------------


def test_text_part_chars_cover_every_role_and_content_shape() -> None:
    request = parse(
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "developer", "content": [{"type": "text", "text": "dev!"}]},
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "c", "type": "function", "function": {"name": "f"}}],
            },
            {"role": "tool", "content": "42", "tool_call_id": "c"},
        ]
    )
    routing, provider = to_domain(request, LIMITS)
    assert routing.text_part_chars == (3, 4, 5, 2)
    assert routing.message_count == 5
    assert routing.turn_count == 1
    assert provider.messages[3]["content"] is None
    assert provider.messages[3]["tool_calls"][0]["id"] == "c"


def test_image_url_parts_are_counted() -> None:
    limits = RequestLimits(max_messages=256, max_images=5)
    request = parse(
        messages=[{"role": "user", "content": [IMAGE, IMAGE, {"type": "text", "text": "two"}]}]
    )
    assert to_domain(request, limits)[0].image_count == 2


@pytest.mark.parametrize(
    ("max_completion_tokens", "max_tokens", "expected"),
    [(200, 500, 200), (None, 500, 500), (None, None, None)],
)
def test_max_output_tokens_precedence(
    max_completion_tokens: int | None, max_tokens: int | None, expected: int | None
) -> None:
    payload: dict[str, Any] = {}
    if max_completion_tokens is not None:
        payload["max_completion_tokens"] = max_completion_tokens
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    assert to_domain(parse(**payload), LIMITS)[0].max_output_tokens == expected


def test_structured_output_and_tools_signals() -> None:
    routing, _ = to_domain(
        parse(response_format={"type": "json_schema", "json_schema": {"name": "x"}}), LIMITS
    )
    assert routing.structured_output_requested
    routing, _ = to_domain(parse(response_format={"type": "text"}), LIMITS)
    assert not routing.structured_output_requested
    routing, _ = to_domain(parse(tools=[{"type": "function", "function": {"name": "f"}}]), LIMITS)
    assert routing.has_tools


def test_mapper_matches_the_shared_evaluation_helper() -> None:
    limits = RequestLimits(max_messages=256, max_images=0)
    _, entries = load_dataset()
    checked = 0
    for entry in entries:
        if entry.raw.get("images"):
            continue  # the dataset's `images` field is a test-only convenience
        payload: dict[str, Any] = {"model": "auto", "messages": entry.raw["messages"]}
        for key in ("response_format", "tools"):
            if entry.raw.get(key):
                payload[key] = entry.raw[key]
        routing, _ = to_domain(
            ChatCompletionRequest.model_validate_json(json.dumps(payload)), limits
        )
        assert routing == routing_request(entry), entry.id
        checked += 1
    assert checked >= 70
