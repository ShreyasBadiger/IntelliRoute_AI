"""Responses conform to the OpenAPI contract (T066; spec FR-001.7, FR-007.3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI

from tests.conftest import AppFactory
from tests.support.gateway import CHAT, auth, chat, http_client, spy_executor

CONTRACT = yaml.safe_load(
    (
        Path(__file__).resolve().parents[2]
        / "specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml"
    ).read_text(encoding="utf-8")
)
SCHEMAS: dict[str, Any] = CONTRACT["components"]["schemas"]
TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
    "null": type(None),
}


def resolve(schema: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        schema = SCHEMAS[schema["$ref"].rsplit("/", 1)[1]]
    return schema


def problems(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Checks the subset of JSON Schema the contract uses."""
    schema = resolve(schema)
    if "oneOf" in schema:
        return (
            []
            if any(not problems(value, s, path) for s in schema["oneOf"])
            else [f"{path}: no oneOf branch"]
        )
    found: list[str] = []
    if "const" in schema and value != schema["const"]:
        found.append(f"{path}: const {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        found.append(f"{path}: {value!r} not in enum")
    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        ok = any(
            isinstance(value, TYPES[n])
            and not (n in ("integer", "number") and isinstance(value, bool))
            for n in names
        )
        if not ok:
            return [*found, f"{path}: expected {names}, got {type(value).__name__}"]
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                found.append(f"{path}.{name}: required")
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                found += problems(value[name], sub, f"{path}.{name}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            found += problems(item, schema["items"], f"{path}[{index}]")
    return found


def conforms(value: Any, schema_name: str) -> None:
    assert problems(value, {"$ref": f"#/components/schemas/{schema_name}"}) == []


@pytest.fixture
async def app(app_factory: AppFactory) -> FastAPI:
    return await app_factory()


async def test_chat_completion_response_conforms(app: FastAPI) -> None:
    async with http_client(app) as http:
        response = await http.post(CHAT, json=chat(), headers=auth("client-general"))
        nousage = await http.post(
            CHAT, json=chat(model="mock-nousage"), headers=auth("client-general")
        )
    for r in (response, nousage):
        conforms(r.json(), "ChatCompletionResponse")
    allowed = set(SCHEMAS["ChatCompletionResponse"]["properties"]) | {"usage"}
    assert set(response.json()) <= allowed
    assert set(response.json()["choices"][0]["message"]) <= {"role", "content", "tool_calls"}
    assert set(response.json()["intelliroute"]) <= set(SCHEMAS["RoutingMetadata"]["properties"])


@pytest.mark.parametrize(
    ("body", "client", "status"),
    [
        (chat(), "irtest_unknown_000000000000000000000000", 401),
        (chat(stream=True), "client-general", 400),
        (chat(model="nope"), "client-general", 404),
        (chat(), "client-unassigned", 403),
        (chat(model="mock-error"), "client-general", 502),
        (chat(model="mock-disabled"), "client-general", 503),
    ],
)
async def test_error_responses_conform(
    app: FastAPI, body: dict[str, Any], client: str, status: int
) -> None:
    async with http_client(app) as http:
        response = await http.post(CHAT, json=body, headers=auth(client))
    assert response.status_code == status
    conforms(response.json(), "ErrorResponse")
    assert set(response.json()) == {"error"}


async def test_model_list_and_health_conform(app: FastAPI) -> None:
    async with http_client(app) as http:
        models = await http.get("/v1/models", headers=auth("client-general"))
        health = await http.get("/health")
    conforms(models.json(), "ModelList")
    for entry in models.json()["data"]:
        assert set(entry) <= set(SCHEMAS["ModelInfo"]["properties"])
    conforms(health.json(), "HealthResponse")


async def test_non_standard_headers_use_the_reserved_prefix(app: FastAPI) -> None:
    standard = {"content-type", "content-length", "date", "server"}
    async with http_client(app) as http:
        responses = [
            await http.post(CHAT, json=chat(), headers=auth("client-general")),
            await http.post(CHAT, json=chat(model="nope"), headers=auth("client-general")),
            await http.get("/v1/models", headers=auth("client-general")),
        ]
    for response in responses:
        for name in response.headers:
            assert name in standard or name.startswith("x-intelliroute-"), name


async def test_request_intelliroute_field_is_ignored_and_never_echoed(app: FastAPI) -> None:
    spy = spy_executor(app)
    async with http_client(app) as http:
        response = await http.post(
            CHAT,
            json=chat(intelliroute={"selected_model": "spoofed", "x": 1}),
            headers=auth("client-general"),
        )
    ((_, request),) = spy.calls
    assert "intelliroute" not in request.params
    meta = response.json()["intelliroute"]
    assert meta["selected_model"] == "mock-general"
    assert "x" not in meta
