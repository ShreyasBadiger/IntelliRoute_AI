# Phase 0 Research: Intelligent Multi-LLM Gateway MVP

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Date**: 2026-12-31

Every Technical Context item was resolved from the spec, the constitution, or the planning input.
No `NEEDS CLARIFICATION` items remain. Each entry below records the decision, the reason, and the
alternatives that were rejected.

---

## R1. Use of LiteLLM: the SDK call only, not the Router or Proxy

- **Decision**: The infrastructure adapter calls `litellm.acompletion(...)` for each request,
  passing the provider-qualified model string (for example `openai/gpt-4o-mini`,
  `anthropic/claude-...`, `gemini/...`, `hosted_vllm/...`), plus `api_key`, `api_base`,
  `timeout`, and `num_retries=0`. We do not use the LiteLLM Router or the LiteLLM Proxy server.
- **Rationale**:
  - IntelliRoute's own value is deterministic, policy-aware model selection (constitution
    Principle I), and it must be explainable.
  - The LiteLLM Router selects deployments with its own strategies (simple shuffle,
    least-busy, latency-based, cost-based) and does its own fallbacks. That would duplicate or
    override our decision and break FR-005.4 (determinism) and FR-009.4 (no fallback).
  - The SDK call alone covers provider adapters, request translation, and response normalization
    to the OpenAI format, which is exactly what Principle III says to reuse.
- **Alternatives considered**:
  - *LiteLLM Router with a custom routing strategy*: still pulls in Router lifecycle, cooldown and
    fallback behavior, and it ties the routing algorithm to LiteLLM, which NFR-006 forbids.
  - *LiteLLM Proxy as a sidecar*: adds a second service, so it is no longer a single application
    (NFR-013).

## R2. Retry ownership: the application layer, not LiteLLM `num_retries`

- **Decision**: A small retry policy in the application layer handles retries: up to
  `retry_count` extra attempts (default 1, range 0–2), only for errors in the `TRANSIENT` category
  (timeout, rate limit, provider 5xx or connection error). LiteLLM's own `num_retries` is set to 0.
- **Rationale**:
  - The spec requires transient-only retries on the same model, an exact attempt count in routing
    metadata (FR-009.4), and a total time bound of timeout × (retry count + 1) (FR-006.3).
  - LiteLLM's internal retries do not report how many attempts were made, and they retry error
    classes we would leave alone.
  - The loop is about 20 lines and fully unit-testable with the mock executor.
- **Trade-off**: this is a small, documented departure from "don't reimplement LiteLLM features"
  (Principle III). It is recorded in the plan's Complexity Tracking table.
- **Alternatives considered**:
  - *`num_retries=1` in LiteLLM*: the attempt count can't be observed, and the retry rules can't
    be controlled.
  - *The `tenacity` library*: an extra dependency for a trivial loop.

## R3. Domain model representation

- **Decision**: Domain entities (`ModelDefinition`, `RoutingDecision`, `ClassificationResult`, and
  others) are frozen standard-library `dataclasses` plus `enum.StrEnum`. Pydantic is used only at
  the boundaries: API schemas and YAML/environment configuration schemas. Each boundary converts
  its validated input into domain objects.
- **Rationale**:
  - The domain stays free of framework imports (Principle VII), comparisons are cheap and
    deterministic, and objects are immutable, so routing can't change shared state between
    concurrent requests.
  - Pydantic still does all external validation (NFR-003).
- **Trade-off**: there is a small amount of mapping code at the boundaries. We accept that cost
  for the purity and testability it buys.
- **Alternatives considered**:
  - *Pydantic models everywhere*: less mapping code, but it couples the domain to the
    serialization library and blurs which layer is responsible for validation.

## R4. Token estimation for classification and context-window checks

- **Decision**: The domain defines a `TokenEstimator` protocol. The default implementation is a
  deterministic heuristic:
  - `ceil(chars / 4)` for each text part;
  - plus 4 tokens of overhead per message;
  - plus a fixed 85 tokens per image part.
- **Rationale**:
  - The spec allows approximate estimation (see its Assumptions).
  - The heuristic is dependency-free, deterministic, and provider-agnostic.
  - Using `litellm.token_counter` would make the domain depend on LiteLLM (NFR-006).
- **Alternatives considered**:
  - *tiktoken*: specific to OpenAI tokenization, and an extra dependency.
  - *An infrastructure adapter that wraps `litellm.token_counter`*: possible later through the
    same protocol, but not needed for the MVP.

## R5. Rule-based classification design

- **Decision**: The classifier checks rules in a fixed precedence order. The first match wins.

  | Order | Classification | Matches when |
  |-------|----------------|--------------|
  | 1 | `structured_extraction` | `response_format.type` is `json_object` or `json_schema`, **or** a user message contains a configured extraction keyword (for example "extract", "as json", "json schema") |
  | 2 | `complex_reasoning` | a user message contains a reasoning keyword (for example "step by step", "analyze", "compare", "prove", "trade-off"), **or** estimated input tokens ≥ `complex_min_tokens` (default 2000), **or** conversation turns ≥ `complex_min_turns` (default 8) |
  | 3 | `moderate` | estimated input tokens ≥ `moderate_min_tokens` (default 300), **or** turns ≥ `moderate_min_turns` (default 3), **or** tools or images are present |
  | 4 | `simple` | none of the above |

  Keyword matching is case-insensitive, uses word boundaries, and checks only `user`-role text
  content. All thresholds and keyword lists live in `routing.yaml`. The classifier returns the
  label plus the list of rules that fired; the explanation uses that list.
- **Rationale**: This is deterministic (FR-004.2), configurable (FR-004.3), follows the spec's
  precedence (FR-004.4), and its outcome can be explained. Restricting to user messages keeps
  system prompts from pushing every request into a heavier classification.
- **Alternatives considered**: embedding or ML classifiers are out of scope. Scoring every rule
  and taking the maximum was rejected because it is harder to explain and to test.

## R6. Required-capability resolution and the outcome of each routing step

- **Decision**:
  - The required set always contains `chat`.
  - The classification adds capabilities through the configurable mapping in `routing.yaml`
    (`structured_extraction → structured_output`, `complex_reasoning → advanced_reasoning`).
  - Request features add more: tools → `tool_calling`, image parts → `vision`, and estimated
    input tokens ≥ `long_context_min_tokens` (default 32000) → `long_context`.
  - Routing outcomes follow spec FR-005.2: the step at which no candidates remain determines the
    result.
    - **Step 0**: if the registry has zero available models (empty, or all disabled or missing
      credentials), the request fails with HTTP 503 `no_available_models`. This is checked
      *before* the capability check, so an empty registry never produces a 422.
    - **Step 2**: HTTP 422 `unsupported_capability` happens only when no **authorized,
      configured** model (availability is ignored at this step) supports the whole required set.
      The error names the required capabilities that no authorized model offers. If each
      capability exists on some authorized model but no single model has all of them, the error
      says so and lists the whole combination.
- **Rationale**: Applies the resolution of CHK020. 503 means the gateway can't currently serve
  anything; 422 means *this caller's* request can never be satisfied by the models it may use.
- **Information disclosure**: capabilities are evaluated over the caller's authorized models only,
  so a 422 never shows whether a restricted model has a capability.

## R7. Eligibility pipeline, ranking, and tie-break

- **Decision**: The steps from spec FR-005.2 run in order. Each excluded model records the reason
  for the first step that rejected it.

  | Step | Reason code | Excludes a model when | Empty result |
  |------|-------------|------------------------|--------------|
  | 0 | — (global) | registry has no available model | 503 `no_available_models` |
  | 1 | `policy_restricted` | none of its allowed policies is granted to the caller | auto: 403 `no_eligible_model`; explicit: 404 `model_not_found` |
  | 2 | `missing_capability` | it lacks a required capability | 422 `unsupported_capability` |
  | 3 | `unavailable` | disabled in config, or optional credentials missing | 503 `no_eligible_model` |
  | 4 | `not_configured_for_classification` | no priority for the classification (auto only) | 503 `no_eligible_model` |
  | 5 | `context_window_exceeded` | estimated input + reserved output > context window | 503 `no_eligible_model` |

  - Reserved output is the request's `max_completion_tokens`, or else `max_tokens`, or else
    `default_output_reserve_tokens` (default 1024) (spec FR-005.7).
  - Ranking key: `(-priority[classification], estimated_cost, model_id)`. Model ids are unique,
    so this is a total order.
  - The registry is sorted by `model_id` when it is loaded, so the order in the YAML file has no
    effect (spec FR-005.4).
  - `estimated_cost = est_input × input_price + reserved_output × output_price` (prices are per
    1M tokens).
  - The explanation names the deciding factor:
    - `priority` if the top model's priority is strictly higher than the runner-up's;
    - otherwise `cost_tiebreak` if its cost is strictly lower;
    - otherwise `identifier_tiebreak`;
    - `single_candidate` if only one model is eligible;
    - `explicit_request` when the client named the model.
- **Restricted models stay hidden**: `considered_count` and client-facing `excluded_counts` cover
  only authorized models (steps 2–5). The `policy_restricted` count appears **only** in the
  operator log record, never in responses (spec FR-005.5, FR-007.5).

## R8. Explicit model requests (`model` ≠ `auto`)

- **Decision**:
  - After step 0, if the model id is unknown **or** not authorized for the caller, the gateway
    returns HTTP 404 `model_not_found`. The message, type, and code are byte-for-byte identical
    in both cases apart from `request_id`.
  - Otherwise steps 2, 3, and 5 apply to that single model (step 4 is skipped, because the client
    chose the model): a missing capability → 422, unavailable or context exceeded → 503
    `no_eligible_model`. The deciding factor is `explicit_request`.
  - The request is still classified, for metadata.
- **Rationale**: This follows FR-001.3 and the "never silently substitute" edge case. Returning
  404 matches OpenAI's own behavior for unknown models, and avoids leaking which restricted models
  exist (constitution Principle II, CHK021).

## R9. API key storage and authentication

- **Decision**:
  - The clients file (path in `INTELLIROUTE_CLIENTS_FILE`, normally a mounted secret and never
    committed) lists for each client: `client_id`, `key_sha256` (64 hex characters), `enabled`,
    and `policies`.
  - On each request the gateway reads the `Authorization: Bearer <key>` header and computes the
    SHA-256 of the key.
  - It looks up that hash with `hmac.compare_digest` against **every** configured hash, so the
    lookup takes the same time whether or not a key matches.
  - Duplicate hashes are rejected at startup.
  - The committed `config/clients.example.yaml` holds only a hash for a documented local
    development key.
- **Rationale**: Clarification Q3. Unsalted SHA-256 is enough because API keys are high-entropy
  random tokens (at least 32 bytes), not passwords.
- **Alternatives considered**:
  - *bcrypt or argon2*: slow by design, which adds per-request latency and works against SC-009;
    keys are already high-entropy.
  - *Plaintext keys in environment variables*: rejected in Q3.

## R10. Provider credentials and secret-like literals

- **Decision**:
  - Model entries reference credentials only by environment-variable *name* (`api_key_env:
    OPENAI_API_KEY`), and the name must match `^[A-Z][A-Z0-9_]*$`.
  - The configuration schemas use `extra="forbid"`, so a literal `api_key:` field fails
    validation.
  - Any string value in the model configuration that matches a common secret pattern (`sk-`,
    `sk-ant-`, `AIza`, or a long base64/hex-like run of 32 characters or more) fails validation,
    and the error names the field but not the value.
  - `api_base` URLs must not contain user information or query strings.
  - **Credential policy per provider** (spec FR-010.4): `models.yaml` has an optional top-level
    `providers:` map, for example `openai: {credentials: required}`. Any provider not listed
    defaults to `optional`. For each **enabled** model at startup:

    | Condition | Result |
    |-----------|--------|
    | The config itself is invalid (schema error, bad variable name, `api_key_env` missing for openai/anthropic/gemini, `credentials` declared for `mock`, a `required` vllm model with no `api_key_env`) | Startup fails |
    | The provider is `required` and the variable is unset or empty | Startup fails; the error names the provider, the model id, and the variable *name* |
    | The provider is `optional` and the variable is unset or empty | The model is unavailable with reason `credentials_missing`; logged once by model id |

    Disabled models are skipped. `mock` never needs credentials. `vllm` may omit `api_key_env`
    when its provider is optional.
- **Rationale**: FR-010.3, FR-010.4, and NFR-008. This keeps the constitution's fail-fast rule
  for invalid or production-critical configuration, while local development still works with mock
  models only (CHK071).

## R11. Mock provider for tests and local development

- **Decision**:
  - A `MockModelExecutor` implements the same `ModelExecutor` port as the LiteLLM adapter.
  - A `CompositeExecutor` sends each request to the mock executor when `provider: mock`, and to
    the LiteLLM adapter otherwise.
  - Mock behavior is set per model in YAML (`mock:` block):
    - `behavior`: one of `echo` (default), `fixed`, `timeout`, `error`, `transient_then_success`,
      `no_usage`, `malformed`;
    - optional `latency_ms` and `fixed_content`.
  - Mock responses are deterministic, and their token usage comes from the token estimator.
  - Separately, one adapter test calls the real LiteLLM adapter with LiteLLM's built-in
    `mock_response=` parameter, so the request translation and response normalization are
    exercised without any network call.
- **Rationale**: FR-006.2 and NFR-010. Every error path (timeout, transient, failure, missing
  usage, malformed response) can be reproduced in integration tests.
- **Alternatives considered**: HTTP-level mocking (`respx`) of provider endpoints is brittle
  across four providers, and it tests LiteLLM rather than our code.

## R12. LiteLLM exception mapping

- **Decision**: The adapter turns LiteLLM exceptions into domain `ProviderError`s with a category.
  Only the exception class name and HTTP status code are logged; provider messages are never
  passed to the client.

  | LiteLLM exception | Category | Client error |
  |-------------------|----------|--------------|
  | `Timeout` | `TRANSIENT_TIMEOUT` | `provider_timeout` (504) |
  | `RateLimitError`, `ServiceUnavailableError`, `InternalServerError`, `APIConnectionError` | `TRANSIENT` | `provider_error` (502) |
  | `AuthenticationError`, `PermissionDeniedError`, `BadRequestError`, `ContextWindowExceededError`, `NotFoundError`, other `APIError` | `PERMANENT` | `provider_error` (502) |
  | Response with no choices or no message | `PERMANENT` (malformed) | `provider_error` (502) |

- If the final failed attempt was a timeout, the error is `provider_timeout`; otherwise it is
  `provider_error`.

## R13. Preventing LiteLLM from leaking prompts

- **Decision**: At startup the infrastructure layer:
  - sets `litellm.suppress_debug_info = True`;
  - turns off LiteLLM telemetry and callbacks (`litellm.telemetry = False`, empty
    `success_callback` and `failure_callback`);
  - sets the `LiteLLM` loggers to `WARNING`;
  - keeps the gateway's own JSON formatter as the only root handler.
- **Rationale**: Principle II forbids prompt or response content in logs. LiteLLM's verbose and
  debug logging can print full request payloads.

## R14. Structured logging

- **Decision**:
  - Standard-library `logging` with a small JSON formatter (one JSON object per line).
  - A `contextvars` variable holds the request ID, and a filter stamps it onto every record
    logged during the request.
  - Every request emits exactly one `routing_decision` event, carrying the RoutingRecord fields
    from FR-007.1.
  - No dependency on `structlog`.
- **Rationale**: Meets NFR-011 with zero new dependencies (Principle VII). The routing record is a
  plain dictionary, so it can later feed a Langfuse trace or Prometheus counters without changing
  the routing code (NFR-014).
- **Alternatives considered**: `structlog` has nicer ergonomics but is another dependency, and its
  features aren't needed yet.

## R15. API surface beyond chat completions

- **Decision**:
  - `GET /health` is unauthenticated. It returns `{"status": "ok" | "degraded"}` and counts of
    total and available models, and no model identifiers. It returns `degraded` when zero
    models are available.
  - `GET /v1/models` requires authentication. It returns an OpenAI-compatible model list,
    **filtered to models the caller's policies allow**. Each entry has an `intelliroute`
    extension with provider, capabilities, context window, prices, availability, and priorities.
    It never includes credential references (`api_key_env`, `api_base`).
- **Rationale**:
  - The planning input asks for a registry inspection endpoint with access control. Filtering by
    policy gives per-client visibility without adding a separate admin role.
  - `/v1/models` is the conventional OpenAI path, so standard SDKs can call `models.list()`.
- **Spec**: now a functional requirement in spec FR-001.5. Restricted models are neither listed
  nor counted.
- **Alternatives considered**: a separate `/admin/registry` endpoint with admin-scoped keys was
  deferred to the multi-tenant governance work.

## R16. Rate limiting of incoming requests

- **Decision**: Not part of the MVP, and now listed explicitly in the spec's Out of Scope.
  Provider rate-limit responses are handled as `TRANSIENT` (R12); if they persist after retries
  the client gets 502 `provider_error`, not 429 (spec FR-009.2). Limiting incoming requests per
  client is deferred until Redis is introduced.
- **Rationale**: The spec's clarification coverage marked this outstanding but low-impact, and
  without shared state a per-process limiter can't be correct once the app scales horizontally.

## R17. Dependency and tooling choices

- **Decision**: All dependencies are managed with `uv` and a committed `uv.lock`.

  | Group | Packages |
  |-------|----------|
  | Runtime | `fastapi`, `uvicorn[standard]`, `pydantic` (v2), `pydantic-settings`, `litellm`, `pyyaml` |
  | Dev | `pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`, `types-PyYAML`, `openai` (reference client for the SC-001 compatibility test only) |

  The project uses `requires-python = ">=3.11"`. The Docker image is based on
  `python:3.11-slim` and installs with `uv sync --frozen --no-dev`.
- **Rationale**: This is the minimal set that meets the NFRs and the constitution's lint and
  type-check gate. HTTPX provides `ASGITransport` for in-process integration tests. Coverage
  tooling can be added later if CI needs it.

## R18. Test-time network isolation

- **Decision**: A `conftest.py` fixture applies to every test automatically (autouse). It patches
  `socket.socket.connect` to raise an error for any non-loopback address, and it clears provider
  credential environment variables. The LiteLLM adapter test uses `mock_response`, so it needs
  no network access.
- **Rationale**: Proves SC-010 and NFR-010 ("no outbound network to providers") without adding
  `pytest-socket` as a dependency. The OpenAI SDK compatibility test (SC-001a) passes an
  `httpx.AsyncClient(transport=ASGITransport(app))` as the SDK's `http_client`. Its traffic stays
  in-process and never reaches api.openai.com.

## R19. Classification evaluation dataset (SC-004)

- **Decision**:
  - The dataset is `tests/fixtures/classification_eval.yaml` (with a `version:` field): 80
    entries. Each entry has `id`, `split` (`dev` or `holdout`), `messages`, optional
    `response_format`, `tools`, and `images`, `label`, `labeler_a`, `labeler_b`, and `notes`.
  - The holdout entries are frozen by a committed SHA-256 manifest, and a test fails if the
    holdout changes without a dataset version bump.
  - `tests/eval/test_classification_accuracy.py` computes overall accuracy and per-class recall
    on the holdout split with the default `routing.yaml`. It prints a confusion matrix and asserts
    the pass thresholds from spec SC-004.
  - The agreement rate between the two labelers is computed and reported; it is not a gate.
- **Rationale**: The dev/holdout split stops thresholds being tuned to fit the test data. Using
  two labelers plus an arbiter makes the labels defensible. The classifier is deterministic, so a
  single run is reproducible.
- **Alternatives considered**: a single 40-item set (rejected: no holdout, so results can be
  overfit); an LLM as labeler (rejected: not reproducible, and it would need a paid provider).

## R20. Routing-overhead benchmark (SC-009)

- **Decision**:
  - `tests/perf/bench_overhead.py` (pytest marker `perf`, excluded from the default run) starts
    Uvicorn with one worker on loopback, using `tests/fixtures/models.bench.yaml` (20 mock `echo`
    models with 0 ms latency, 4 policies).
  - It drives 50 concurrent closed-loop `httpx.AsyncClient` tasks: 500 warm-up requests, then
    10,000 measured requests, drawn round-robin from the eval dataset with an equal share per
    classification.
  - Overhead per request = `latency_ms − provider_latency_ms`, read from the captured
    `routing_decision` log records. Measuring inside the server excludes the load generator's own
    CPU time from the result.
  - The benchmark runs 3 times and reports p50, p95, and p99, plus the hardware and Python
    version. It asserts that the median run's p95 is ≤ 50 ms with 0 errors.
- **Rationale**: Defines the measurement boundary, the load model, and the hardware context, so
  results are reproducible (CHK030).
- **Alternatives considered**: in-process ASGI benchmarking (rejected: it leaves out HTTP parsing,
  which real clients pay for); external tools such as k6 or locust (rejected: extra dependencies).
