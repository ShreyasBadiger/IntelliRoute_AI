"""Configuration schema rejection rules (T020; contracts/configuration.md §1–§3, research R10).

Each rejection rule has its own failing case. Error text must name the file, the entry index and
id, and the field path, but never the offending value.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from intelliroute.domain.types import Provider
from intelliroute.infrastructure.config.schemas import (
    PROVIDER_MODEL_PREFIXES,
    ClientsFile,
    ConfigurationError,
    ModelsFile,
    RoutingFile,
    check_client_policies,
    validate_document,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

VALID_HASH_A = "a" * 64
VALID_HASH_B = "b" * 64


def models_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "policies": ["general", "internal-only"],
        "providers": {"openai": {"credentials": "required"}},
        "models": [
            {
                "id": "fast-small",
                "provider": "openai",
                "provider_model": "openai/gpt-4o-mini",
                "capabilities": ["chat", "structured_output"],
                "context_window": 128000,
                "pricing": {"input_per_mtok": "0.15", "output_per_mtok": "0.60"},
                "priorities": {"simple": 900},
                "allowed_policies": ["general"],
                "api_key_env": "OPENAI_API_KEY",
            },
            {
                "id": "onprem-llama",
                "provider": "vllm",
                "provider_model": "hosted_vllm/meta-llama/Llama-3.1-8B-Instruct",
                "api_base": "http://vllm.internal:8000/v1",
                "capabilities": ["chat"],
                "context_window": 8192,
                "pricing": {"input_per_mtok": "0", "output_per_mtok": "0"},
                "priorities": {"simple": 700},
                "allowed_policies": ["internal-only"],
            },
            {
                "id": "mock-general",
                "provider": "mock",
                "provider_model": "mock/general",
                "capabilities": ["chat", "vision"],
                "context_window": 32000,
                "pricing": {"input_per_mtok": "0", "output_per_mtok": "0"},
                "priorities": {"simple": 100},
                "allowed_policies": ["general"],
                "mock": {"behavior": "rate_limited", "retry_after_s": 1.0},
            },
        ],
    }


def routing_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "thresholds": {
            "moderate_min_tokens": 300,
            "moderate_min_turns": 3,
            "complex_min_tokens": 2000,
            "complex_min_turns": 8,
            "long_context_min_tokens": 32000,
            "default_output_reserve_tokens": 1024,
        },
        "keywords": {"reasoning": ["step by step", "analyze"], "extraction": ["extract"]},
        "classification_capabilities": {
            "structured_extraction": ["structured_output"],
            "complex_reasoning": ["advanced_reasoning"],
            "moderate": [],
            "simple": [],
        },
    }


def clients_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "clients": [
            {"client_id": "app-one", "key_sha256": VALID_HASH_A, "policies": ["general"]},
            {"client_id": "app-two", "key_sha256": VALID_HASH_B, "policies": ["internal-only"]},
        ],
    }


def model(doc: dict[str, Any], index: int) -> dict[str, Any]:
    entry: dict[str, Any] = doc["models"][index]
    return entry


def test_valid_documents_are_accepted() -> None:
    models = validate_document(ModelsFile, models_doc(), "models.yaml")
    assert [m.id for m in models.models] == ["fast-small", "onprem-llama", "mock-general"]
    validate_document(RoutingFile, routing_doc(), "routing.yaml")
    clients = validate_document(ClientsFile, clients_doc(), "clients.yaml")
    check_client_policies(clients, models.policies, "clients.yaml")


def test_empty_models_list_is_valid() -> None:
    doc = models_doc()
    doc["models"] = []
    assert validate_document(ModelsFile, doc, "models.yaml").models == []


def _reject(cls: Any, doc: dict[str, Any], *expected: str) -> str:
    with pytest.raises(ConfigurationError) as info:
        validate_document(cls, doc, "file.yaml")
    message = str(info.value)
    assert message.startswith("file.yaml")
    for fragment in expected:
        assert fragment in message, f"{fragment!r} not in {message!r}"
    return message


# --- models.yaml (contracts/configuration.md §1) -----------------------------------------------


def test_duplicate_model_id_is_rejected() -> None:
    doc = models_doc()
    model(doc, 2)["id"] = "fast-small"
    _reject(ModelsFile, doc, "models[2]", "duplicate")


def test_reserved_auto_model_id_is_rejected() -> None:
    # `auto` requests automatic routing (spec FR-001.2), so no model may use it as its id.
    doc = models_doc()
    model(doc, 2)["id"] = "auto"
    _reject(ModelsFile, doc, "models[2]", "id", "reserved for automatic routing")


@pytest.mark.parametrize("model_id", ["auto-fast", "autopilot", "my-auto", "auto.v2"])
def test_ids_merely_containing_auto_are_accepted(model_id: str) -> None:
    doc = models_doc()
    model(doc, 2)["id"] = model_id
    assert validate_document(ModelsFile, doc, "models.yaml").models[2].id == model_id


def test_capabilities_without_chat_are_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["capabilities"] = ["structured_output"]
    _reject(ModelsFile, doc, "models[0]", "fast-small", "chat")


def test_unknown_capability_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["capabilities"] = ["chat", "telepathy"]
    _reject(ModelsFile, doc, "models[0]", "capabilities")


def test_unknown_provider_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["provider"] = "acme"
    _reject(ModelsFile, doc, "models[0]", "provider")


def test_unknown_classification_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["priorities"] = {"trivial": 10}
    _reject(ModelsFile, doc, "models[0]", "priorities")


def test_negative_price_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["pricing"]["input_per_mtok"] = "-1"
    _reject(ModelsFile, doc, "models[0]", "pricing.input_per_mtok")


def test_non_positive_context_window_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["context_window"] = 0
    _reject(ModelsFile, doc, "models[0]", "context_window")


def test_priority_outside_range_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["priorities"] = {"simple": 1001}
    _reject(ModelsFile, doc, "models[0]", "priorities")


def test_empty_priorities_are_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["priorities"] = {}
    _reject(ModelsFile, doc, "models[0]", "priorities")


def test_empty_allowed_policies_are_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["allowed_policies"] = []
    _reject(ModelsFile, doc, "models[0]", "allowed_policies")


def test_undeclared_policy_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["allowed_policies"] = ["general", "secret-club"]
    _reject(ModelsFile, doc, "models[0]", "fast-small", "allowed_policies", "secret-club")


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_missing_api_key_env_is_rejected_for_hosted_providers(provider: str) -> None:
    doc = models_doc()
    doc["providers"] = {}
    model(doc, 0)["provider"] = provider
    del model(doc, 0)["api_key_env"]
    _reject(ModelsFile, doc, "models[0]", "api_key_env")


def test_invalid_api_key_env_name_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["api_key_env"] = "openai-key"
    _reject(ModelsFile, doc, "models[0]", "api_key_env")


def test_missing_api_base_is_rejected_for_vllm() -> None:
    doc = models_doc()
    del model(doc, 1)["api_base"]
    _reject(ModelsFile, doc, "models[1]", "onprem-llama", "api_base")


@pytest.mark.parametrize(
    "url",
    ["http://user:pw@vllm.internal:8000/v1", "http://vllm.internal:8000/v1?token=abc"],
    ids=["userinfo", "query-string"],
)
def test_api_base_with_userinfo_or_query_is_rejected(url: str) -> None:
    doc = models_doc()
    model(doc, 1)["api_base"] = url
    message = _reject(ModelsFile, doc, "models[1]", "api_base")
    assert "pw@" not in message
    assert "token=abc" not in message


def test_mock_block_on_non_mock_provider_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["mock"] = {"behavior": "echo"}
    _reject(ModelsFile, doc, "models[0]", "mock")


def test_retry_after_on_non_rate_limited_behavior_is_rejected() -> None:
    doc = models_doc()
    model(doc, 2)["mock"] = {"behavior": "echo", "retry_after_s": 2.0}
    _reject(ModelsFile, doc, "models[2]", "retry_after_s")


def test_fixed_content_on_non_fixed_behavior_is_rejected() -> None:
    doc = models_doc()
    model(doc, 2)["mock"] = {"behavior": "echo", "fixed_content": "hello"}
    _reject(ModelsFile, doc, "models[2]", "fixed_content")


def test_mock_under_providers_is_rejected() -> None:
    doc = models_doc()
    doc["providers"]["mock"] = {"credentials": "optional"}
    _reject(ModelsFile, doc, "providers", "mock")


def test_bad_credentials_value_is_rejected() -> None:
    doc = models_doc()
    doc["providers"]["openai"] = {"credentials": "sometimes"}
    _reject(ModelsFile, doc, "providers.openai.credentials")


def test_required_vllm_model_without_api_key_env_is_rejected() -> None:
    doc = models_doc()
    doc["providers"]["vllm"] = {"credentials": "required"}
    _reject(ModelsFile, doc, "models[1]", "onprem-llama", "api_key_env")


def test_literal_api_key_field_is_rejected() -> None:
    doc = models_doc()
    model(doc, 0)["api_key"] = "not-really-a-key"
    message = _reject(ModelsFile, doc, "models[0]", "api_key")
    assert "not-really-a-key" not in message


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("provider_model", "sk-proj-abcdefghijklmnopqrstuvwx"),
        ("provider_model", "sk-ant-api03-abcdefghijklmnopqrstuv"),
        ("provider_model", "AIzaSyA1b2C3d4E5f6G7h8I9j0KLMNOPQRS"),
        ("provider_model", "Zx9Qv7Lm2Np4Rt6Yw8Bc1Df3Gh5Jk0AsXyZ"),
        ("provider_model", "0123456789abcdef0123456789abcdef"),
    ],
    ids=["openai-style", "anthropic-style", "google-style", "high-entropy", "hex"],
)
def test_secret_looking_values_are_rejected(field: str, value: str) -> None:
    doc = models_doc()
    model(doc, 0)[field] = value
    message = _reject(ModelsFile, doc, "models[0]", field)
    assert value not in message


def test_secret_in_mock_content_is_rejected() -> None:
    doc = models_doc()
    model(doc, 2)["mock"] = {"behavior": "fixed", "fixed_content": "key sk-abcdefghijklmnopqrst"}
    message = _reject(ModelsFile, doc, "models[2].mock.fixed_content")
    assert "sk-abcdefghijklmnopqrst" not in message


def test_ordinary_names_are_not_mistaken_for_secrets() -> None:
    doc = models_doc()
    model(doc, 0)["id"] = "task-runner-with-a-long-hyphenated-name-for-tests"
    model(doc, 1)["provider_model"] = "hosted_vllm/meta-llama/Llama-3.1-8B-Instruct-long-name"
    validate_document(ModelsFile, doc, "models.yaml")


def test_models_file_version_other_than_1_is_rejected() -> None:
    doc = models_doc()
    doc["version"] = 2
    _reject(ModelsFile, doc, "version")


def test_error_text_never_contains_the_offending_value() -> None:
    doc = models_doc()
    model(doc, 0)["context_window"] = "ninety-nine-bottles"
    message = _reject(ModelsFile, doc, "file.yaml", "models[0]", "fast-small", "context_window")
    assert "ninety-nine-bottles" not in message


# --- routing.yaml (contracts/configuration.md §2) ----------------------------------------------


@pytest.mark.parametrize(
    "thresholds",
    [
        {"moderate_min_tokens": 2000, "complex_min_tokens": 2000},
        {"complex_min_tokens": 40000, "long_context_min_tokens": 32000},
    ],
    ids=["moderate>=complex", "complex>=long_context"],
)
def test_routing_token_threshold_ordering_is_enforced(thresholds: dict[str, int]) -> None:
    doc = routing_doc()
    doc["thresholds"].update(thresholds)
    _reject(RoutingFile, doc, "tokens")


def test_routing_turn_threshold_ordering_is_enforced() -> None:
    doc = routing_doc()
    doc["thresholds"]["moderate_min_turns"] = 8
    _reject(RoutingFile, doc, "turns")


@pytest.mark.parametrize(
    ("keywords", "fragment"),
    [
        (["Analyze"], "lowercase"),
        (["analyze", "analyze"], "unique"),
        (["analyze", "  "], "empty"),
    ],
    ids=["uppercase", "duplicate", "empty"],
)
def test_routing_keyword_rules_are_enforced(keywords: list[str], fragment: str) -> None:
    doc = routing_doc()
    doc["keywords"]["reasoning"] = keywords
    _reject(RoutingFile, doc, "keywords.reasoning", fragment)


def test_routing_classification_capabilities_must_cover_all_classifications() -> None:
    doc = routing_doc()
    del doc["classification_capabilities"]["simple"]
    _reject(RoutingFile, doc, "classification_capabilities", "simple")


def test_routing_version_other_than_1_is_rejected() -> None:
    doc = routing_doc()
    doc["version"] = 2
    _reject(RoutingFile, doc, "version")


# --- clients.yaml (contracts/configuration.md §3) ----------------------------------------------


def test_duplicate_client_id_is_rejected() -> None:
    doc = clients_doc()
    doc["clients"][1]["client_id"] = "app-one"
    _reject(ClientsFile, doc, "clients[1]", "duplicate")


def test_duplicate_key_hash_is_rejected_without_printing_it() -> None:
    doc = clients_doc()
    doc["clients"][1]["key_sha256"] = VALID_HASH_A
    message = _reject(ClientsFile, doc, "clients[1]", "app-two", "key_sha256")
    assert VALID_HASH_A not in message


def test_bad_hash_format_is_rejected() -> None:
    doc = clients_doc()
    doc["clients"][0]["key_sha256"] = "NOT-A-HASH"
    message = _reject(ClientsFile, doc, "clients[0]", "key_sha256")
    assert "NOT-A-HASH" not in message


def test_unknown_client_policy_is_rejected() -> None:
    doc = clients_doc()
    doc["clients"][1]["policies"] = ["vip"]
    clients = validate_document(ClientsFile, doc, "clients.yaml")
    with pytest.raises(ConfigurationError) as info:
        check_client_policies(clients, ["general", "internal-only"], "clients.yaml")
    message = str(info.value)
    assert "clients.yaml" in message
    assert "clients[1]" in message
    assert "app-two" in message
    assert "vip" in message


def test_clients_version_other_than_1_is_rejected() -> None:
    doc = clients_doc()
    doc["version"] = 3
    _reject(ClientsFile, doc, "version")


def test_documents_are_not_mutated() -> None:
    doc = models_doc()
    original = copy.deepcopy(doc)
    validate_document(ModelsFile, doc, "models.yaml")
    assert doc == original


# --- Amendment A1: Groq, OpenRouter, provider prefixes, billing (T084) ---------------------------

GROQ_MODEL = "groq/llama-3.1-8b-instant"
OPENROUTER_MODEL = "openrouter/meta-llama/llama-3.3-70b-instruct:free"


def hosted_entry(provider: str, provider_model: str, **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": f"{provider}-model",
        "provider": provider,
        "provider_model": provider_model,
        "capabilities": ["chat"],
        "context_window": 8192,
        "pricing": {"input_per_mtok": "0", "output_per_mtok": "0"},
        "billing": "free",
        "priorities": {"simple": 100},
        "allowed_policies": ["general"],
        "api_key_env": f"{provider.upper()}_API_KEY",
    }
    entry.update(overrides)
    return entry


def with_entry(entry: dict[str, Any], **top_level: Any) -> dict[str, Any]:
    doc = models_doc()
    doc["models"].append(entry)
    doc.update(top_level)
    return doc


def test_valid_groq_and_openrouter_entries_are_accepted() -> None:
    doc = models_doc()
    doc["models"] += [
        hosted_entry("groq", GROQ_MODEL),
        hosted_entry("openrouter", OPENROUTER_MODEL),
    ]
    models = validate_document(ModelsFile, doc, "models.yaml")
    assert {m.id: m.provider for m in models.models}["groq-model"] is Provider.GROQ
    assert {m.id: m.provider for m in models.models}["openrouter-model"] is Provider.OPENROUTER


@pytest.mark.parametrize("provider", ["groq", "openrouter"])
def test_api_key_env_is_required_for_free_tier_providers(provider: str) -> None:
    entry = hosted_entry(provider, GROQ_MODEL if provider == "groq" else OPENROUTER_MODEL)
    del entry["api_key_env"]
    _reject(ModelsFile, with_entry(entry), "models[3]", "api_key_env", provider)


def test_prefix_table_covers_every_provider() -> None:
    assert set(PROVIDER_MODEL_PREFIXES) == set(Provider)


WRONG_PREFIX_CASES = [
    ("openai", "anthropic/claude-sonnet-4-5"),
    ("anthropic", "openai/gpt-4o-mini"),
    ("gemini", "openai/gpt-4o-mini"),
    ("groq", "openai/gpt-4o"),
    ("openrouter", "groq/llama-3.1-8b-instant"),
    ("vllm", "openai/gpt-4o-mini"),
    ("mock", "openai/gpt-4o-mini"),
]


@pytest.mark.parametrize(("provider", "provider_model"), WRONG_PREFIX_CASES)
def test_provider_prefix_mismatch_is_rejected(provider: str, provider_model: str) -> None:
    entry = hosted_entry(provider, provider_model)
    if provider == "vllm":
        entry["api_base"] = "http://vllm.internal:8000/v1"
        del entry["api_key_env"]
    if provider == "mock":
        del entry["api_key_env"]
    expected = PROVIDER_MODEL_PREFIXES[Provider(provider)] + "/"
    message = _reject(ModelsFile, with_entry(entry), "models[3]", "provider_model", expected)
    assert provider_model not in message


@pytest.mark.parametrize(
    "provider_model",
    ["OpenAI/gpt-4o-mini", "groq/", "groq", "/llama-3.1-8b-instant"],
    ids=["wrong-case", "no-identifier", "no-separator", "empty-prefix"],
)
def test_malformed_prefixes_are_rejected(provider_model: str) -> None:
    provider = "openai" if provider_model.startswith("OpenAI") else "groq"
    entry = hosted_entry(provider, provider_model)
    _reject(ModelsFile, with_entry(entry), "models[3]", "provider_model")


def test_disabled_model_with_wrong_prefix_is_still_rejected() -> None:
    entry = hosted_entry("groq", "openai/gpt-4o", enabled=False)
    _reject(ModelsFile, with_entry(entry), "models[3]", "provider_model", "groq/")


def test_free_model_with_a_price_is_rejected_for_real_providers() -> None:
    entry = hosted_entry(
        "groq", GROQ_MODEL, pricing={"input_per_mtok": "0.10", "output_per_mtok": "0"}
    )
    _reject(ModelsFile, with_entry(entry), "models[3]", "billing 'free'", "zero")


def test_priced_mock_model_stays_valid_and_free() -> None:
    doc = models_doc()
    doc["models"][2]["pricing"] = {"input_per_mtok": "3.00", "output_per_mtok": "15.00"}
    models = validate_document(ModelsFile, doc, "models.yaml")
    assert models.models[2].resolved_billing.value == "free"


def test_mock_model_declared_paid_is_rejected() -> None:
    doc = models_doc()
    doc["models"][2]["billing"] = "paid"
    _reject(ModelsFile, doc, "models[2]", "mock-general", "paid")


def test_billing_defaults() -> None:
    models = validate_document(ModelsFile, models_doc(), "models.yaml")
    billing = {m.id: m.resolved_billing.value for m in models.models}
    assert billing == {"fast-small": "paid", "onprem-llama": "paid", "mock-general": "free"}


@pytest.mark.parametrize("explicit", [True, False], ids=["explicit-paid", "default-paid"])
def test_paid_model_on_free_only_policy_is_rejected(explicit: bool) -> None:
    doc = models_doc()
    doc["policies"].append("free-dev")
    doc["free_only_policies"] = ["free-dev"]
    paid = doc["models"][0]
    paid["allowed_policies"] = ["general", "free-dev"]
    if explicit:
        paid["billing"] = "paid"
    _reject(ModelsFile, doc, "models[0]", "fast-small", "free-dev")


def test_free_model_on_free_only_policy_is_accepted() -> None:
    doc = with_entry(hosted_entry("groq", GROQ_MODEL, allowed_policies=["free-dev"]))
    doc["policies"].append("free-dev")
    doc["free_only_policies"] = ["free-dev"]
    models = validate_document(ModelsFile, doc, "models.yaml")
    assert models.free_only_policies == ["free-dev"]


def test_undeclared_free_only_policy_is_rejected() -> None:
    doc = models_doc()
    doc["free_only_policies"] = ["ghost"]
    _reject(ModelsFile, doc, "free_only_policies", "ghost")


def test_openrouter_free_model_strings_are_not_secrets() -> None:
    entry = hosted_entry("openrouter", "openrouter/deepseek/deepseek-r1-0528-qwen3-8b:free")
    validate_document(ModelsFile, with_entry(entry), "models.yaml")


@pytest.mark.parametrize(
    "relative_path",
    ["config/models.yaml", "config/models.mock.yaml", "tests/fixtures/models.test.yaml"],
)
def test_existing_configurations_still_validate(relative_path: str) -> None:
    raw = yaml.safe_load((REPO_ROOT / relative_path).read_text(encoding="utf-8"))
    validate_document(ModelsFile, raw, relative_path)
