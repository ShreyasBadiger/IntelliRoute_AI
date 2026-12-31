"""Configuration lifecycle (T072; US4 1–7, SC-008, FR-004.3, NFR-014 check 4)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import litellm
import pytest
import yaml

from intelliroute.infrastructure.config.loader import ConfigurationError
from tests.conftest import FIXTURES, AppFactory
from tests.support.gateway import CHAT, auth, chat, http_client

Mutator = Callable[[dict[str, Any]], None]


def write(tmp_path: Path, name: str, source: str, mutate: Mutator) -> Path:
    document = yaml.safe_load((FIXTURES / source).read_text(encoding="utf-8"))
    mutate(document)
    target = tmp_path / name
    target.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return target


def models_file(tmp_path: Path, mutate: Mutator) -> Path:
    return write(tmp_path, "models.yaml", "models.test.yaml", mutate)


def routing_file(tmp_path: Path, mutate: Mutator) -> Path:
    return write(tmp_path, "routing.yaml", "routing.test.yaml", mutate)


def entry(document: dict[str, Any], model_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(m for m in document["models"] if m["id"] == model_id)
    return found


async def ask(app: Any, body: dict[str, Any], client: str = "client-general") -> dict[str, Any]:
    async with http_client(app) as http:
        response = await http.post(CHAT, json=body, headers=auth(client))
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


# --- models change routing with no code change -------------------------------------------------


async def test_adding_a_model_changes_routing(app_factory: AppFactory, tmp_path: Path) -> None:
    before = await ask(await app_factory(), chat())
    assert before["model"] == "mock-general"

    def add(document: dict[str, Any]) -> None:
        new = dict(entry(document, "mock-general"), id="mock-new", provider_model="mock/new")
        new["priorities"] = {"simple": 999}
        document["models"].append(new)

    after = await ask(await app_factory(models=models_file(tmp_path, add)), chat())
    assert after["model"] == "mock-new"


async def test_swapping_priorities_changes_routing(app_factory: AppFactory, tmp_path: Path) -> None:
    def swap(document: dict[str, Any]) -> None:
        entry(document, "mock-general")["priorities"]["simple"] = 1
        entry(document, "mock-fixed")["priorities"]["simple"] = 500

    body = await ask(await app_factory(models=models_file(tmp_path, swap)), chat())
    assert body["model"] == "mock-fixed"


async def test_disabling_a_model_removes_it(app_factory: AppFactory, tmp_path: Path) -> None:
    def disable(document: dict[str, Any]) -> None:
        entry(document, "mock-general")["enabled"] = False
        # Otherwise the priority-1 tie resolves by identifier to a failure-behavior mock.
        entry(document, "mock-fixed")["priorities"]["simple"] = 50

    body = await ask(await app_factory(models=models_file(tmp_path, disable)), chat())
    assert body["model"] == "mock-fixed"


# --- invalid configuration stops startup ----------------------------------------------------------

INVALID: list[tuple[str, Mutator, list[str]]] = [
    ("duplicate id", lambda d: d["models"].append(dict(entry(d, "mock-general"))), ["duplicate"]),
    (
        "negative price",
        lambda d: entry(d, "mock-general")["pricing"].update(input_per_mtok="-1"),
        ["mock-general", "input_per_mtok"],
    ),
    (
        "context window",
        lambda d: entry(d, "mock-general").update(context_window=0),
        ["mock-general", "context_window"],
    ),
    (
        "unknown capability",
        lambda d: entry(d, "mock-general")["capabilities"].append("telepathy"),
        ["mock-general", "capabilities"],
    ),
    (
        "unknown provider",
        lambda d: entry(d, "mock-general").update(provider="acme"),
        ["mock-general", "provider"],
    ),
    (
        "unknown classification",
        lambda d: entry(d, "mock-general")["priorities"].update(poetry=5),
        ["mock-general", "priorities"],
    ),
    (
        "missing field",
        lambda d: entry(d, "mock-general").pop("context_window"),
        ["mock-general", "context_window"],
    ),
]


@pytest.mark.parametrize(("label", "mutate", "fragments"), INVALID, ids=[i[0] for i in INVALID])
async def test_invalid_configuration_fails_startup_naming_the_entry_and_field(
    app_factory: AppFactory, tmp_path: Path, label: str, mutate: Mutator, fragments: list[str]
) -> None:
    with pytest.raises(ConfigurationError) as info:
        await app_factory(models=models_file(tmp_path, mutate))
    for fragment in fragments:
        assert fragment in str(info.value), (label, str(info.value))


async def test_missing_required_credential_fails_startup(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    def require(document: dict[str, Any]) -> None:
        document["providers"] = {"openai": {"credentials": "required"}}

    with pytest.raises(ConfigurationError) as info:
        await app_factory(models=models_file(tmp_path, require))
    message = str(info.value)
    for fragment in ("openai", "test-openai-small", "OPENAI_API_KEY"):
        assert fragment in message


async def test_missing_optional_credential_leaves_the_model_unavailable(
    app_factory: AppFactory,
) -> None:
    app = await app_factory()
    model = app.state.registry.get("test-openai-small")
    assert model is not None and not model.available
    assert model.availability_reason.value == "credentials_missing"
    assert (await ask(app, chat()))["model"] == "mock-general"


async def test_mock_only_configuration_starts_without_credentials(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    def mock_only(document: dict[str, Any]) -> None:
        document["models"] = [m for m in document["models"] if m["provider"] == "mock"]

    app = await app_factory(models=models_file(tmp_path, mock_only))
    assert all(
        m.available
        for m in app.state.registry.models
        if m.availability_reason.value != "disabled_in_config"
    )


# --- configurable classification (FR-004.3; finding G3) -------------------------------------------


async def classify(app: Any, text: str) -> tuple[str, str]:
    meta = (await ask(app, chat(text)))["intelliroute"]
    return meta["classification"], meta["routing_reason"]


async def test_reasoning_keyword_added_and_removed(app_factory: AppFactory, tmp_path: Path) -> None:
    assert (await classify(await app_factory(), "please ponder this"))[0] == "simple"
    path = routing_file(tmp_path, lambda d: d["keywords"]["reasoning"].append("ponder"))
    classification, reason = await classify(await app_factory(routing=path), "please ponder this")
    assert classification == "complex_reasoning"
    assert "keyword:ponder" in reason


async def test_extraction_keyword_added(app_factory: AppFactory, tmp_path: Path) -> None:
    path = routing_file(tmp_path, lambda d: d["keywords"]["extraction"].append("tabulate"))
    classification, reason = await classify(await app_factory(routing=path), "tabulate the results")
    assert classification == "structured_extraction"
    assert "keyword:tabulate" in reason


async def test_lowering_moderate_thresholds(app_factory: AppFactory, tmp_path: Path) -> None:
    path = routing_file(tmp_path, lambda d: d["thresholds"].update(moderate_min_tokens=5))
    classification, reason = await classify(
        await app_factory(routing=path), "a short question here"
    )
    assert classification == "moderate"
    assert "tokens>=5" in reason
    turns = routing_file(tmp_path, lambda d: d["thresholds"].update(moderate_min_turns=1))
    assert (await classify(await app_factory(routing=turns), "hi"))[0] == "moderate"


async def test_raising_the_complex_token_threshold(app_factory: AppFactory, tmp_path: Path) -> None:
    long_text = "plain words " * 700  # about 2,100 estimated tokens, no keywords
    assert (await classify(await app_factory(), long_text))[0] == "complex_reasoning"
    path = routing_file(tmp_path, lambda d: d["thresholds"].update(complex_min_tokens=5000))
    assert (await classify(await app_factory(routing=path), long_text))[0] == "moderate"


# --- configuration-driven provider integration (NFR-014 check 4) ----------------------------------


async def test_a_yaml_only_openai_model_is_dispatched_to_litellm(
    app_factory: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-test-value")
    calls: list[dict[str, Any]] = []

    async def stub(**kwargs: Any) -> Any:
        calls.append(kwargs)
        message = SimpleNamespace(role="assistant", content="from openai", tool_calls=None)
        return SimpleNamespace(
            id="resp-openai-1",
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2, total_tokens=5),
        )

    monkeypatch.setattr(litellm, "acompletion", stub)

    def prefer_openai(document: dict[str, Any]) -> None:
        entry(document, "test-openai-small")["priorities"]["simple"] = 1000

    app = await app_factory(models=models_file(tmp_path, prefer_openai))
    body = await ask(app, chat())
    assert body["model"] == "test-openai-small"
    assert body["id"] == "resp-openai-1"
    assert body["intelliroute"]["provider"] == "openai"
    assert body["intelliroute"]["estimated_cost_usd"] == "0.000002"  # (3×0.15 + 2×0.60) / 1e6
    (kwargs,) = calls
    assert kwargs["model"] == "openai/gpt-4o-mini"
    assert kwargs["api_key"] == "dummy-test-value"
    assert (kwargs["num_retries"], kwargs["max_retries"]) == (0, 0)
