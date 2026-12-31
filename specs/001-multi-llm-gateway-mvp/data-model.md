# Data Model: Intelligent Multi-LLM Gateway MVP

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

The MVP has no database. Every entity is either loaded from configuration at startup and then
never changed, or created for a single request and dropped afterwards. The model is split into
three groups:

- **Domain entities** — frozen standard-library dataclasses in `intelliroute.domain`.
- **Configuration schemas** — Pydantic models in `intelliroute.infrastructure.config`.
- **API schemas** — Pydantic models in `intelliroute.api.schemas`.

Each boundary maps its validated input into domain objects (research R3).

---

## 1. Enumerations (domain)

| Enum | Values |
|------|--------|
| `Classification` | `simple`, `moderate`, `complex_reasoning`, `structured_extraction` |
| `Capability` | `chat`, `structured_output`, `tool_calling`, `vision`, `advanced_reasoning`, `long_context` |
| `Provider` | `openai`, `anthropic`, `gemini`, `vllm`, `mock` |
| `AvailabilityReason` | `enabled`, `disabled_in_config`, `credentials_missing` |
| `ExclusionReason` | `policy_restricted`, `missing_capability`, `unavailable`, `not_configured_for_classification`, `context_window_exceeded` (listed in evaluation order, spec FR-005.2) |
| `DecidingFactor` | `explicit_request`, `single_candidate`, `priority`, `cost_tiebreak`, `identifier_tiebreak` |
| `ExecutionStatus` | `success`, `invalid_request`, `model_not_found`, `unsupported_capability`, `no_eligible_model`, `no_available_models`, `provider_timeout`, `provider_error`, `internal_error` (same values as spec FR-007.1) |
| `ProviderErrorCategory` | `transient_timeout`, `transient`, `permanent` |
| `ProviderExecutionStatus` | `succeeded`, `timeout`, `transient_error`, `permanent_error`, `malformed_response`, `not_executed` |
| `CredentialPolicy` | `required`, `optional` |

The `authentication_error` status never appears in a RoutingRecord: requests that fail
authentication get no routing record (FR-007.1 covers authenticated requests only). They are
logged as a separate `auth_rejected` event that contains no key material.

---

## 2. Domain entities

### 2.1 `ModelDefinition`

One routable model, built from a validated `ModelConfig` (section 3.2) at startup.

| Field | Type | Rules |
|-------|------|-------|
| `model_id` | `str` | Unique across the registry; `^[a-z0-9][a-z0-9._-]{0,63}$`. This is the public id clients see and send. |
| `provider` | `Provider` | |
| `provider_model` | `str` | Model string passed to the executor (for example `openai/gpt-4o-mini`). Never exposed through the API. |
| `capabilities` | `frozenset[Capability]` | Non-empty and must include `chat`. |
| `context_window` | `int` | > 0 (tokens). |
| `input_price_per_mtok` | `Decimal` | ≥ 0 (USD per 1M input tokens). |
| `output_price_per_mtok` | `Decimal` | ≥ 0 (USD per 1M output tokens). |
| `available` | `bool` | Effective availability, after the credential check at startup. |
| `availability_reason` | `AvailabilityReason` | |
| `priorities` | `Mapping[Classification, int]` | Values from 0 to 1000; higher means preferred. A classification that is left out makes the model ineligible for it (Clarification Q1). |
| `allowed_policies` | `frozenset[str]` | Non-empty; every entry is a policy name defined in the registry. |
| `timeout_s` | `float` | > 0. Inherits the global default when not set in config. |
| `execution` | `ExecutionTarget` | `api_key_env: str or None`, `api_base: str or None`, `mock: MockBehavior or None`. Used only by infrastructure; never serialized to clients. |

### 2.2 `ModelRegistry`

A container that is never changed after it is built.

- `models: tuple[ModelDefinition, ...]`, sorted by `model_id` when loaded, so the order in the
  configuration file never affects routing (spec FR-005.4). The tuple may be empty.
- `policies: frozenset[str]`.
- Methods: `get(model_id)`, `available_count()` (used by step 0, and by `/health`), and
  `authorized_for(policies)` (used by step 1, and by `/v1/models`).

### 2.3 `ApiClient`

| Field | Type | Rules |
|-------|------|-------|
| `client_id` | `str` | Unique; `^[a-z0-9][a-z0-9._-]{0,63}$`. |
| `key_sha256` | `bytes` (32) | Unique across clients. Never logged. |
| `enabled` | `bool` | |
| `policies` | `frozenset[str]` | Every entry must exist in the registry's policies. |

After authentication, the API layer hands only `ClientContext(client_id, policies)` to the inner
layers. The hash never leaves the auth component.

### 2.4 `RoutingRules` (from `routing.yaml`)

| Field | Type | Default |
|-------|------|---------|
| `moderate_min_tokens` | `int` | 300 |
| `moderate_min_turns` | `int` | 3 |
| `complex_min_tokens` | `int` | 2000 |
| `complex_min_turns` | `int` | 8 |
| `long_context_min_tokens` | `int` | 32000 |
| `default_output_reserve_tokens` | `int` | 1024 |
| `reasoning_keywords` | `tuple[str, ...]` | see `config/routing.yaml` |
| `extraction_keywords` | `tuple[str, ...]` | see `config/routing.yaml` |
| `classification_capabilities` | `Mapping[Classification, frozenset[Capability]]` | `structured_extraction → {structured_output}`, `complex_reasoning → {advanced_reasoning}` |

Rules: `moderate_min_tokens < complex_min_tokens < long_context_min_tokens`,
`moderate_min_turns < complex_min_turns`, and keyword lists contain non-empty lowercase strings
with no duplicates.

### 2.5 `RoutingRequest` (per request)

The parts of a chat request that the domain is allowed to see. It is built in the application
layer from the API schema.

| Field | Type | Notes |
|-------|------|-------|
| `requested_model` | `str` | `auto` or a model id. |
| `user_texts` | `tuple[str, ...]` | Text content of `user`-role messages only; used for keyword rules. |
| `all_text_chars` | `int` | Total characters across all message text parts. |
| `message_count` | `int` | |
| `turn_count` | `int` | Number of `user` messages. |
| `image_count` | `int` | Number of `image_url` content parts. |
| `has_tools` | `bool` | True if `tools` is non-empty. |
| `structured_output_requested` | `bool` | True if `response_format.type` is `json_object` or `json_schema`. |
| `max_output_tokens` | `int or None` | `max_completion_tokens`, otherwise `max_tokens`. |

### 2.6 `ClassificationResult`

`classification: Classification`, `matched_rules: tuple[str, ...]` (for example
`("keyword:step by step",)`, `("response_format:json_schema",)`, `("default",)`), and
`estimated_input_tokens: int`.

### 2.7 `CandidateEvaluation`

`model_id: str`, `eligible: bool`, `exclusion: ExclusionReason or None`,
`priority: int or None`, `estimated_cost_usd: Decimal or None`.

### 2.8 `RoutingDecision`

| Field | Type | Notes |
|-------|------|-------|
| `classification` | `ClassificationResult` | |
| `required_capabilities` | `frozenset[Capability]` | |
| `mode` | `"auto"` or `"explicit"` | |
| `selected` | `ModelDefinition` | Present only when a model was selected. |
| `deciding_factor` | `DecidingFactor` | |
| `candidates` | `tuple[CandidateEvaluation, ...]` | All models, in `model_id` order. |
| `considered_count` | `int` | Authorized candidates (after step 1). Restricted models are never counted here. |
| `excluded_counts` | `Mapping[ExclusionReason, int]` | Steps 2–5 only (client-facing). |
| `policy_restricted_count` | `int` | **Operator-only**: written to the log record, never serialized to clients. |
| `reason` | `str` | Human-readable explanation (FR-005.5). |

A `RoutingDecision` exists only when routing succeeded. When routing fails, the domain raises
one of these errors (spec FR-005.2):

| Error | Raised at |
|-------|-----------|
| `NoAvailableModelsError` | step 0 |
| `ModelNotFoundError` | step 1, explicit request |
| `NoAuthorizedModelsError` → 403 `no_eligible_model` | step 1, automatic routing |
| `UnsupportedCapabilityError(unsatisfied: frozenset[Capability])` | step 2 |
| `NoEligibleModelError(excluded_counts)` | steps 3–5 |

**Reason template** (deterministic):

```text
Classified as <classification> (<matched rules>); required capabilities: <sorted list>.
<considered> authorized candidate(s) considered; excluded: <reason>=<n>, ... .
Selected <model_id> by <deciding_factor> (priority <p>, est. cost $<c>).
```

Client-facing explanations and errors never mention policy-restricted models (not by name, and
not as a count). The only model id that appears is the selected model.

### 2.9 `ExecutionResult` (returned by the `ModelExecutor` port)

`message: AssistantMessage` (role, content, and tool_calls, passed through unchanged),
`finish_reason: str`, `usage: TokenUsage or None` (`prompt_tokens`, `completion_tokens`,
`total_tokens`), `provider_latency_ms: float`, `provider_response_id: str or None`.

### 2.10 `ProviderError` (raised by the executor)

`category: ProviderErrorCategory`, `status_code: int or None`, `error_class: str`. It never
carries provider message text.

### 2.11 `RoutingRecord`

The per-request metadata from FR-007. It is emitted as one structured log event and also
projected into the response.

| Field | Type | Present |
|-------|------|---------|
| `request_id` | `str` (`req_` + 26-char ULID-like or uuid4 hex) | always |
| `client_id` | `str` | always |
| `requested_model` | `str` | always |
| `classification` | `Classification or None` | once classified |
| `matched_rules` | `list[str]` | once classified |
| `required_capabilities` | `list[Capability]` | once resolved |
| `selected_model` | `str or None` | once selected |
| `provider` | `Provider or None` | once selected |
| `deciding_factor` | `DecidingFactor or None` | once selected |
| `routing_reason` | `str or None` | once routing finished (success or a domain error summary) |
| `excluded_counts` | `dict[str, int]` | once filtered (steps 2–5) |
| `policy_restricted_count` | `int or None` | operator log only; never sent to clients |
| `attempts` | `int` | 0 if never executed |
| `provider_execution_status` | `ProviderExecutionStatus` | always (`not_executed` if no provider call was made) |
| `provider_status_code` | `int or None` | when the provider returned an HTTP status |
| `latency_ms` | `float` | always (total time in the gateway) |
| `provider_latency_ms` | `float or None` | once executed |
| `usage` | `TokenUsage or None` | when the provider reports it |
| `estimated_cost_usd` | `str (Decimal) or None` | when usage is known |
| `status` | `ExecutionStatus` | always |

Must never contain prompt content, response content, API keys, key hashes, `api_key_env`
values, or `api_base`.

**State transitions** (per request):

```text
received ─auth fail→ [auth_rejected event, no record]
   │auth ok
validated ─schema/unsupported param→ status=invalid_request
   │
classified → capabilities resolved
   │
step 0 ─registry has no available model→ status=no_available_models (503)
   │
step 1 ─explicit model unknown/unauthorized→ status=model_not_found (404)
   │    ─auto, caller authorized for no models→ status=no_eligible_model (403)
step 2 ─no authorized model has all required capabilities→ status=unsupported_capability (422)
   │
steps 3–5 ─none remain→ status=no_eligible_model (503)
   │
selected
   │
executing ⟲ (retry same model on transient, attempts ≤ 1 + retry_count)
   ├─ success → status=success
   ├─ timeout on final attempt → status=provider_timeout
   └─ other failure → status=provider_error
(any unexpected exception) → status=internal_error (500)
```

---

## 3. Configuration schemas (infrastructure, Pydantic v2)

All configuration schemas use `model_config = ConfigDict(extra="forbid", frozen=True)`.
The authoritative field-level description is in
[contracts/configuration.md](./contracts/configuration.md).

### 3.1 `Settings` (`pydantic-settings`, environment prefix `INTELLIROUTE_`)

| Env var | Field | Default |
|---------|-------|---------|
| `INTELLIROUTE_MODELS_FILE` | `models_file: Path` | `config/models.yaml` |
| `INTELLIROUTE_ROUTING_FILE` | `routing_file: Path` | `config/routing.yaml` |
| `INTELLIROUTE_CLIENTS_FILE` | `clients_file: Path` | *(required; no default)* |
| `INTELLIROUTE_DEFAULT_TIMEOUT_S` | `default_timeout_s: float` | `30.0` (> 0) |
| `INTELLIROUTE_RETRY_COUNT` | `retry_count: int` | `1` (0–2) |
| `INTELLIROUTE_LOG_LEVEL` | `log_level: str` | `INFO` |
| `INTELLIROUTE_HOST` / `INTELLIROUTE_PORT` | | `0.0.0.0` / `8000` |

Provider credentials are read from whatever environment variable names the models file declares
(for example `OPENAI_API_KEY`). They are never fields of `Settings`.

### 3.2 `ModelsFile` → `ModelConfig`

```text
ModelsFile {
  version: 1,
  policies: list[str],
  providers: dict[Provider, { credentials: CredentialPolicy = optional }] = {},   # mock not allowed
  models: list[ModelConfig]   (may be empty; an empty registry is valid → health "degraded")
}
ModelConfig {
  id, provider, provider_model, capabilities: list[Capability],
  context_window: int>0, pricing: {input_per_mtok: Decimal>=0, output_per_mtok: Decimal>=0},
  enabled: bool=true, priorities: dict[Classification, int 0..1000] (non-empty),
  allowed_policies: list[str] (non-empty, ⊆ policies),
  timeout_s: float>0 | null, api_key_env: ENV_NAME | null, api_base: HttpUrl | null,
  mock: { behavior: enum, latency_ms: int>=0, fixed_content: str|null } | null  (only if provider=mock)
}
```

Checks that span several fields:

- Model ids are unique.
- `capabilities` includes `chat`.
- `api_key_env` is required for `openai`, `anthropic`, and `gemini`.
- `api_base` is required for `vllm`.
- `mock` is allowed only when `provider` is `mock`.
- Strings are scanned for secret-like patterns (research R10).
- `providers` must not contain `mock`. A `required` vllm provider means each of its enabled
  models must declare `api_key_env`.
- Every validation error names the model's position in the list and its `id`, plus the field
  path (FR-009.3).

**Credential resolution after validation** (spec FR-010.4; skipped for disabled models):

| Provider policy | Credential variable unset or empty |
|-----------------|-----------------------------------|
| `required` | **Startup fails**, naming the provider, model id, and variable name |
| `optional` or not declared | Model unavailable with `credentials_missing` |
| `mock` | Never checked |

### 3.3 `RoutingFile`

Mirrors `RoutingRules` (section 2.4). `version: 1`.

### 3.4 `ClientsFile` → `ClientConfig`

```text
ClientsFile { version: 1, clients: list[ClientConfig] }
ClientConfig { client_id, key_sha256: str (^[0-9a-f]{64}$), enabled: bool=true, policies: list[str] (non-empty) }
```

Checks that span several files: client ids are unique, `key_sha256` values are unique, and every
client policy exists in `ModelsFile.policies`. Because of the last check, clients are validated
after the models file.

---

## 4. API schemas (Pydantic v2)

The full wire format is in [contracts/openapi.yaml](./contracts/openapi.yaml). The table summarizes
the schemas.

| Schema | Purpose |
|--------|---------|
| `ChatCompletionRequest` | `model` (required), `messages` (min length 1), and the supported parameter set from spec FR-001.6. Supported parameters are validated and forwarded; any other field is ignored and not forwarded. `stream=true` and `n` > 1 are rejected. |
| `ChatMessage` | `role` ∈ {`system`, `developer`, `user`, `assistant`, `tool`}; `content`: a string, a list of `text` / `image_url` parts, or null (assistant with tool_calls); `name`, `tool_calls`, `tool_call_id`. |
| `ChatCompletionResponse` | OpenAI `chat.completion` object plus the `intelliroute: RoutingMetadata` extension. |
| `RoutingMetadata` | `request_id`, `selected_model`, `provider`, `classification`, `required_capabilities`, `deciding_factor`, `routing_reason`, `attempts`, `latency_ms`, `provider_latency_ms`, `estimated_cost_usd`. |
| `ErrorResponse` | `{"error": {"message", "type", "code", "param", "request_id"}}`. The `code` values and their HTTP statuses are listed in spec FR-009.2. |
| `ModelList` / `ModelInfo` | OpenAI `list` / `model` objects, plus the `intelliroute` extension (provider, capabilities, context_window, pricing, available, priorities). Contains authorized models only (spec FR-001.5). |
| `HealthResponse` | `status`, `models_total`, `models_available`, `version`. |

Request validation rules (failures → 400 `invalid_request_error`, with `param` set to the field
path):

- `messages` is not empty, and at least one `user` message has non-blank text content.
- `role` is a known value.
- `stream` is absent or false.
- `temperature` is from 0 to 2, `top_p` is from 0 to 1, and `n` = 1 (the MVP doesn't support
  `n` > 1).
- `max_tokens` and `max_completion_tokens` are > 0.
- `response_format.type` ∈ {`text`, `json_object`, `json_schema`}.
- `tools[].type` = `function`.
