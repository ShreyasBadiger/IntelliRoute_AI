"""Groq and OpenRouter, mocked end to end (T086; US4 8–10, FR-003.3, FR-006.4, FR-010.5, R24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import litellm
import pytest
import yaml
from fastapi import FastAPI

from intelliroute.infrastructure.config.loader import ConfigurationError
from tests.conftest import FIXTURES, AppFactory, LogCapture
from tests.support.assertions import assert_no_sensitive_output
from tests.support.gateway import CHAT, auth, chat, http_client

GROQ_KEY = "dummy-groq-test-value-1"
OPENROUTER_KEY = "dummy-openrouter-test-value-2"
CLIENT = "client-free-dev"


class Stub:
    """A recording stand-in for `litellm.acompletion`; never touches the network."""

    def __init__(self, failures: list[BaseException] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.failures = list(failures or [])

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        message = SimpleNamespace(role="assistant", content="free reply", tool_calls=None)
        return SimpleNamespace(
            id=f"resp-{len(self.calls)}",
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2, total_tokens=6),
        )


def status_error(
    cls: type[Exception], status: int, headers: dict[str, str] | None = None
) -> Exception:
    response = httpx.Response(
        status, headers=headers, request=httpx.Request("POST", "https://example.invalid")
    )
    if cls is litellm.APIError:
        return litellm.APIError(
            status_code=status, message="x", llm_provider="openrouter", model="m", response=response
        )
    return cls("provider message", "groq", "m", response=response)  # type: ignore[call-arg]


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", GROQ_KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", OPENROUTER_KEY)


def install(monkeypatch: pytest.MonkeyPatch, stub: Stub) -> Stub:
    monkeypatch.setattr(litellm, "acompletion", stub)
    return stub


async def post(app: FastAPI, model: str) -> httpx.Response:
    async with http_client(app) as http:
        return await http.post(CHAT, json=chat("hello", model=model), headers=auth(CLIENT))


async def test_free_dev_client_sees_only_free_models(app_factory: AppFactory, keys: None) -> None:
    app = await app_factory()
    async with http_client(app) as http:
        data = (await http.get("/v1/models", headers=auth(CLIENT))).json()["data"]
    assert sorted(m["id"] for m in data) == ["mock-free", "test-groq-free", "test-openrouter-free"]
    assert {m["intelliroute"]["billing"] for m in data} == {"free"}


@pytest.mark.parametrize(
    ("model", "provider_model", "key", "provider"),
    [
        ("test-groq-free", "groq/llama-3.1-8b-instant", GROQ_KEY, "groq"),
        (
            "test-openrouter-free",
            "openrouter/meta-llama/llama-3.3-70b-instruct:free",
            OPENROUTER_KEY,
            "openrouter",
        ),
    ],
)
async def test_explicit_free_tier_requests_reach_litellm(
    app_factory: AppFactory,
    monkeypatch: pytest.MonkeyPatch,
    keys: None,
    model: str,
    provider_model: str,
    key: str,
    provider: str,
) -> None:
    stub = install(monkeypatch, Stub())
    response = await post(await app_factory(), model)
    assert response.status_code == 200
    (kwargs,) = stub.calls
    assert kwargs["model"] == provider_model
    assert kwargs["api_key"] == key
    assert response.json()["intelliroute"]["provider"] == provider
    assert response.json()["intelliroute"]["estimated_cost_usd"] == "0.000000"


async def test_rate_limit_is_retried_on_the_same_model(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch, keys: None
) -> None:
    stub = install(
        monkeypatch, Stub([status_error(litellm.RateLimitError, 429, {"Retry-After": "0"})])
    )
    response = await post(await app_factory(retry_backoff_base_s=0.01), "test-groq-free")
    assert response.status_code == 200
    assert response.json()["intelliroute"]["attempts"] == 2
    assert {c["model"] for c in stub.calls} == {"groq/llama-3.1-8b-instant"}


async def test_persistent_rate_limit_ends_in_502(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch, keys: None
) -> None:
    errors = [status_error(litellm.RateLimitError, 429, {"Retry-After": "0"}) for _ in range(3)]
    stub = install(monkeypatch, Stub(errors))
    response = await post(await app_factory(retry_backoff_base_s=0.01), "test-groq-free")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "provider_error"
    assert len(stub.calls) == 3
    assert {c["model"] for c in stub.calls} == {"groq/llama-3.1-8b-instant"}


@pytest.mark.parametrize(
    "failure",
    [status_error(litellm.AuthenticationError, 401), status_error(litellm.APIError, 402)],
    ids=["401", "402"],
)
async def test_auth_and_payment_errors_are_not_retried(
    app_factory: AppFactory,
    monkeypatch: pytest.MonkeyPatch,
    keys: None,
    log_capture: LogCapture,
    failure: Exception,
) -> None:
    stub = install(monkeypatch, Stub([failure]))
    response = await post(await app_factory(), "test-openrouter-free")
    assert response.status_code == 502
    assert len(stub.calls) == 1
    assert log_capture.find("routing_decision")[0]["attempts"] == 1


async def test_without_keys_free_tier_models_are_unavailable(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = install(monkeypatch, Stub())
    app = await app_factory()
    for model in ("test-groq-free", "test-openrouter-free"):
        response = await post(app, model)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "no_eligible_model"
    assert stub.calls == []


def free_only_file(tmp_path: Path, *, keep_any_available: bool) -> Path:
    document = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    for model in document["models"]:
        if "free-dev" in model["allowed_policies"] and model["provider"] == "mock":
            model["enabled"] = (
                False  # free-dev's only keyless model is off; groq/openrouter lack keys
            )
        if not keep_any_available and model["provider"] == "mock":
            model["enabled"] = False
    target = tmp_path / "models.yaml"
    target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return target


async def test_no_paid_fallback_when_free_models_are_unavailable(
    app_factory: AppFactory,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    log_capture: LogCapture,
) -> None:
    stub = install(monkeypatch, Stub())
    app = await app_factory(models=free_only_file(tmp_path, keep_any_available=True))
    assert app.state.registry.available_count() > 0  # paid/other models exist and are available
    response = await post(app, "auto")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "no_eligible_model"
    assert stub.calls == []
    record = log_capture.find("routing_decision")[0]
    assert "selected_model" not in record


async def test_no_available_models_anywhere(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install(monkeypatch, Stub())
    app = await app_factory(models=free_only_file(tmp_path, keep_any_available=False))
    response = await post(app, "auto")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "no_available_models"


@pytest.mark.parametrize(
    ("mutate", "fragments"),
    [
        (
            lambda m: m.update(
                billing="paid", pricing={"input_per_mtok": "1", "output_per_mtok": "1"}
            ),
            ["test-groq-free"],
        ),
        (lambda m: m.update(provider_model="openai/llama"), ["test-groq-free", "provider_model"]),
    ],
    ids=["paid-on-free-only-policy", "wrong-prefix"],
)
async def test_invalid_free_tier_configuration_fails_startup(
    app_factory: AppFactory, tmp_path: Path, mutate: Any, fragments: list[str]
) -> None:
    document = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    mutate(next(m for m in document["models"] if m["id"] == "test-groq-free"))
    target = tmp_path / "models.yaml"
    target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigurationError) as info:
        await app_factory(models=target)
    for fragment in fragments:
        assert fragment in str(info.value)


async def test_dummy_keys_never_appear_in_output(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch, keys: None, log_capture: LogCapture
) -> None:
    install(monkeypatch, Stub([status_error(litellm.AuthenticationError, 401)]))
    app = await app_factory()
    responses = [await post(app, "test-groq-free"), await post(app, "test-openrouter-free")]
    assert_no_sensitive_output(
        [r.text for r in responses] + [str(dict(r.headers)) for r in responses] + log_capture.lines,
        [GROQ_KEY, OPENROUTER_KEY],
    )
