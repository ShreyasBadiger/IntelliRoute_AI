"""Load and validate all configuration at startup (spec FR-010; data-model.md §3).

All three files are read and validated together; nothing is loaded partially (FR-010.2). Errors
name files, entries and fields but never configured or secret values (FR-009.3).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel

from intelliroute.domain.models import (
    ApiClient,
    ExecutionTarget,
    MockBehavior,
    ModelDefinition,
    RoutingRules,
)
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.types import AvailabilityReason, CredentialPolicy, Provider
from intelliroute.infrastructure.config.schemas import (
    ClientsFile,
    ConfigurationError,
    ModelConfig,
    ModelsFile,
    ProviderConfig,
    RoutingFile,
    check_client_policies,
    validate_document,
)
from intelliroute.infrastructure.config.settings import Settings
from intelliroute.infrastructure.logging import log_event

__all__ = ["ConfigurationError", "LoadedConfig", "load_configuration"]

logger = logging.getLogger("intelliroute.config")

ModelT = TypeVar("ModelT", bound=BaseModel)


@dataclass(frozen=True)
class LoadedConfig:
    registry: ModelRegistry
    rules: RoutingRules
    clients: tuple[ApiClient, ...]


def _read_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigurationError(f"{path}: file not found") from None
    except OSError as exc:
        raise ConfigurationError(f"{path}: cannot be read ({type(exc).__name__})") from None
    try:
        return yaml.safe_load(text)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise ConfigurationError(f"{path}: invalid YAML{where}") from None
    except yaml.YAMLError:
        raise ConfigurationError(f"{path}: invalid YAML") from None


def _load(model_cls: type[ModelT], path: Path, errors: list[str]) -> ModelT | None:
    try:
        return validate_document(model_cls, _read_yaml(path), str(path))
    except ConfigurationError as exc:
        errors.append(str(exc))
        return None


def _resolve_availability(
    entry: ModelConfig,
    providers: Mapping[Provider, ProviderConfig],
    environ: Mapping[str, str],
    errors: list[str],
) -> AvailabilityReason:
    if not entry.enabled:
        return AvailabilityReason.DISABLED_IN_CONFIG
    if entry.provider is Provider.MOCK or entry.api_key_env is None:
        return AvailabilityReason.ENABLED
    if environ.get(entry.api_key_env):
        return AvailabilityReason.ENABLED
    policy = providers.get(entry.provider, ProviderConfig()).credentials
    if policy is CredentialPolicy.REQUIRED:
        errors.append(
            f"provider '{entry.provider.value}' requires credentials: model '{entry.id}'"
            f" env var {entry.api_key_env} is not set"
        )
    return AvailabilityReason.CREDENTIALS_MISSING


def _to_definition(
    entry: ModelConfig, reason: AvailabilityReason, default_timeout_s: float
) -> ModelDefinition:
    mock = (
        MockBehavior(
            kind=entry.mock.behavior,
            latency_ms=entry.mock.latency_ms,
            fixed_content=entry.mock.fixed_content,
            retry_after_s=entry.mock.retry_after_s,
        )
        if entry.mock is not None
        else None
    )
    return ModelDefinition(
        model_id=entry.id,
        provider=entry.provider,
        provider_model=entry.provider_model,
        capabilities=frozenset(entry.capabilities),
        context_window=entry.context_window,
        input_price_per_mtok=entry.pricing.input_per_mtok,
        output_price_per_mtok=entry.pricing.output_per_mtok,
        available=reason is AvailabilityReason.ENABLED,
        availability_reason=reason,
        priorities=dict(entry.priorities),
        allowed_policies=frozenset(entry.allowed_policies),
        timeout_s=entry.timeout_s if entry.timeout_s is not None else default_timeout_s,
        billing=entry.resolved_billing,
        execution=ExecutionTarget(
            api_key_env=entry.api_key_env,
            api_base=str(entry.api_base) if entry.api_base is not None else None,
            mock=mock,
        ),
    )


def _to_rules(routing: RoutingFile) -> RoutingRules:
    t = routing.thresholds
    return RoutingRules(
        reasoning_keywords=tuple(routing.keywords.reasoning),
        extraction_keywords=tuple(routing.keywords.extraction),
        moderate_min_tokens=t.moderate_min_tokens,
        moderate_min_turns=t.moderate_min_turns,
        complex_min_tokens=t.complex_min_tokens,
        complex_min_turns=t.complex_min_turns,
        long_context_min_tokens=t.long_context_min_tokens,
        default_output_reserve_tokens=t.default_output_reserve_tokens,
        classification_capabilities={
            c: frozenset(caps) for c, caps in routing.classification_capabilities.items()
        },
    )


def load_configuration(
    settings: Settings, environ: Mapping[str, str] | None = None
) -> LoadedConfig:
    """Read, validate and map the models, routing and clients files; resolve credentials."""
    env = os.environ if environ is None else environ
    errors: list[str] = []
    models_file = _load(ModelsFile, settings.models_file, errors)
    routing_file = _load(RoutingFile, settings.routing_file, errors)
    clients_file = _load(ClientsFile, settings.clients_file, errors)
    if models_file is None or routing_file is None or clients_file is None:
        raise ConfigurationError("; ".join(errors))

    check_client_policies(clients_file, models_file.policies, str(settings.clients_file))

    reasons = {
        entry.id: _resolve_availability(entry, models_file.providers, env, errors)
        for entry in models_file.models
    }
    if errors:
        raise ConfigurationError(f"{settings.models_file}: " + "; ".join(errors))

    registry = ModelRegistry(
        (
            _to_definition(entry, reasons[entry.id], settings.default_timeout_s)
            for entry in models_file.models
        ),
        policies=models_file.policies,
    )
    clients = tuple(
        ApiClient(
            client_id=c.client_id,
            key_sha256=bytes.fromhex(c.key_sha256),
            enabled=c.enabled,
            policies=frozenset(c.policies),
        )
        for c in clients_file.clients
    )
    rules = _to_rules(routing_file)

    for model in registry.models:
        if not model.available:
            log_event(
                logger,
                "model_unavailable",
                logging.WARNING,
                model_id=model.model_id,
                reason=model.availability_reason.value,
            )
    log_event(
        logger,
        "config_loaded",
        models_total=len(registry.models),
        models_available=registry.available_count(),
        policies=len(registry.policies),
        clients=len(clients),
    )
    return LoadedConfig(registry=registry, rules=rules, clients=clients)
