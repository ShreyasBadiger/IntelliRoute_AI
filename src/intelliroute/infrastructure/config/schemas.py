"""Configuration file schemas (data-model.md §3; contracts/configuration.md §1–§3; research R10).

Every schema forbids unknown keys and is frozen. `validate_document` turns validation failures into
a `ConfigurationError` whose text names the file, the entry index and id, and the field path, but
never the offending value (spec FR-009.3).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from decimal import Decimal
from typing import Annotated, Any, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
    model_validator,
)

from intelliroute.domain.models import AUTO_MODEL_ID, IDENTIFIER_PATTERN
from intelliroute.domain.types import (
    BillingTier,
    Capability,
    Classification,
    CredentialPolicy,
    MockBehaviorKind,
    Provider,
)

ID_REGEX = IDENTIFIER_PATTERN.pattern
ENV_NAME_REGEX = r"^[A-Z][A-Z0-9_]*$"
KEY_SHA256_REGEX = r"^[0-9a-f]{64}$"
PROVIDERS_REQUIRING_API_KEY_ENV = frozenset(
    {Provider.OPENAI, Provider.ANTHROPIC, Provider.GEMINI, Provider.GROQ, Provider.OPENROUTER}
)

# LiteLLM routes by the provider_model prefix while the gateway picks the credential by the
# configured provider; requiring them to agree keeps each key with its own vendor (FR-006.4).
PROVIDER_MODEL_PREFIXES: dict[Provider, str] = {
    Provider.OPENAI: "openai",
    Provider.ANTHROPIC: "anthropic",
    Provider.GEMINI: "gemini",
    Provider.GROQ: "groq",
    Provider.OPENROUTER: "openrouter",
    Provider.VLLM: "hosted_vllm",
    Provider.MOCK: "mock",
}

_SECRET_PREFIXES = (
    re.compile(r"(?<![A-Za-z0-9])sk-(?:ant-)?[A-Za-z0-9_\-]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{10,}"),
)
_LONG_TOKEN = re.compile(r"[A-Za-z0-9+=_\-]{32,}")
_HEX = re.compile(r"^[0-9a-fA-F]+$")

ModelT = TypeVar("ModelT", bound=BaseModel)


class ConfigurationError(Exception):
    """Invalid configuration. The message never contains configured or secret values."""


def looks_like_secret(value: str) -> bool:
    """True for common API-key shapes and for long high-entropy base64- or hex-like runs."""
    if any(p.search(value) for p in _SECRET_PREFIXES):
        return True
    for match in _LONG_TOKEN.finditer(value):
        token = match.group(0)
        if _HEX.match(token):
            return True
        has_digit = any(c.isdigit() for c in token)
        if has_digit and any(c.isupper() for c in token) and any(c.islower() for c in token):
            return True
    return False


def _iter_strings(value: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_strings(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_strings(item, f"{path}[{index}]")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- models.yaml --------------------------------------------------------------------------------


class ProviderConfig(_Strict):
    credentials: CredentialPolicy = CredentialPolicy.OPTIONAL


class PricingConfig(_Strict):
    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(ge=0)


class MockConfig(_Strict):
    """data-model.md §2.1 `MockBehavior` as configured."""

    behavior: MockBehaviorKind
    latency_ms: int = Field(default=0, ge=0)
    fixed_content: str | None = None
    retry_after_s: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _behavior_specific_fields(self) -> MockConfig:
        if self.fixed_content is not None and self.behavior is not MockBehaviorKind.FIXED:
            raise ValueError("fixed_content is only allowed with behavior 'fixed'")
        if self.retry_after_s is not None and self.behavior is not MockBehaviorKind.RATE_LIMITED:
            raise ValueError("retry_after_s is only allowed with behavior 'rate_limited'")
        return self


class ModelConfig(_Strict):
    """One model entry (data-model.md §3.2 `ModelConfig`)."""

    id: str = Field(pattern=ID_REGEX)
    provider: Provider
    provider_model: str = Field(min_length=1)
    capabilities: list[Capability] = Field(min_length=1)
    context_window: int = Field(gt=0)
    pricing: PricingConfig
    enabled: bool = True
    priorities: dict[Classification, Annotated[int, Field(ge=0, le=1000)]] = Field(min_length=1)
    allowed_policies: list[str] = Field(min_length=1)
    timeout_s: float | None = Field(default=None, gt=0)
    api_key_env: str | None = Field(default=None, pattern=ENV_NAME_REGEX)
    api_base: HttpUrl | None = None
    billing: BillingTier | None = None
    mock: MockConfig | None = None

    @field_validator("id")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value == AUTO_MODEL_ID:
            raise ValueError(
                f"'{AUTO_MODEL_ID}' is reserved for automatic routing and cannot be a model id"
            )
        return value

    @property
    def resolved_billing(self) -> BillingTier:
        """data-model.md §3.2 `ModelConfig.billing`: omitted means `paid`, or `free` for mock."""
        if self.billing is not None:
            return self.billing
        return BillingTier.FREE if self.provider is Provider.MOCK else BillingTier.PAID

    @model_validator(mode="after")
    def _cross_field_rules(self) -> ModelConfig:
        if Capability.CHAT not in self.capabilities:
            raise ValueError("capabilities must include 'chat'")
        if self.provider in PROVIDERS_REQUIRING_API_KEY_ENV and self.api_key_env is None:
            raise ValueError(f"api_key_env is required for provider '{self.provider.value}'")
        if self.provider is Provider.VLLM and self.api_base is None:
            raise ValueError("api_base is required for provider 'vllm'")
        if self.api_base is not None:
            if self.api_base.username is not None or self.api_base.password is not None:
                raise ValueError("api_base must not contain user information")
            if self.api_base.query:
                raise ValueError("api_base must not contain a query string")
        if self.mock is not None and self.provider is not Provider.MOCK:
            raise ValueError("a mock block is only allowed when provider is 'mock'")
        if self.provider is Provider.MOCK and self.billing is BillingTier.PAID:
            raise ValueError("billing 'paid' is not allowed for provider 'mock'")
        if (
            self.resolved_billing is BillingTier.FREE
            and self.provider is not Provider.MOCK
            and (self.pricing.input_per_mtok != 0 or self.pricing.output_per_mtok != 0)
        ):
            raise ValueError("billing 'free' requires zero input and output prices")
        expected = PROVIDER_MODEL_PREFIXES[self.provider]
        prefix, separator, identifier = self.provider_model.partition("/")
        if prefix != expected or not separator or not identifier:
            raise ValueError(
                f"provider_model must start with the '{expected}/' prefix for provider"
                f" '{self.provider.value}', followed by a model identifier"
            )
        return self


class ModelsFile(_Strict):
    """data-model.md §3.2 `ModelsFile`."""

    version: Literal[1]
    policies: list[Annotated[str, Field(min_length=1)]]
    free_only_policies: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    providers: dict[Provider, ProviderConfig] = Field(default_factory=dict)
    models: list[ModelConfig]

    @model_validator(mode="before")
    @classmethod
    def _reject_secret_looking_values(cls, data: Any) -> Any:
        for path, value in _iter_strings(data, ""):
            if looks_like_secret(value):
                raise ValueError(
                    f"{path} looks like a secret; reference credentials only by environment"
                    " variable name (api_key_env)"
                )
        return data

    @model_validator(mode="after")
    def _cross_entry_rules(self) -> ModelsFile:
        if Provider.MOCK in self.providers:
            raise ValueError("providers must not list 'mock' (mock never uses credentials)")
        declared = set(self.policies)
        seen: set[str] = set()
        vllm_required = (
            self.providers.get(Provider.VLLM, ProviderConfig()).credentials
            is CredentialPolicy.REQUIRED
        )
        for index, entry in enumerate(self.models):
            where = f"models[{index}] (id '{entry.id}')"
            if entry.id in seen:
                raise ValueError(f"{where}: duplicate model id")
            seen.add(entry.id)
            undeclared = sorted(set(entry.allowed_policies) - declared)
            if undeclared:
                raise ValueError(
                    f"{where}: allowed_policies has undeclared policies: {', '.join(undeclared)}"
                )
            if (
                vllm_required
                and entry.provider is Provider.VLLM
                and entry.enabled
                and entry.api_key_env is None
            ):
                raise ValueError(
                    f"{where}: api_key_env is required because provider 'vllm' requires credentials"
                )
        free_only = set(self.free_only_policies)
        undeclared_free_only = sorted(free_only - declared)
        if undeclared_free_only:
            raise ValueError(
                "free_only_policies has undeclared policies: " + ", ".join(undeclared_free_only)
            )
        for index, entry in enumerate(self.models):
            on_free_only = sorted(set(entry.allowed_policies) & free_only)
            if entry.resolved_billing is BillingTier.PAID and on_free_only:
                raise ValueError(
                    f"models[{index}] (id '{entry.id}'): a paid model can't allow free-only"
                    f" policies: {', '.join(on_free_only)}"
                )
        return self


# --- routing.yaml -------------------------------------------------------------------------------


class ThresholdsConfig(_Strict):
    moderate_min_tokens: int = 300
    moderate_min_turns: int = 3
    complex_min_tokens: int = 2000
    complex_min_turns: int = 8
    long_context_min_tokens: int = 32000
    default_output_reserve_tokens: int = 1024

    @model_validator(mode="after")
    def _ordering(self) -> ThresholdsConfig:
        if not self.moderate_min_tokens < self.complex_min_tokens < self.long_context_min_tokens:
            raise ValueError(
                "tokens thresholds must satisfy moderate_min_tokens < complex_min_tokens"
                " < long_context_min_tokens"
            )
        if not self.moderate_min_turns < self.complex_min_turns:
            raise ValueError("turns thresholds must satisfy moderate_min_turns < complex_min_turns")
        return self


class KeywordsConfig(_Strict):
    reasoning: list[str]
    extraction: list[str]

    @field_validator("reasoning", "extraction")
    @classmethod
    def _keyword_rules(cls, keywords: list[str]) -> list[str]:
        if any(not k.strip() for k in keywords):
            raise ValueError("keywords must not be empty")
        if any(k != k.lower() for k in keywords):
            raise ValueError("keywords must be lowercase")
        if len(set(keywords)) != len(keywords):
            raise ValueError("keywords must be unique")
        return keywords


def _default_classification_capabilities() -> dict[Classification, list[Capability]]:
    return {
        Classification.STRUCTURED_EXTRACTION: [Capability.STRUCTURED_OUTPUT],
        Classification.COMPLEX_REASONING: [Capability.ADVANCED_REASONING],
        Classification.MODERATE: [],
        Classification.SIMPLE: [],
    }


class RoutingFile(_Strict):
    """routing.yaml; mirrors data-model.md §2.4 `RoutingRules` (and `RoutingFile.version`)."""

    version: Literal[1]
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)
    keywords: KeywordsConfig
    classification_capabilities: dict[Classification, list[Capability]] = Field(
        default_factory=_default_classification_capabilities
    )

    @field_validator("classification_capabilities")
    @classmethod
    def _covers_all_classifications(
        cls, value: dict[Classification, list[Capability]]
    ) -> dict[Classification, list[Capability]]:
        missing = sorted(c.value for c in Classification if c not in value)
        if missing:
            raise ValueError(f"must cover every classification; missing: {', '.join(missing)}")
        return value


# --- clients.yaml -------------------------------------------------------------------------------


class ClientConfig(_Strict):
    """data-model.md §3.4 `ClientConfig`."""

    client_id: str = Field(pattern=ID_REGEX)
    key_sha256: str = Field(pattern=KEY_SHA256_REGEX, repr=False)
    enabled: bool = True
    policies: list[str] = Field(min_length=1)


class ClientsFile(_Strict):
    """data-model.md §3.4 `ClientsFile`."""

    version: Literal[1]
    clients: list[ClientConfig]

    @model_validator(mode="after")
    def _unique_ids_and_hashes(self) -> ClientsFile:
        ids: set[str] = set()
        hashes: set[str] = set()
        for index, client in enumerate(self.clients):
            where = f"clients[{index}] (client_id '{client.client_id}')"
            if client.client_id in ids:
                raise ValueError(f"{where}: duplicate client_id")
            if client.key_sha256 in hashes:
                raise ValueError(f"{where}: key_sha256 duplicates another client's hash")
            ids.add(client.client_id)
            hashes.add(client.key_sha256)
        return self


def check_client_policies(clients: ClientsFile, declared: Iterable[str], source: str) -> None:
    """Every client policy must be declared in the models file (data-model.md §3.4)."""
    declared_set = set(declared)
    problems = []
    for index, client in enumerate(clients.clients):
        unknown = sorted(set(client.policies) - declared_set)
        if unknown:
            problems.append(
                f"clients[{index}] (client_id '{client.client_id}'): policies not declared in the"
                f" models file: {', '.join(unknown)}"
            )
    if problems:
        raise ConfigurationError(f"{source}: " + "; ".join(problems))


# --- error formatting ---------------------------------------------------------------------------

_ENTRY_ID_KEYS = {"models": "id", "clients": "client_id"}


def _format_location(loc: Sequence[int | str], raw: Any) -> str:
    path = ""
    for item in loc:
        path += f"[{item}]" if isinstance(item, int) else (f".{item}" if path else str(item))
    if len(loc) >= 2 and loc[0] in _ENTRY_ID_KEYS and isinstance(loc[1], int):
        id_key = _ENTRY_ID_KEYS[str(loc[0])]
        try:
            entry_id = raw[loc[0]][loc[1]].get(id_key)
        except (KeyError, IndexError, TypeError, AttributeError):
            entry_id = None
        if isinstance(entry_id, str) and IDENTIFIER_PATTERN.match(entry_id):
            prefix = f"{loc[0]}[{loc[1]}]"
            path = f"{prefix} (id '{entry_id}')" + path[len(prefix) :]
    return path or "<document>"


def _format_message(error: Any) -> str:
    message = str(error["msg"])
    return message.removeprefix("Value error, ")


def validate_document(model_cls: type[ModelT], raw: Any, source: str) -> ModelT:
    """Validate a parsed YAML document; raise `ConfigurationError` without echoing any value."""
    try:
        return model_cls.model_validate(raw)
    except ValidationError as exc:
        problems = [
            f"{_format_location(err['loc'], raw)}: {_format_message(err)}"
            for err in exc.errors(include_input=False, include_url=False)
        ]
        raise ConfigurationError(f"{source}: " + "; ".join(problems)) from None
