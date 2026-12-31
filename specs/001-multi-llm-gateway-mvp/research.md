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
  the per-attempt `timeout`, `num_retries=0`, and `max_retries=0` (so neither LiteLLM nor the
  underlying provider SDK client retries; see R2). We do not use the LiteLLM Router or the LiteLLM
  Proxy server.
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

## R2. Retry ownership: one retry mechanism, in the application layer

- **Decision** (owner-approved 2026-12-31, spec FR-006.3 and FR-009.4): `RetryPolicy` in the
  application layer is the **only** retry mechanism.
  - **What is retried**: only **retryable errors**, i.e. the `transient_timeout` or `transient`
    categories (R12): connection errors, timeouts, rate limits, and retryable 5xx. ("Transient
    error" in code and enum names means the same category as "retryable error".)
  - **Budget**: up to `retry_count` retries after the first attempt (default 2, range 0–2), on the
    same model.
  - **Backoff**: exponential, `backoff_base_s × 2^(n−1)` before retry *n* (defaults 0.5 s, then
    1 s), with no jitter. If the error carries `retry_after_s`, the wait is
    `max(backoff, retry_after_s)`.
  - **Interface**: `run(call, deadline, attempt_timeout_s)`. The application service passes the
    selected model's `timeout_s` as `attempt_timeout_s`.
  - **Deadline**: `deadline = request start + total_deadline_s` (default 60 s), an **absolute**
    monotonic timestamp passed in by the API layer. Each attempt's timeout is
    `min(attempt_timeout_s, deadline − now)`. No attempt starts at or after the deadline. A retry
    whose wait would end at or after the deadline isn't started, and the last error is returned.
    Backoff waits count against the deadline.
  - **No duplicate retries**: LiteLLM is called with `num_retries=0` and `max_retries=0`, and the
    Router is never used (R1). Attempts are therefore never multiplied.
  - **Plain inputs only**: `RetryPolicy` receives `retry_count`, `backoff_base_s`, and a `Clock`
    port (monotonic time plus `sleep`) as plain constructor values from the composition root
    (`api/app.py`). It never imports infrastructure `Settings`. It stores **no deadline**: the
    API layer computes the absolute deadline once (`t0 + total_deadline_s`) and passes it to
    every `run(call, deadline, attempt_timeout_s)` call, so deadline ownership isn't duplicated.
  - **Measurements**: it reports the attempt count, the final `ProviderExecutionStatus`, the
    provider status code, and the duration of the whole provider-execution phase (all attempts
    plus waits). That duration is `RoutingRecord.provider_latency_ms`.
- **Rationale**:
  - The spec needs an exact attempt count, a closed list of retryable errors, `Retry-After`
    support, and a total deadline.
  - LiteLLM's internal retries don't report attempts, don't take a deadline across attempts, and
    stack with the provider SDK's own retries.
  - With an injectable clock, backoff and deadline behavior is deterministic and testable without
    real waiting.
  - Leaving out jitter keeps test timing reproducible. The thundering-herd risk is low for a
    single-process MVP with at most 2 retries and `Retry-After` support.
- **Trade-off**: this is an approved, documented departure from "don't reimplement LiteLLM
  features" (Principle III). It is allowed only because the requirements need it, and only while
  LiteLLM's own retries stay disabled (plan Complexity Tracking).
- **Alternatives considered**:
  - *`num_retries` in LiteLLM*: attempts can't be observed, there's no cross-attempt deadline, and
    the rules can't be controlled.
  - *The `tenacity` library*: an extra dependency for a small loop.
  - *Full jitter*: deferred; it can be added later behind the same `Clock` port.

## R3. Domain model representation

- **Decision**: Domain entities (`ModelDefinition`, `RoutingDecision`, `ClassificationResult`, and
  others) are frozen standard-library `dataclasses` plus `enum.StrEnum`. Pydantic is used only at
  the boundaries: API schemas and YAML/environment configuration schemas. Each boundary converts
  its validated input into domain objects.
  - **The API layer does the API-to-domain conversion** (owner-approved 2026-12-31). The module
    `api/mappers.py` turns a validated `ChatCompletionRequest` into two plain objects:
    - `RoutingRequest`: only the routing signals; the only message content it carries is the
      text of `user` messages, for keyword matching;
    - `ProviderRequest`: the full messages plus the forwarded parameters and `user`, which the
      application layer passes to the `ModelExecutor` port without reading it.

    The application and domain layers never import `intelliroute.api` (enforced by
    `tests/unit/test_layering.py`). The dependency direction stays
    `api → application → domain ← infrastructure`.
  - Domain modules are split by concern, each small: `types.py` (enums), `models.py` (entities
    loaded from configuration), `routing_types.py` (per-request entities), `ports.py` (the
    `ModelExecutor` and `Clock` protocols and `ProviderRequest`), and `errors.py`.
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
  - **Key strength** (owner-approved 2026-12-31, spec FR-002.5): keys carry at least 128 bits
    from a CSPRNG. The documented generator, `'ir_' + secrets.token_urlsafe(32)`, gives 256 bits.
    The key store rejects any presented key shorter than 22 characters before hashing, and
    returns the same 401 as for an unknown key.
  - No usable key is shipped in `config/`, `docs/`, `README.md`, or `quickstart.md`. The
    committed `config/clients.example.yaml` holds a placeholder entry, which matches no real key,
    plus instructions. Each developer generates a local key and stores its hash in the
    git-ignored `config/clients.local.yaml`.
  - **Test-only keys** (owner-approved 2026-12-31, analysis finding A1) are allowed only in
    `tests/conftest.py` (plaintext) and `tests/fixtures/clients.test.yaml` (hashes). They are
    random strings of at least 22 characters, used only by test apps built from test fixtures.
    They must not authenticate against any live deployment, grant access to real providers, or
    be used as production credentials.
  - Key rotation (two active keys for one client) is out of MVP scope. A key is replaced by
    changing its hash and restarting.
- **Rationale**: Clarification Q3. Unsalted SHA-256 is enough because API keys are high-entropy
  random tokens (at least 128 bits), not passwords.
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
    - `behavior`: one of `echo` (default), `fixed`, `timeout`, `connection_error`, `transient`,
      `rate_limited`, `error`, `transient_then_success`, `no_usage`, `malformed` (spec FR-006.2);
    - optional `latency_ms` (simulates slow responses; combined with a short per-attempt timeout
      it produces a real timeout), `fixed_content`, and `retry_after_s` (used with
      `rate_limited`).
  - Mock responses are deterministic, and their token usage comes from the token estimator.
  - Separately, one adapter test calls the real LiteLLM adapter with LiteLLM's built-in
    `mock_response=` parameter, so the request translation and response normalization are
    exercised without any network call.
- **Rationale**: FR-006.2 and NFR-010. Every error path can be reproduced in tests: slow
  responses, timeouts, connection errors, retryable failures, retry exhaustion, `Retry-After`,
  permanent failures, missing usage, and malformed responses.
- **Alternatives considered**: HTTP-level mocking (`respx`) of provider endpoints is brittle
  across four providers, and it tests LiteLLM rather than our code.

## R12. LiteLLM exception mapping

- **Decision**: The adapter turns LiteLLM exceptions into domain `ProviderError`s with a category
  and, when available, `retry_after_s`. Only the exception class name and HTTP status code are
  logged; provider messages are never passed to the client. Classification uses the exception
  class first, then the HTTP status code, so it doesn't depend on every LiteLLM version exposing
  the same subclasses:

  | Condition | Category | Retried? | Client error if final |
  |-----------|----------|----------|-----------------------|
  | `litellm.Timeout`, or HTTP 408 | `transient_timeout` | yes | `provider_timeout` (504) |
  | `litellm.APIConnectionError` (no usable response: connection refused or reset, DNS failure, connect timeout) | `transient` | yes | `provider_error` (502) |
  | `litellm.RateLimitError`, or HTTP 429 | `transient` | yes | `provider_error` (502) |
  | HTTP 500, 502, 503, 504, or 529 (for example `InternalServerError`, `ServiceUnavailableError`) | `transient` | yes | `provider_error` (502) |
  | HTTP 401, 403 (`AuthenticationError`, `PermissionDeniedError`) | `permanent` | no | `provider_error` (502) |
  | HTTP 400, 404, 413, 422 (`BadRequestError`, `ContextWindowExceededError`, `NotFoundError`, unsupported parameters, content-policy rejections) | `permanent` | no | `provider_error` (502) |
  | Any other status (including 501 and 505) or other `APIError` | `permanent` | no | `provider_error` (502) |
  | Response with no choices or no message | `permanent` (malformed) | no | `provider_error` (502) |

- **`Retry-After`**: when the exception exposes the provider's HTTP response headers, the
  adapter reads `Retry-After` as seconds or as an HTTP date, converts it to `retry_after_s`
  (never negative), and ignores values it can't parse. If no header is available, backoff alone
  applies (R2).
- **Outcome**: if the last failed attempt was a timeout, the error is `provider_timeout`;
  otherwise it is `provider_error`.
- **Why this table** (owner-approved 2026-12-31, spec FR-009.4): connection errors are now
  explicitly retryable, which resolves CHK017. Authentication, authorization, invalid-request,
  unsupported, and other permanent errors are never retried.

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
  - **Non-blocking writes** (owner-approved 2026-12-31): request-path code logs through a
    `logging.handlers.QueueHandler` into a **bounded** `queue.Queue(maxsize=log_queue_capacity)`
    (setting `INTELLIROUTE_LOG_QUEUE_CAPACITY`, default 10,000). A
    `logging.handlers.QueueListener`, running on its own thread, holds the real console or file
    handler and does the writing. File and console I/O therefore never block the event loop
    (constitution Principle IV, spec NFR-011).
    - **Enqueue never blocks**: a small `QueueHandler` subclass overrides `enqueue` to call
      `put_nowait`.
    - **Overflow handling**: when the queue is full, the record is dropped (never blocking the
      request) and a thread-safe `dropped_records` counter is incremented.
    - **Dropped-log counter**: the listener writes a `log_records_dropped` warning event with the
      count since the last report, at most once per 60 seconds while drops occur, and once at
      shutdown. The counter is also readable in tests.
    - **Safe shutdown**: the lifespan stops the listener with `QueueListener.stop()`, which
      flushes the records already queued before returning; then it reports any drops.

    Standard library only; no new dependency. (Analysis finding R3 replaced the earlier
    unbounded queue.)
  - `contextvars` variables hold the request ID and, after authentication, the `client_id` (the
    tenant identifier). A filter stamps them onto every record as it is created, before
    enqueueing, so context is never lost across threads.
  - The application layer assembles each routing record. The request middleware finalizes its
    latency fields after the response is prepared and emits exactly one `routing_decision` event
    per authenticated request (R20, spec FR-007.5).
  - The client `user` value and message content are never passed to any logger (R22).
  - No dependency on `structlog`.
- **Rationale**: Meets NFR-011 with zero new dependencies (Principle VII). The routing record is a
  plain dictionary that round-trips through JSON, so it can later feed a Langfuse trace or
  Prometheus counters without changing the routing code (NFR-014).
- **Alternatives considered**: `structlog` has nicer ergonomics but is another dependency, and its
  features aren't needed yet. A synchronous `StreamHandler` on the request path was rejected
  because it blocks the event loop under load (analysis finding R1).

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

## R20. Routing-overhead measurement and benchmark (SC-009)

- **Decision (measurement)**, owner-approved 2026-12-31: the pure-ASGI request middleware
  (`api/middleware.py`) owns the measurement.
  - It records `t0 = Clock.monotonic()` when the HTTP request scope starts.
  - It records `t1` when the app sends the `http.response.start` message. For the gateway's
    non-streaming JSON responses, the body has already been rendered at this point, so the
    response is fully prepared.
  - It sets `RoutingRecord.latency_ms = t1 − t0` and
    `overhead_ms = latency_ms − provider_latency_ms`. Here `provider_latency_ms` is the whole
    provider-execution phase reported by `RetryPolicy` (R2), including retry waits, so overhead
    is pure gateway processing.
  - Only after passing the response on does it write the single `routing_decision` event, so the
    write itself is neither measured nor delays the client.
  - The application layer assembles the record (status, decision, usage, cost, attempts). It
    never emits it.
  - The body field `intelliroute.latency_ms` is built during response assembly, before `t1`, so
    it shows a slightly smaller provisional value. The routing record holds the authoritative
    value.
- **Decision (benchmark)**:
  - `tests/perf/bench_overhead.py` (pytest marker `perf`, excluded from the default run) starts
    Uvicorn with one worker on loopback, using `tests/fixtures/models.bench.yaml` (20 mock `echo`
    models with 0 ms latency, 4 policies).
  - It drives 50 concurrent closed-loop `httpx.AsyncClient` tasks: 500 warm-up requests, then
    10,000 measured requests, drawn round-robin from the eval dataset with an equal share per
    classification.
  - Overhead per request is the `overhead_ms` field of the captured `routing_decision` records.
    Measuring inside the server excludes the load generator's own CPU time from the result.
  - The benchmark runs 3 times and reports p50, p95, and p99, plus the hardware and Python
    version. It asserts that the median run's p95 is ≤ 50 ms with 0 errors.
- **Rationale**: Defines the measurement points, the load model, and the hardware context, so
  results are reproducible (CHK030). It also resolves analysis finding I3: the record is now
  finalized after response assembly, which matches the SC-009 boundary. Feature 002 (spec FR-005,
  SC-005) uses the same definitions.
- **Alternatives considered**: in-process ASGI benchmarking (rejected: it leaves out HTTP parsing,
  which real clients pay for); external tools such as k6 or locust (rejected: extra dependencies);
  timing inside the service (rejected: it misses authentication, validation, and response
  assembly).

## R21. Request-size limits (spec FR-001.8)

- **Decision** (owner-approved 2026-12-31):

  | Limit | Setting | Default | Where checked | Result |
  |-------|---------|---------|---------------|--------|
  | Request body | `INTELLIROUTE_MAX_REQUEST_BYTES` | 1,048,576 | Request middleware, before body parsing and before authentication | 413 `payload_too_large` |
  | Messages | `INTELLIROUTE_MAX_MESSAGES` | 256 | `api/mappers.py`, after authentication and schema validation | 400 `invalid_request`, `param: messages` |
  | Image parts | `INTELLIROUTE_MAX_IMAGES` | 0 | `api/mappers.py`, as above | 400 `invalid_request`, `param: messages[i].content[j]` |

  - The middleware rejects at once when `Content-Length` exceeds the limit. Otherwise it wraps
    the ASGI `receive` channel, counts bytes as they arrive, and aborts with 413 as soon as the
    count passes the limit, so it never buffers more than the limit.
  - A 413 is logged as one `request_rejected` event: request id, reason, and declared length, but
    no client identity and no body. It produces no routing record, because the request was never
    authenticated.
- **Why the body check runs before authentication**: only middleware can stop an oversized body
  before it is read. The limit itself isn't sensitive, so returning 413 before 401 reveals
  nothing useful.
- **Authentication before JSON parsing** (owner-approved 2026-12-31, analysis finding I7): when
  an endpoint declares a Pydantic body parameter, FastAPI reads and parses the JSON body
  *before* it runs dependencies such as `require_client`. A malformed body would then get 400
  even without a valid key, and an authenticated malformed request would get no routing record.
  So the chat route declares **no** body parameter. It:
  1. accepts the raw FastAPI `Request` (the middleware has already enforced the size limit);
  2. authenticates with `require_client`;
  3. reads `await request.body()`;
  4. validates with `ChatCompletionRequest.model_validate_json(...)`;
  5. maps to domain objects (`api/mappers.py`);
  6. calls the application service.

  The resulting behavior:

  | Request | Result |
  |---------|--------|
  | Missing key + malformed JSON | 401 |
  | Invalid key + malformed JSON | 401 |
  | Valid key + malformed JSON | 400 `invalid_request` (`param` null), with a minimal routing record |
  | Oversized body (any key) | 413 |
- **Why messages and images are checked in the mapper**: the limits are runtime settings, which
  static Pydantic schema bounds can't express. Checking during API-to-domain conversion keeps the
  schemas static and the limits configurable.
- **Consequence of the image default (0)**: image inputs are off by default. The vision-routing
  paths (spec FR-005.1, FR-008.3) are exercised in tests by raising the limit for those tests.

## R22. Privacy of the client `user` field (spec FR-001.9)

- **Decision** (owner-approved 2026-12-31):
  - `user` is accepted and copied into `ProviderRequest` only, so it reaches the provider
    unchanged.
  - It is never copied into `RoutingRequest`, `RoutingRecord`, `RoutingMetadata`, response
    headers, or log events.
  - The validation-error handler builds messages from field paths and error types only. It never
    includes Pydantic's `input` or `ctx` values, so no submitted value, `user` included, is echoed
    in a 400 response or a log.
  - LiteLLM debug logging stays off (R13), and exceptions are logged by class name and status
    code only (R12), so the value can't leak through provider errors.
- **Verification**: tests send a unique `user` marker on success and failure paths, and assert
  that it appears in the captured `ProviderRequest` but never in logs, records, headers, or error
  bodies (shared assertion helper, `tests/support/assertions.py`).

## R23. Verifying future-integration readiness (spec NFR-014)

- **Decision**: NFR-014's four checks map to automated tests. No Redis, PostgreSQL, Langfuse, or
  Kubernetes code is written.

  | NFR-014 check | Verified by |
  |---------------|-------------|
  | 1. Serializable routing records | `RoutingRecord.to_log_dict()` round-trips through `json.dumps`/`json.loads` without loss (`tests/unit/application/test_records.py`) |
  | 2. Provider-independent routing logic | `tests/unit/test_layering.py`: `domain` imports only the standard library and `intelliroute.domain`; no `litellm`, API, or infrastructure imports |
  | 3. Architecture dependency tests pass | `tests/unit/test_layering.py` runs in the default suite |
  | 4. Configuration-driven provider integration | A model for another provider, added only in YAML, is dispatched to the LiteLLM adapter by `CompositeExecutor` with no code change (`tests/integration/test_configuration_lifecycle.py`, with `acompletion` patched) |
