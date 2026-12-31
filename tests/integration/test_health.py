"""`GET /health` through the full app (T029; spec FR-001.4, US1 scenario 5)."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
import yaml

from intelliroute.infrastructure.config.loader import ConfigurationError
from tests.conftest import FIXTURES, TEST_API_KEYS, AppFactory, LogCapture
from tests.support.assertions import assert_no_sensitive_output, key_markers

REQUEST_ID = re.compile(r"^req_[0-9A-HJKMNP-TV-Z]{26}$")


async def get_health(app_factory: AppFactory, **kwargs: object) -> httpx.Response:
    app = await app_factory(**kwargs)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        return await http.get("/health")


async def test_health_is_ok_with_available_models(client: httpx.AsyncClient) -> None:
    fixture = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    total = len(fixture["models"])
    # Tests clear every provider credential, so only enabled mock models are available.
    unavailable = sum(
        1 for m in fixture["models"] if not m.get("enabled", True) or m["provider"] != "mock"
    )
    assert unavailable > 0
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["models_total"] == total
    assert body["models_available"] == total - unavailable
    assert body["version"]


async def test_health_is_degraded_with_an_empty_registry(app_factory: AppFactory) -> None:
    response = await get_health(app_factory, models="models.empty.yaml")
    assert response.status_code == 200
    assert response.json() == {
        "status": "degraded",
        "models_total": 0,
        "models_available": 0,
        "version": response.json()["version"],
    }


async def test_health_body_contains_no_model_ids(app_factory: AppFactory) -> None:
    app = await app_factory()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.get("/health")
    assert set(response.json()) == {"status", "models_total", "models_available", "version"}
    for model in app.state.registry.models:
        assert model.model_id not in response.text


async def test_health_response_has_request_id_header(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert REQUEST_ID.match(response.headers["x-intelliroute-request-id"])


async def test_health_needs_no_authentication_and_leaks_nothing(
    client: httpx.AsyncClient, log_capture: LogCapture
) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert_no_sensitive_output(
        [response.text, str(response.headers), *log_capture.lines],
        key_markers(*TEST_API_KEYS.values()),
    )
    assert len(log_capture.find("config_loaded")) == 1


async def test_invalid_configuration_makes_startup_raise(
    app_factory: AppFactory, tmp_path: Path, log_capture: LogCapture
) -> None:
    broken = tmp_path / "models.yaml"
    broken.write_text("version: 1\npolicies: [general]\nmodels: [{id: Bad}]\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        await app_factory(models=broken)
