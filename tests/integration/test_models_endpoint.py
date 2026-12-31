"""GET /v1/models (T070; US1 scenario 6, spec FR-001.5, FR-010.7, CHK001)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from tests.conftest import AppFactory
from tests.support.gateway import auth, http_client


@pytest.fixture
async def app(app_factory: AppFactory) -> FastAPI:
    return await app_factory()


async def list_models(app: FastAPI, client: str) -> list[dict[str, object]]:
    async with http_client(app) as http:
        response = await http.get("/v1/models", headers=auth(client))
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    return list(body["data"])


async def test_only_authorized_models_are_listed(app: FastAPI) -> None:
    internal = await list_models(app, "client-internal")
    assert [m["id"] for m in internal] == ["mock-alpha", "mock-beta", "mock-gamma", "mock-reasoner"]
    text_only = await list_models(app, "client-text-only")
    assert [m["id"] for m in text_only] == ["mock-text"]


async def test_restricted_models_are_neither_listed_nor_counted(app: FastAPI) -> None:
    async with http_client(app) as http:
        response = await http.get("/v1/models", headers=auth("client-text-only"))
    assert set(response.json()) == {"object", "data"}
    for restricted in ("mock-alpha", "mock-general", "test-openai-small"):
        assert restricted not in response.text


async def test_client_with_no_authorized_models_gets_an_empty_list(app: FastAPI) -> None:
    assert await list_models(app, "client-unassigned") == []


async def test_entries_include_availability_priorities_and_billing(app: FastAPI) -> None:
    entries = {m["id"]: m for m in await list_models(app, "client-general")}
    created_values = {m["created"] for m in entries.values()}
    assert len(created_values) == 1
    (created,) = created_values
    assert isinstance(created, int) and created > 0
    general = entries["mock-general"]
    assert general["object"] == "model"
    assert general["owned_by"] == "mock"
    assert general["created"] == created
    ext = general["intelliroute"]
    assert isinstance(ext, dict)
    assert ext["available"] is True
    assert ext["billing"] == "free"
    assert ext["priorities"] == {
        "simple": 100,
        "moderate": 100,
        "complex_reasoning": 100,
        "structured_extraction": 100,
    }
    assert ext["pricing"] == {"input_per_mtok": "0", "output_per_mtok": "0"}
    assert "vision" in ext["capabilities"]
    openai_model = entries["test-openai-small"]["intelliroute"]
    assert isinstance(openai_model, dict)
    assert openai_model["available"] is False
    assert openai_model["billing"] == "paid"


async def test_no_credentials_or_provider_strings(app: FastAPI) -> None:
    async with http_client(app) as http:
        text = (await http.get("/v1/models", headers=auth("client-general"))).text
    for forbidden in (
        "api_key_env",
        "OPENAI_API_KEY",
        "api_base",
        "provider_model",
        "openai/gpt-4o-mini",
        "mock/general",
    ):
        assert forbidden not in text


async def test_requires_authentication(app: FastAPI) -> None:
    async with http_client(app) as http:
        response = await http.get("/v1/models")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
