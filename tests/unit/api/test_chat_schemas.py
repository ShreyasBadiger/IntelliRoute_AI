"""Chat API schemas (T059; data-model §4 field rules, spec FR-001.6, FR-009.5)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from intelliroute.api.errors import describe_validation_error
from intelliroute.api.schemas.chat import ChatCompletionRequest

SECRET = "submitted-value-marker-8c2d"


def body(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"model": "auto", "messages": [{"role": "user", "content": "hi"}]}
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not ...}


def parse(payload: dict[str, Any]) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate_json(json.dumps(payload))


def rejected(payload: dict[str, Any] | str) -> tuple[str | None, str]:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    with pytest.raises(ValidationError) as info:
        ChatCompletionRequest.model_validate_json(raw)
    param, message = describe_validation_error(info.value)
    assert SECRET not in message
    return param, message


ACCEPTED: list[tuple[str, dict[str, Any]]] = [
    ("model", body(model="mock-general")),
    (
        "messages",
        body(messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]),
    ),
    ("stream", body(stream=False)),
    ("temperature", body(temperature=2)),
    ("top_p", body(top_p=0)),
    ("n", body(n=1)),
    ("max_tokens", body(max_tokens=1)),
    ("max_completion_tokens", body(max_completion_tokens=5)),
    (
        "response_format",
        body(response_format={"type": "json_schema", "json_schema": {"name": "x"}}),
    ),
    ("tools", body(tools=[{"type": "function", "function": {"name": "f"}}])),
    ("user", body(user="end-user-1")),
]


@pytest.mark.parametrize(("field", "payload"), ACCEPTED, ids=[a[0] for a in ACCEPTED])
def test_accepted_values(field: str, payload: dict[str, Any]) -> None:
    parse(payload)


REJECTED: list[tuple[str, dict[str, Any], str]] = [
    ("model missing", body(model=...), "model"),
    ("messages empty", body(messages=[]), "messages"),
    ("messages missing", body(messages=...), "messages"),
    ("no user message", body(messages=[{"role": "system", "content": "s"}]), "messages"),
    ("blank user text", body(messages=[{"role": "user", "content": "   "}]), "messages"),
    ("invalid role", body(messages=[{"role": "wizard", "content": SECRET}]), "messages.0.role"),
    ("stream true", body(stream=True), "stream"),
    ("temperature", body(temperature=2.5), "temperature"),
    ("top_p", body(top_p=1.5), "top_p"),
    ("n", body(n=2), "n"),
    ("max_tokens", body(max_tokens=0), "max_tokens"),
    ("max_completion_tokens", body(max_completion_tokens=-1), "max_completion_tokens"),
    ("response_format type", body(response_format={"type": SECRET}), "response_format.type"),
    ("tools type", body(tools=[{"type": SECRET, "function": {}}]), "tools.0.type"),
    ("user not a string", body(user=12345), "user"),
    ("content shape", body(messages=[{"role": "user", "content": 7}]), "messages.0.content"),
]


@pytest.mark.parametrize(("label", "payload", "param"), REJECTED, ids=[r[0] for r in REJECTED])
def test_rejected_values_report_the_field_path(
    label: str, payload: dict[str, Any], param: str
) -> None:
    got, message = rejected(payload)
    assert got == param
    assert message


def test_user_value_is_never_echoed() -> None:
    _, message = rejected(body(user=["privacy-marker-123"]))
    assert "privacy-marker-123" not in message


def test_malformed_json_has_no_param() -> None:
    assert rejected('{"model": "auto",')[0] is None
    assert rejected(f'"{SECRET}"')[0] is None


def test_unknown_fields_are_dropped() -> None:
    parsed = parse(body(intelliroute={"x": 1}, logprobs=True, foo=SECRET))
    dumped = parsed.model_dump()
    for name in ("intelliroute", "logprobs", "foo"):
        assert name not in dumped


def test_content_parts_and_tool_calls_are_accepted() -> None:
    parsed = parse(
        body(
            messages=[
                {"role": "system", "content": "Use tools."},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is this?"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.invalid/a.png", "detail": "low"},
                        },
                    ],
                },
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "f", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "content": "42", "tool_call_id": "c1"},
                {"role": "developer", "content": "dev note"},
            ],
            tool_choice="auto",
            stop=["\n"],
            seed=7,
            presence_penalty=0.5,
            frequency_penalty=-0.5,
        )
    )
    assert parsed.messages[1].content is not None
    assert parsed.messages[2].tool_calls is not None
