# Data Model: Intelligent Multi-LLM Gateway MVP

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

The MVP has no database. Every entity is either loaded from configuration at startup and then
never changed, or created for a single request and dropped afterwards. The model is split into
three groups:

- **Domain entities** — frozen standard-library dataclasses in `intelliroute.domain`.
- **Configuration schemas** — Pydantic models in `intelliroute.infrastructure.config`.
- **API schemas** — Pydantic models in `intelliroute.api.schemas`.

Each boundary maps its validated input into domain objects (research R3). For chat requests, the
API layer (`api/mappers.py`) does the mapping, so the application and domain layers never see API
schemas.

---

## 1. Enumerations (domain)

| Enum | Values |
|------|--------|
| `Classification` | `simple`, `moderate`, `complex_reasoning`, `structured_extraction` |
| `Capability` | `chat`, `structured_output`, `tool_calling`, `vision`, `advanced_reasoning`, `long_context` |
| `Provider` | `openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `vllm`, `mock` |
| `BillingTier` | `free`, `paid` (Amendment A1; spec FR-010.5) |
| `AvailabilityReason` | `enabled`, `disabled_in_config`, `credentials_missing` |
| `ExclusionReason` | `policy_restricted`, `missing_capability`, `unavailable`, `not_configured_for_classification`, `context_window_exceeded` (listed in evaluation order, spec FR-005.2) |
| `DecidingFactor` | `explicit_request`, `single_candidate`, `priority`, `cost_tiebreak`, `identifier_tiebreak` |
| `ExecutionStatus` | `success`, `invalid_request`, `model_not_found`, `unsupported_capability`, `no_eligible_model`, `no_available_models`, `provider_timeout`, `provider_error`, `internal_error` (same values as spec FR-007.1) |
| `ProviderErrorCategory` | `transient_timeout` (timeouts), `transient` (connection errors, rate limits, retryable 5xx), `permanent` (everything else). The first two together are the **retryable errors** (research R12); "transient" in enum and code names means "retryable". |
| `ProviderExecutionStatus` | `succeeded`, `timeout`, `transient_error`, `permanent_error`, `malformed_response`, `not_executed` |
| `CredentialPolicy` | `required`, `optional` |
| `MockBehaviorKind` | `echo`, `fixed`, `timeout`, `connection_error`, `transient`, `rate_limited`, `error`, `transient_then_success`, `no_usage`, `malformed` (spec FR-006.2) |

The `authentication_error` status never appears in a RoutingRecord: requests that fail
authentication get no routing record (FR-007.1 covers authenticated requests only). They are
logged as a separate `auth_rejected` event that contains no key material. Body-size rejections
(413) depend on when the limit is detected (spec FR-001.8; Phase 7 finding C1):
- **Declared `Content-Length` over the limit**: rejected before authentication, so no routing
  record. Logged as a `request_rejected` event with no client identity and no body content.
- **Body without an honest `Content-Length`**: counted while it is read, after authentication.
  An authenticated request then gets exactly one minimal record with status `invalid_request`
  (§2.11), and its `request_rejected` event also carries `client_id`. Still no body content.

Unknown paths and unsupported methods (404/405 `invalid_request`, spec FR-009.2) never reach
authentication, so they get no routing record.

---

## 2. Domain entities

### 2.1 `ModelDefinition`

One routable model, built from a validated `ModelConfig` (section 3.2) at startup.

| Field | Type | Rules |
|-------|------|-------|
| `model_id` | `str` | Unique across the registry; `^[a-z0-9][a-z0-9._-]{0,63}$`; must not be the reserved value `auto` (spec FR-001.2). This is the public id clients see and send. |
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
| `billing` | `BillingTier` | Default `paid`; `mock` models are always `free`. A `free` model of a non-mock provider has `input_price_per_mtok` = `output_price_per_mtok` = 0; mock models may carry synthetic prices for cost-ranking tests. Never a routing input (spec FR-005.4, FR-010.5). |
| `execution` | `ExecutionTarget` | `api_key_env: str or None`, `api_base: str or None`, `mock: MockBehavior or None`. Used only by infrastructure; never serialized to clients. `MockBehavior` = `kind: MockBehaviorKind`, `latency_ms: int ≥ 0` (simulated slowness), `fixed_content: str or None` (only with `fixed`), `retry_after_s: float ≥ 0 or None` (only with `rate_limited`). |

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
layers. The hash never leaves the auth component. `client_id` is also the tenant identifier for
the single-organization MVP. The plaintext key is never stored. A presented key shorter than 22
characters is rejected before hashing (spec FR-002.5).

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

The parts of a chat request that the domain is allowed to see. It is built in the **API layer**
(`api/mappers.py`) from the validated API schema, after the configurable message and image
limits are checked (spec FR-001.8). The only message content it carries is `user_texts`, for
keyword rules. It never carries the `user` field.

| Field | Type | Notes |
|-------|------|-------|
| `requested_model` | `str` | `auto` or a model id. |
| `user_texts` | `tuple[str, ...]` | Text content of `user`-role messages only; used for keyword rules. |
| `text_part_chars` | `tuple[int, ...]` | Character count of each text content part, across all messages and roles (each value ≥ 0), so the estimator can apply ⌈chars ÷ 4⌉ per part (spec FR-005.7). Carries counts only, never content. `all_text_chars` is a derived read-only property: the sum of these values. *(Owner-approved resolution, Phase 3: replaces the earlier stored `all_text_chars` field, which couldn't support per-part rounding.)* |
| `message_count` | `int` | |
| `turn_count` | `int` | Number of `user` messages. |
| `image_count` | `int` | Number of `image_url` content parts. |
| `has_tools` | `bool` | True if `tools` is non-empty. |
| `structured_output_requested` | `bool` | True if `response_format.type` is `json_object` or `json_schema`. |
| `max_output_tokens` | `int or None` | `max_completion_tokens`, otherwise `max_tokens`. |

### 2.6 `ClassificationResult`

`classification: Classification`, `matched_rules: tuple[str, ...]` (for example
`("keyword:step by step",)`, `("response_format",)`, `("default",)`; `response_format` is the
structured-output signal, since `RoutingRequest` carries only `structured_output_requested`), and
`estimated_input_tokens: int`.

### 2.7 `CandidateEvaluation`

`model_id: str`, `eligible: bool`, `exclusion: ExclusionReason or None`,
`priority: int or None`, `estimated_cost_usd: Decimal or None`.

`estimated_cost_usd` is the exact, unrounded `Decimal` from spec FR-005.7:
`(estimated_input_tokens × input_price_per_mtok + reserved_output_tokens × output_price_per_mtok) / 1_000_000`.
It is never computed through `float`. Ranking compares these exact values.

> **Two costs, one name** (Phase 7 finding L5): this field is the **pre-routing estimate**, made
> before execution to rank candidates; it appears to clients only inside `routing_reason`.
> `RoutingRecord.estimated_cost_usd` and `RoutingMetadata.estimated_cost_usd` (§2.11, §4) are the
> **usage-based cost**, computed after execution from reported usage, and `0.000000` for free
> models. Documentation must always say which one it means.

### 2.8 `RoutingDecision`

| Field | Type | Notes |
|-------|------|-------|
| `classification` | `ClassificationResult` | |
| `required_capabilities` | `frozenset[Capability]` | |
| `mode` | `"auto"` or `"explicit"` | |
| `selected` | `ModelDefinition` | Present only when a model was selected. |
| `deciding_factor` | `DecidingFactor` | |
| `candidates` | `tuple[CandidateEvaluation, ...]` | Automatic: all models, in `model_id` order. Explicit: only the named model (research R8). |
| `considered_count` | `int` | Authorized candidates (after step 1). Restricted models are never counted here. Explicit: always 1. |
| `excluded_counts` | `Mapping[ExclusionReason, int]` | Steps 2–5 only (client-facing). |
| `policy_restricted_count` | `int` | **Operator-only**: written to the log record, never serialized to clients. Explicit: 0, because no other model is evaluated. |
| `reason` | `str` | Human-readable explanation (FR-005.5). |

A `RoutingDecision` exists only when routing succeeded. When routing fails, the domain raises
one of these errors (spec FR-005.2):

| Error | Raised at |
|-------|-----------|
| `NoAvailableModelsError` | step 0 |
| `ModelNotFoundError` | step 1, explicit request |
| `NoAuthorizedModelsError` → 403 `no_eligible_model` | step 1, automatic routing |
| `UnsupportedCapabilityError(unsatisfied: frozenset[Capability])` | step 2. Automatic: research R6. Explicit: the required capabilities missing from the named model (research R8). |
| `NoEligibleModelError(excluded_counts)` | steps 3–5. Explicit: a single entry, `unavailable` or `context_window_exceeded` (research R8). |

**Reason template** (deterministic):

```text
Classified as <classification> (<matched rules>); required capabilities: <capabilities>.
<considered> authorized candidate(s) considered; excluded: <exclusions>.
Selected <model_id> by <deciding_factor> (priority <p>, est. cost $<c>).
```

Formatting rules (exact; T039 asserts complete strings):

- The three sentences are joined by single spaces into one line.
- `<classification>` and `<deciding_factor>` are the enum values (for example
  `complex_reasoning`, `cost_tiebreak`).
- `<matched rules>`: `ClassificationResult.matched_rules` joined with `", "`, in the classifier's
  order (never re-sorted).
- `<capabilities>`: the required capability values sorted alphabetically, joined with `", "`.
- `<considered>`: `considered_count`.
- `<exclusions>`: `<reason>=<n>` entries for steps 2–5 in `ExclusionReason` enum order, joined
  with `", "`. Reasons with a zero count are left out, and the text is `none` when nothing was
  excluded. `policy_restricted` never appears.
- `<p>`: the selected model's priority for the classification. Explicit requests show `n/a`,
  because priority plays no part in explicit selection (FR-001.3).
- `<c>`: the selected candidate's exact `estimated_cost_usd` quantized with `Decimal` to exactly
  six decimal places (`Decimal("0.000001")`, the default `ROUND_HALF_EVEN`), with no `float`
  conversion, for example `0.003072`. Rounding is for display only; ranking uses exact values.

Example (automatic; a one-message `hello` request, 6 estimated input tokens, from a `general`
client against `tests/fixtures/models.test.yaml`):
`Classified as simple (default); required capabilities: chat. 14 authorized candidate(s) considered; excluded: unavailable=2, not_configured_for_classification=1. Selected mock-general by priority (priority 100, est. cost $0.000000).`

Example (explicit `mock-alpha` from an `internal-only` client; tools present, 42 estimated input
tokens, default 1,024-token reserve, so (42 × 1.00 + 1024 × 2.00) / 1,000,000):
`Classified as moderate (tools); required capabilities: chat, tool_calling. 1 authorized candidate(s) considered; excluded: none. Selected mock-alpha by explicit_request (priority n/a, est. cost $0.002090).`

Client-facing explanations and errors never mention policy-restricted models (not by name, and
not as a count). The only model id that appears is the selected model.

### 2.9 `ExecutionResult` (returned by the `ModelExecutor` port)

`message: AssistantMessage` (role, content, and tool_calls, passed through unchanged),
`finish_reason: str`, `usage: TokenUsage or None` (`prompt_tokens`, `completion_tokens`,
`total_tokens`), `attempt_latency_ms: float` (the duration of this one provider attempt; see the
latency definitions in §2.11), `provider_response_id: str or None`.

### 2.10 `ProviderError` (raised by the executor)

`category: ProviderErrorCategory`, `status_code: int or None`, `error_class: str`,
`retry_after_s: float or None` (the provider's `Retry-After` in seconds, when available and
parseable; never negative). It never carries provider message text.

### 2.11 `RoutingRecord`

The per-request metadata from FR-007.
- **Assembly and emission**: the application layer assembles the record. The request middleware
  finalizes its latency fields after the response is prepared and emits it as exactly one
  `routing_decision` structured log event (research R20). A subset is projected into the response.
- **Pre-service failures**: if an authenticated request fails before the service runs (for
  example, a 400 from schema validation or the message and image limits), the error handler
  assembles a minimal record (request id, client id, status, and the requested model if it was
  parsed). When the body limit is passed while an authenticated request's body is being read
  (413, spec FR-001.8), the request middleware assembles the minimal record itself, with status
  `invalid_request` and `requested_model` empty (the body was never parsed), and emits it
  through the normal finalization path.
- **Serialization**: `to_log_dict()` returns a JSON-serializable `dict` that round-trips through
  `json.dumps`/`json.loads` without loss (spec NFR-014, check 1).

| Field | Type | Present |
|-------|------|---------|
| `request_id` | `str` (`req_` + 26-char ULID-like or uuid4 hex) | always |
| `client_id` | `str` (also the tenant identifier) | always |
| `requested_model` | `str` | always (empty if the body couldn't be parsed) |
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
| `latency_ms` | `float` | always. Set by the middleware: from request arrival until the response is prepared (spec SC-009); excludes the record write. |
| `provider_latency_ms` | `float` | always (0 if never executed). The whole provider-execution phase: all attempts plus retry waits. |
| `overhead_ms` | `float` | always. Set by the middleware: `latency_ms − provider_latency_ms`. |
| `usage` | `TokenUsage or None` | when the provider reports it |
| `estimated_cost_usd` | `str (Decimal) or None` | when usage is known. Usage-based: `(usage.prompt_tokens × input_price_per_mtok + usage.completion_tokens × output_price_per_mtok) / 1_000_000` in exact `Decimal`, serialized with exactly six decimal places (`Decimal("0.000001")`, `ROUND_HALF_EVEN`, formatted with `"f"`, as in §2.8). It is `"0.000000"` for models with `billing: free`, including mock models with synthetic prices (spec FR-007.1, FR-010.5). Distinct from the pre-routing estimate in `routing_reason` (§2.7, §2.8). |
| `status` | `ExecutionStatus` | always |

Must never contain prompt content, response content, API keys, key hashes, `api_key_env`
values, `api_base`, or the client-supplied `user` value (spec FR-001.9, FR-007.4).

**Latency definitions** (used consistently by the spec, contracts, research R20, and feature 002):

| Measure | Field | Definition |
|---------|-------|------------|
| Attempt latency | `ExecutionResult.attempt_latency_ms` | Duration of one provider attempt. |
| Total provider execution latency | `RoutingRecord.provider_latency_ms` (also `RoutingMetadata.provider_latency_ms`) | The whole provider-execution phase: all attempts plus retry waits. |
| Gateway overhead | `RoutingRecord.overhead_ms` | `latency_ms − provider_latency_ms`. |
| Gateway latency | `RoutingRecord.latency_ms` | Middleware-measured, from request arrival until the response is prepared; excludes the record write. |
| End-to-end request latency | not recorded by the gateway | Measured by the client (for example the benchmark load generator); informational only (spec SC-009). |

**State transitions** (per request):

```text
received ─declared Content-Length > max_request_bytes→ 413 payload_too_large [request_rejected event, no record]
   │
authenticated? ─no→ 401 [auth_rejected event, no record]
   │yes (ClientContext stored on the request)
body read ─running byte count > max_request_bytes→ 413 payload_too_large, status=invalid_request (minimal record, emitted by the middleware)
   │
validated (body parsed only after authentication) ─malformed JSON/schema/unsupported param/message or image limit→ status=invalid_request (400, minimal record)
   │
mapped to domain objects in the API layer (RoutingRequest + ProviderRequest)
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
executing ⟲ same model; retry only retryable errors; attempts ≤ 1 + retry_count;
   │        wait = max(backoff, Retry-After); never past the total request deadline
   ├─ success → status=success
   ├─ timeout on final attempt → status=provider_timeout
   └─ other failure → status=provider_error
(any unexpected exception) → status=internal_error (500), handled by the request middleware
   (spec FR-009.5): sanitized 500 if no response has started; exactly one record
response prepared → middleware sets latency_ms and overhead_ms → emits routing_decision
```

### 2.12 `ProviderRequest` (per request; defined in `domain/ports.py`)

The payload that the application layer passes to the `ModelExecutor` port. The API layer builds
it alongside `RoutingRequest`. Routing logic (classification, eligibility, ranking) never reads
it.

| Field | Type | Notes |
|-------|------|-------|
| `messages` | `tuple[Mapping[str, Any], ...]` | Full messages, unchanged, including tool calls and image parts when enabled. This is the only full-content carrier. |
| `params` | `Mapping[str, Any]` | The forwarded parameters from spec FR-001.6 that the client actually set (for example `temperature`, `max_tokens`, `response_format`, `tools`, `tool_choice`, `stop`, `seed`). Unknown fields never appear here. |
| `user` | `str or None` | Forwarded to the provider unchanged. Never logged or copied elsewhere (spec FR-001.9). |

**Lifecycle**: one `ProviderRequest` object represents one execution lifecycle. The API mapper
creates it once per HTTP request, and every attempt within that request's `RetryPolicy.run`
receives the same object (research R11; the mock executor's `transient_then_success` state
relies on object identity). `messages` are counted only through `domain/tokens.py`
`count_message_parts` (research R11).

The per-attempt timeout is passed to `ModelExecutor.execute(model, request, timeout_s)` as a
separate argument (research R2).

### 2.13 `ChatOutcome` and `ChatFailed` (application layer; `application/outcomes.py`)

The application service's two results (Phase 6 readiness finding M2). The module imports only
`intelliroute.domain` and `application/records.py`; the API layer imports it. Nothing in
`application` imports `api`, so there is no dependency cycle.

| Type | Fields | Meaning |
|------|--------|---------|
| `ChatOutcome` | `result: ExecutionResult`, `record: RoutingRecord`, `selected: ModelDefinition` | Success. The route builds the response from `result` and `selected` (public id, provider), and puts `record` on the request state. |
| `ChatFailed` (exception) | `status: ExecutionStatus`, `record: RoutingRecord`, `cause: RoutingError or ProviderError or None` | A routing or provider failure, with its fully assembled record. `cause` is already sanitized: domain errors carry only the caller's requested id or capability names, and `ProviderError` carries no provider text (research R12). `cause` is `None` only when the deadline passed before any attempt. |

The service raises `ChatFailed` for every **expected** failure. Unexpected exceptions are not
wrapped; they propagate to the middleware (spec FR-009.5). The API exception handler (T063) maps
`ChatFailed` to HTTP using the cause type first, because `no_eligible_model` has two statuses:

| `cause` | `status` | HTTP | `code` |
|---------|----------|------|--------|
| `NoAvailableModelsError` | `no_available_models` | 503 | `no_available_models` |
| `ModelNotFoundError` | `model_not_found` | 404 | `model_not_found` |
| `NoAuthorizedModelsError` | `no_eligible_model` | 403 | `no_eligible_model` |
| `UnsupportedCapabilityError` | `unsupported_capability` | 422 | `unsupported_capability` |
| `NoEligibleModelError` | `no_eligible_model` | 503 | `no_eligible_model` |
| `ProviderError` or `None` | `provider_timeout` | 504 | `provider_timeout` |
| `ProviderError` | `provider_error` | 502 | `provider_error` |

`provider_timeout` versus `provider_error` comes from `ExecutionOutcome.status` (research R12).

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
| `INTELLIROUTE_DEFAULT_TIMEOUT_S` | `default_timeout_s: float` | `30.0` (> 0); per-attempt timeout |
| `INTELLIROUTE_RETRY_COUNT` | `retry_count: int` | `2` (0–2); retries after the first attempt |
| `INTELLIROUTE_RETRY_BACKOFF_BASE_S` | `retry_backoff_base_s: float` | `0.5` (≥ 0); delay before retry *n* = base × 2^(n−1) |
| `INTELLIROUTE_TOTAL_DEADLINE_S` | `total_deadline_s: float` | `60.0` (> 0); total request deadline (spec FR-006.3) |
| `INTELLIROUTE_MAX_REQUEST_BYTES` | `max_request_bytes: int` | `1048576` (> 0); body-size limit (spec FR-001.8) |
| `INTELLIROUTE_MAX_MESSAGES` | `max_messages: int` | `256` (≥ 1) |
| `INTELLIROUTE_MAX_IMAGES` | `max_images: int` | `0` (≥ 0); 0 disables image inputs |
| `INTELLIROUTE_LOG_QUEUE_CAPACITY` | `log_queue_capacity: int` | `10000` (≥ 1); bounded logging queue; records beyond it are dropped and counted (research R14) |
| `INTELLIROUTE_LOG_LEVEL` | `log_level: str` | `INFO` |
| `INTELLIROUTE_HOST` / `INTELLIROUTE_PORT` | `host: str` / `port: int` | `0.0.0.0` / `8000`; bind address used by the `python -m intelliroute` entry point (spec NFR-013) |
| `INTELLIROUTE_DOCS_ENABLED` | `docs_enabled: bool` | `true`; serves the informational `/docs`, `/redoc`, `/openapi.json` pages. Production deployments should set `false` (spec FR-001.7) |

Provider credentials are read from whatever environment variable names the models file declares
(for example `OPENAI_API_KEY`). They are never fields of `Settings`. `Settings` is read only in
the composition root (`api/app.py`), which passes plain values to the application layer
(`RetryPolicy`) and the API layer (middleware and mapper limits).

### 3.2 `ModelsFile` → `ModelConfig`

```text
ModelsFile {
  version: 1,
  policies: list[str],
  free_only_policies: list[str] = [],   # ⊆ policies; only `free` models may allow them (FR-010.5)
  providers: dict[Provider, { credentials: CredentialPolicy = optional }] = {},   # mock not allowed
  models: list[ModelConfig]   (may be empty; an empty registry is valid → health "degraded")
}
ModelConfig {
  id (identifier pattern; never the reserved `auto`), provider, provider_model (must start with the provider's LiteLLM prefix), capabilities: list[Capability],
  context_window: int>0, pricing: {input_per_mtok: Decimal>=0, output_per_mtok: Decimal>=0},
  enabled: bool=true, priorities: dict[Classification, int 0..1000] (non-empty),
  allowed_policies: list[str] (non-empty, ⊆ policies),
  billing: BillingTier | null (null → `paid`, or `free` for provider mock),
  timeout_s: float>0 | null, api_key_env: ENV_NAME | null, api_base: HttpUrl | null,
  mock: { behavior: MockBehaviorKind, latency_ms: int>=0, fixed_content: str|null, retry_after_s: float>=0|null } | null  (only if provider=mock; retry_after_s only with behavior=rate_limited)
}
```

Checks that span several fields:

- Model ids are unique.
- `capabilities` includes `chat`.
- `api_key_env` is required for `openai`, `anthropic`, `gemini`, `groq`, and `openrouter`.
- `api_base` is required for `vllm`.
- `provider_model` starts with the provider's LiteLLM prefix: `openai/`, `anthropic/`,
  `gemini/`, `groq/`, `openrouter/`, `hosted_vllm/` (vllm), or `mock/` (spec FR-006.4;
  owner-approved). Exact, case-sensitive match on the text before the first `/`, with a
  non-empty identifier after it; enforced for every entry during configuration loading.
- `billing: free` on a non-mock provider requires both prices to be 0 (mock models are always
  free and may carry synthetic prices); a `mock` model can't be declared `paid`; a
  `paid` model's `allowed_policies` must not include any of `free_only_policies` (spec
  FR-010.5).
- `free_only_policies` ⊆ `policies`.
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

Mirrors `RoutingRules` (section 2.4), plus:

| Field | Type | Rules |
|-------|------|-------|
| `RoutingFile.version` | `int` | Must equal `1`. Any other value fails startup. |

### 3.4 `ClientsFile` → `ClientConfig`

```text
ClientsFile { version: 1, clients: list[ClientConfig] }
ClientConfig { client_id, key_sha256: str (^[0-9a-f]{64}$), enabled: bool=true, policies: list[str] (non-empty) }
```

| Field | Type | Rules |
|-------|------|-------|
| `ClientsFile.version` | `int` | Must equal `1`. Any other value fails startup. |

Checks that span several files: client ids are unique, `key_sha256` values are unique, and every
client policy exists in `ModelsFile.policies`. Because of the last check, clients are validated
after the models file. A declared policy that no model allows, and a client whose policies match
no model, are valid (spec FR-010.7); such a client fails closed at request time.

---

## 4. API schemas (Pydantic v2)

The full wire format is in [contracts/openapi.yaml](./contracts/openapi.yaml). The table summarizes
the schemas.

| Schema | Purpose |
|--------|---------|
| `ChatCompletionRequest` | `model` (required), `messages` (min length 1), and the supported parameter set from spec FR-001.6. Supported parameters are validated and forwarded; any other field is ignored and not forwarded. Field rules are listed below. |
| `ChatMessage` | `role` ∈ {`system`, `developer`, `user`, `assistant`, `tool`}; `content`: a string, a list of `text` / `image_url` parts, or null (assistant with tool_calls); `name`, `tool_calls`, `tool_call_id`. |
| `ChatCompletionResponse` | OpenAI `chat.completion` object plus the `intelliroute: RoutingMetadata` extension. |
| `RoutingMetadata` | `request_id`, `selected_model`, `provider`, `classification`, `required_capabilities`, `deciding_factor`, `routing_reason`, `attempts`, `latency_ms`, `provider_latency_ms`, `estimated_cost_usd`. `latency_ms` here is provisional: the body is built before the middleware's final measurement, and `RoutingRecord.latency_ms` is the authoritative value. Never contains the `user` value. |
| `ErrorResponse` | `{"error": {"message", "type", "code", "param", "request_id"}}`. Field rules are listed below. |
| `ModelList` / `ModelInfo` | OpenAI `list` / `model` objects (`id`, `object`, `created`, `owned_by`), plus the `intelliroute` extension (provider, capabilities, context_window, pricing, billing, available, priorities). `created` is the gateway's startup time in Unix seconds, identical for every model and stable until restart (Phase 7 finding L2). Contains authorized models only (spec FR-001.5). |
| `HealthResponse` | `status`, `models_total`, `models_available`, `version`. |

**`ChatCompletionRequest` field rules.** A schema failure returns 400 `invalid_request` with
`param` set to the field path. The `user` value is never echoed.

| Field | Rule |
|-------|------|
| `ChatCompletionRequest.model` | Required string: `auto` or a model id. An id that doesn't match an authorized model yields 404 (spec FR-001.3). |
| `ChatCompletionRequest.messages` | Required list, length ≥ 1; at least one `user` message has non-blank text content. The configurable maximum count (default 256) is checked in the API mapper, not in the schema (spec FR-001.8). |
| `ChatCompletionRequest.stream` | Optional; must be absent or `false`. |
| `ChatCompletionRequest.temperature` | Optional number, 0 ≤ value ≤ 2. |
| `ChatCompletionRequest.top_p` | Optional number, 0 ≤ value ≤ 1. |
| `ChatCompletionRequest.n` | Optional; must be absent or `1`. |
| `ChatCompletionRequest.max_tokens` | Optional integer > 0. |
| `ChatCompletionRequest.max_completion_tokens` | Optional integer > 0. |
| `ChatCompletionRequest.response_format` | Optional object; `type` ∈ {`text`, `json_object`, `json_schema`}. |
| `ChatCompletionRequest.tools` | Optional list; every item has `type` = `function` and a `function` object. |
| `ChatCompletionRequest.user` | Optional string. Copied only into `ProviderRequest.user` (spec FR-001.9). |

Image parts (`image_url`) are valid in the schema. The configurable image limit (default 0) is
checked in the API mapper (spec FR-001.8).

**`ErrorResponse` field rules.**

| Field | Rule |
|-------|------|
| `ErrorResponse.message` | Human-readable. Never contains provider messages, stack traces, credentials, or submitted values. |
| `ErrorResponse.type` | Equals `code`, except `authentication_error` (401) and `invalid_request_error` (400, 404/405 `invalid_request`, 413). |
| `ErrorResponse.code` | One of: `invalid_api_key` (401), `payload_too_large` (413), `invalid_request` (400; also 404 for an unknown path and 405 for an unsupported method), `model_not_found` (404), `unsupported_capability` (422), `no_eligible_model` (403 or 503), `no_available_models` (503), `provider_timeout` (504), `provider_error` (502), `internal_error` (500). See spec FR-009.2. |
| `ErrorResponse.param` | The field path for 400 schema errors (for example `messages` or `messages[2].content[0]`), `model` for 404 `model_not_found`, otherwise null (including 400 for malformed JSON). |
| `ErrorResponse.request_id` | Always present; equals the `X-IntelliRoute-Request-Id` header. |
