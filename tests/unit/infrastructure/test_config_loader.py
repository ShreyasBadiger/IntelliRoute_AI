"""Configuration loading and credential resolution (T022; spec FR-010, data-model.md §3.2)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
import yaml

from intelliroute.domain.types import AvailabilityReason
from intelliroute.infrastructure.config.loader import ConfigurationError, load_configuration
from intelliroute.infrastructure.config.settings import Settings
from intelliroute.infrastructure.logging import JsonFormatter

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SECRET_VALUE = "test-credential-value-must-never-be-logged"


def settings_for(
    models: Path, routing: Path | None = None, clients: Path | None = None
) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        models_file=models,
        routing_file=routing or FIXTURES / "routing.test.yaml",
        clients_file=clients or FIXTURES / "clients.test.yaml",
        default_timeout_s=12.5,
    )


def write_yaml(path: Path, document: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def single_model_doc(provider: str, policy: str | None, enabled: bool) -> dict[str, Any]:
    model: dict[str, Any] = {
        "id": "model-under-test",
        "provider": provider,
        "provider_model": f"{provider}/model",
        "capabilities": ["chat"],
        "context_window": 8192,
        "pricing": {"input_per_mtok": "0", "output_per_mtok": "0"},
        "enabled": enabled,
        "priorities": {"simple": 100},
        "allowed_policies": ["general"],
        "api_key_env": "OPENAI_API_KEY",
    }
    doc: dict[str, Any] = {
        "version": 1,
        "policies": [
            "general",
            "internal-only",
            "sensitive-data",
            "text-only",
            "unassigned",
            "free-dev",
        ],
        "models": [model],
    }
    if policy is not None:
        doc["providers"] = {provider: {"credentials": policy}}
    return doc


def formatted(records: list[logging.LogRecord]) -> list[dict[str, Any]]:
    formatter = JsonFormatter()
    return [json.loads(formatter.format(r)) for r in records]


# --- credential matrix (spec FR-010.4) ----------------------------------------------------------

PROVIDER_POLICIES = [
    ("openai", "required"),
    ("openai", "optional"),
    ("openai", None),
    ("groq", None),
    ("openrouter", None),
    ("mock", None),
]


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
@pytest.mark.parametrize("variable", ["set", "unset", "empty"])
@pytest.mark.parametrize(
    ("provider", "policy"),
    PROVIDER_POLICIES,
    ids=["required", "optional", "undeclared", "groq-undeclared", "openrouter-undeclared", "mock"],
)
def test_credential_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    provider: str,
    policy: str | None,
    variable: str,
    enabled: bool,
) -> None:
    if variable == "set":
        monkeypatch.setenv("OPENAI_API_KEY", SECRET_VALUE)
    elif variable == "empty":
        monkeypatch.setenv("OPENAI_API_KEY", "")
    models = write_yaml(tmp_path / "models.yaml", single_model_doc(provider, policy, enabled))
    caplog.set_level(logging.INFO)

    must_fail = enabled and provider != "mock" and policy == "required" and variable != "set"
    if must_fail:
        with pytest.raises(ConfigurationError) as info:
            load_configuration(settings_for(models))
        message = str(info.value)
        assert "provider 'openai'" in message
        assert "model 'model-under-test'" in message
        assert "OPENAI_API_KEY" in message
        assert SECRET_VALUE not in message
        return

    loaded = load_configuration(settings_for(models))
    model = loaded.registry.get("model-under-test")
    assert model is not None
    if not enabled:
        expected = AvailabilityReason.DISABLED_IN_CONFIG
    elif provider == "mock" or variable == "set":
        expected = AvailabilityReason.ENABLED
    else:
        expected = AvailabilityReason.CREDENTIALS_MISSING
    assert model.availability_reason is expected
    assert model.available is (expected is AvailabilityReason.ENABLED)
    assert all(SECRET_VALUE not in json.dumps(e) for e in formatted(caplog.records))


# --- loading the fixtures -----------------------------------------------------------------------


def test_fixture_configuration_loads(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    loaded = load_configuration(settings_for(FIXTURES / "models.test.yaml"))

    ids = [m.model_id for m in loaded.registry.models]
    assert ids == sorted(ids)
    assert loaded.registry.get("mock-disabled") is not None
    assert loaded.registry.get("mock-slow") is not None
    assert loaded.registry.get("mock-slow").timeout_s == 0.1  # type: ignore[union-attr]
    assert loaded.registry.get("mock-general").timeout_s == 12.5  # type: ignore[union-attr]
    assert {c.client_id for c in loaded.clients} >= {"client-general", "client-text-only"}
    assert loaded.rules.complex_min_tokens == 2000

    events = formatted(caplog.records)
    unavailable = sorted(e["model_id"] for e in events if e["event"] == "model_unavailable")
    assert unavailable == [
        "mock-disabled",
        "test-groq-free",
        "test-openai-small",
        "test-openrouter-free",
    ]
    loaded_events = [e for e in events if e["event"] == "config_loaded"]
    assert len(loaded_events) == 1
    assert loaded_events[0]["models_total"] == len(ids)
    assert loaded_events[0]["models_available"] == len(ids) - len(unavailable)
    for event in events:
        text = json.dumps(event)
        assert "key_sha256" not in text
        assert all(c.key_sha256.hex() not in text for c in loaded.clients)


def test_empty_registry_loads() -> None:
    loaded = load_configuration(settings_for(FIXTURES / "models.empty.yaml"))
    assert loaded.registry.models == ()
    assert loaded.registry.available_count() == 0


def test_registry_order_does_not_depend_on_yaml_order(tmp_path: Path) -> None:
    doc = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    doc["models"].reverse()
    reversed_file = write_yaml(tmp_path / "models.yaml", doc)
    original = load_configuration(settings_for(FIXTURES / "models.test.yaml"))
    reordered = load_configuration(settings_for(reversed_file))
    assert [m.model_id for m in reordered.registry.models] == [
        m.model_id for m in original.registry.models
    ]


def test_client_policies_are_checked_against_models_policies(tmp_path: Path) -> None:
    doc = yaml.safe_load((FIXTURES / "models.test.yaml").read_text(encoding="utf-8"))
    doc["policies"].remove("unassigned")
    models = write_yaml(tmp_path / "models.yaml", doc)
    with pytest.raises(ConfigurationError) as info:
        load_configuration(settings_for(models))
    assert "client-unassigned" in str(info.value)
    assert "unassigned" in str(info.value)


def test_errors_from_every_file_are_reported_together(tmp_path: Path) -> None:
    bad_models = tmp_path / "models.yaml"
    bad_models.write_text("version: 2\npolicies: []\nmodels: []\n", encoding="utf-8")
    bad_routing = tmp_path / "routing.yaml"
    bad_routing.write_text("version: 7\nkeywords: {reasoning: [], extraction: []}\n", "utf-8")
    with pytest.raises(ConfigurationError) as info:
        load_configuration(settings_for(bad_models, routing=bad_routing))
    message = str(info.value)
    assert str(bad_models) in message
    assert str(bad_routing) in message


def test_missing_file_is_reported(tmp_path: Path) -> None:
    missing = tmp_path / "nope.yaml"
    with pytest.raises(ConfigurationError, match="not found"):
        load_configuration(settings_for(missing))


def test_invalid_yaml_error_does_not_echo_content(tmp_path: Path) -> None:
    broken = tmp_path / "models.yaml"
    broken.write_text(f"version: 1\npolicies: [general\nsecret: {SECRET_VALUE}\n", "utf-8")
    with pytest.raises(ConfigurationError) as info:
        load_configuration(settings_for(broken))
    assert str(broken) in str(info.value)
    assert SECRET_VALUE not in str(info.value)
