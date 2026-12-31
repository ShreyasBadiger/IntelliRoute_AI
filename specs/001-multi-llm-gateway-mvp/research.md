# Phase 0 Research: Intelligent Multi-LLM Gateway MVP

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Date**: 2026-12-31

Every Technical Context item was resolved from the spec, the constitution, or the planning input.
No `NEEDS CLARIFICATION` items remain. Each entry below records the decision, the reason, and the
alternatives that were rejected.

---

## R1. Use of LiteLLM: the SDK call only, not the Router or Proxy

- **Decision**: The infrastructure adapter calls `litellm.acompletion(...)` for each request,
  passing the provider-qualified model string (for example `openai/gpt-4o-mini`,
  `anthropic/claude-...`, `gemini/...`, `groq/...`, `openrouter/...`, `hosted_vllm/...`), plus
  `api_key`, `api_base`,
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
      says so and lists the whole combination. This describes automatic routing; for an explicit
      request the candidate set is the one named model, and `unsatisfied` is defined in R8.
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
  - `estimated_cost_usd = (est_input × input_price + reserved_output × output_price) / 1_000_000`
    (prices are USD per 1M tokens; spec FR-005.7). It uses `Decimal` arithmetic throughout, with
    no `float` conversion. Ranking compares the exact, unrounded value; dividing every cost by the
    same constant doesn't change the order, so ranking behavior is unchanged. Only the routing
    reason rounds it, to six decimal places (data-model §2.8).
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
  - Step 0 runs first, as for automatic routing: an empty or all-unavailable registry gives 503
    `no_available_models`.
  - Step 1, authorization, always runs next. If the model id is unknown **or** not authorized for
    the caller, the gateway returns HTTP 404 `model_not_found`. The message, type, and code are
    byte-for-byte identical in both cases apart from `request_id`, so a restricted model id is
    never confirmed or exposed.
  - Otherwise **only the named model** is evaluated, and steps 2, 3, and 5 apply to it (step 4 is
    skipped, because the client chose the model). No other model is evaluated, ranked, or
    substituted, and there is no fallback:
    - step 2: if it lacks a required capability → 422 `unsupported_capability`, with
      `UnsupportedCapabilityError.unsatisfied` = the required capabilities missing from the named
      model;
    - step 3: if it is unavailable → 503 `no_eligible_model`, `excluded_counts = {unavailable: 1}`;
    - step 5: if its context window is too small → 503 `no_eligible_model`,
      `excluded_counts = {context_window_exceeded: 1}`.
  - On success: `considered_count = 1`, `excluded_counts` is empty, `candidates` holds only the
    named model's evaluation, `policy_restricted_count = 0` (no other model is evaluated), and the
    deciding factor is `explicit_request`. The reason shows `priority n/a` (data-model §2.8).
  - The request is still classified, for metadata and to resolve required capabilities.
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
    | The config itself is invalid (schema error, bad variable name, `api_key_env` missing for openai/anthropic/gemini/groq/openrouter, a `provider_model` without its provider's prefix, `credentials` declared for `mock`, a `required` vllm model with no `api_key_env`) | Startup fails |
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
  - Mock responses are deterministic. Their token usage follows spec FR-006.2: `prompt_tokens`
    is the FR-005.7 estimate over all request messages, `completion_tokens` =
    ⌈len(content) ÷ 4⌉, and `total_tokens` is their sum. `echo` returns the last user message's
    text parts joined by `"\n"`, or `""` when there is no user text.
  - **One shared message-counting function** (analysis finding L1). `domain/tokens.py` defines
    `count_message_parts(messages) -> MessageParts`, a pure, standard-library-only function over
    OpenAI-shaped message mappings (the shape `ProviderRequest.messages` already carries).
    - `MessageParts` holds `text_part_chars`, `user_texts`, `message_count`, `turn_count`, and
      `image_count`, with the same meanings as the data-model §2.5 `RoutingRequest` fields.
    - Counting rules: string content is one text part. In list content, each
      `{"type": "text"}` part is a text part and each `{"type": "image_url"}` part is an image
      part; other part types aren't counted (the API schema admits only these two). `null`
      content has no parts. `tool_calls`, `name`, and other message fields are never counted.
    - The same module provides `estimate_tokens(text_part_chars, message_count, image_count)`,
      the FR-005.7 formula. `HeuristicTokenEstimator.estimate_input_tokens` delegates to it, so
      routing and mock usage can never disagree. It also provides `estimate_text_tokens(text)`
      (⌈len ÷ 4⌉) for completion tokens.
    - Callers: `api/mappers.py` builds `RoutingRequest` from `MessageParts` (T064); the mock
      executor computes `prompt_tokens` from it (T050); `tests/support/eval_dataset.py` uses it
      instead of its own loop (T050). No other layer counts message parts.
  - **`transient_then_success` state** (analysis finding M2; owner-approved option A, with no
    change to the `ModelExecutor` port):
    - *Lifecycle contract*: one `ProviderRequest` object represents one execution lifecycle.
      `api/mappers.py` creates a new object for every HTTP request (T064). The application
      service passes that same object to every attempt of `RetryPolicy.run`, through the `call`
      closure (T061). Nothing else reuses it.
    - *Tracking*: the mock executor keeps a private `dict[int, weakref.ref[ProviderRequest]]`
      keyed by `id(request)`. An entry counts only when `ref() is request`, so a reused `id`
      can't be confused with an old object. `ProviderRequest` supports weak references but is
      unhashable (its messages are dicts), so `WeakKeyDictionary` and value-based keys can't be
      used. Entries are never keyed by value: two identical concurrent requests are different
      objects, so they get independent state.
    - *Behavior*: on an attempt with no live entry, record a weak reference and raise the
      retryable error. On an attempt that finds its own entry, remove it and succeed.
    - *Cleanup*: after a success the entry is removed immediately. After a terminal failure (for
      example `retry_count = 0`), the weak reference's callback removes the entry when the
      request object is garbage-collected at the end of the request. No request object is kept
      alive, and there is no global counter.
    - *Reuse*: reusing an object **after a success** starts a new lifecycle (it fails once
      again). Reusing an object **after a terminal failure** is outside the lifecycle contract;
      its next attempt succeeds. The executor can't observe a terminal failure through the
      current port. Option B (an `attempt` argument on `execute`) was considered and declined to
      keep the completed Phase 2 port unchanged.
    - *Concurrency*: the check and the update happen with no `await` between them on the
      single event-loop thread, so concurrent requests can't interleave inside them.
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
- **Free-tier providers** (Amendment A1): the same table applies to Groq and OpenRouter. Their
  frequent free-tier 429 responses are retryable and honor `Retry-After`. OpenRouter's 402
  (insufficient credits, for example a paid model without credit) falls under "any other
  status" and is permanent, so it is never retried and never triggers a switch to another model.

## R13. Preventing LiteLLM from leaking prompts

- **Decision**: At startup the infrastructure layer:
  - sets `litellm.suppress_debug_info = True`;
  - turns off LiteLLM telemetry and callbacks (`litellm.telemetry = False`, empty
    `success_callback` and `failure_callback`);
  - sets the `LiteLLM` loggers to `WARNING`;
  - keeps the gateway's own JSON formatter as the only root handler.

  **Offline LiteLLM** (implemented in Phase 5; documented by Phase 6 readiness finding L5):
  before `litellm` is first imported, `infrastructure/llm/litellm_executor.py` sets
  `LITELLM_LOCAL_MODEL_COST_MAP=True` and `LITELLM_OFFLINE_MODE=true` (with `setdefault`, so an
  operator can still override them), and `tests/conftest.py` sets the same defaults for every
  test process.
  - Without them, LiteLLM 1.116 starts a background fetch of its remote model-cost map when it
    is imported, through its Rust core, which the test network guard (R18) can't intercept.
    Offline mode also stops its other self-initiated downloads: tokenizers, catalogs, and remote
    settings.
  - The gateway needs none of these: prices come from configuration (FR-010.6), and the only
    outbound calls are to operator-configured provider endpoints. Neither setting disables TLS
    or affects provider calls.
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
  - **Server logging and entry point** (owner-approved 2026-12-31, Phase 7 readiness findings C2
    and M1, option A): Uvicorn's default logging configuration gives `uvicorn` and
    `uvicorn.access` their own console handlers with `propagate: False`. Its access log would then
    write one plain-text line per request, synchronously on the event loop, without a request id.
    That breaks NFR-011 and constitution Principles IV and V. So:
    - the supported start command, in development and production, is `python -m intelliroute`
      (`src/intelliroute/__main__.py`). It reads `Settings` and calls `uvicorn.run(
      "intelliroute.main:app", host=settings.host, port=settings.port, workers=1,
      access_log=False, log_config=None)`, so Uvicorn installs no handlers of its own;
    - `configure_logging` also clears the handlers of the `uvicorn` and `uvicorn.error` loggers
      and makes them propagate to the root queue handler, as `harden_litellm` does for LiteLLM's
      loggers. Server lifecycle messages therefore become JSON lines written by the listener
      thread. The access logger is left disabled;
    - request-scoped information comes only from the gateway's own events (`routing_decision`,
      `request_rejected`, `auth_rejected`, `request_failed`), which carry `request_id` and, after
      authentication, `client_id`;
    - running `uvicorn intelliroute.main:app` directly (for example with `--reload` while
      developing) is still possible but needs `--no-access-log`. `python -m intelliroute` is
      the documented command.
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
    extension with provider, capabilities, context window, prices, billing tier (Amendment A1),
    availability, and priorities. It never includes credential references (`api_key_env`,
    `api_base`). A caller whose policies match no model gets an empty list (spec FR-010.7).
    Each entry also has OpenAI's `created`: the gateway's startup time (Unix seconds), the same
    for every model and stable until restart. Some OpenAI-compatible clients require it, and a
    single startup timestamp is deterministic within a run and needs no new configuration
    (owner-approved 2026-12-31, Phase 7 readiness finding L2, option B).
  - **Generated documentation** (owner-approved 2026-12-31, Phase 7 readiness finding L1,
    option B): FastAPI's `/docs`, `/redoc`, and `/openapi.json` are informational. The
    authoritative contract is `contracts/openapi.yaml`; the generated document can differ (for
    example, it doesn't list the error responses or the bearer scheme). They are served,
    unauthenticated, when `INTELLIROUTE_DOCS_ENABLED` is true (the default). Production
    deployments set it to false, and the paths then return 404 like any unknown path.
  - **Unknown paths and methods** (owner-approved 2026-12-31, Phase 7 readiness finding M2): the
    framework's own 404 and 405 responses are rewritten into the gateway envelope, keeping the
    status (and the `Allow` header on 405): `code` `invalid_request`, `type`
    `invalid_request_error`, `param` null, a fixed message that doesn't echo the path, and the
    request id. This is done by an exception handler for Starlette's `HTTPException`, which runs
    inside the request middleware, so the request id header is still added. No authentication
    runs and no routing record is produced.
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
- **Local environment** (Phase 7 readiness finding L3): uv creates `.venv` by default. This
  repository's developers keep the environment in `proj_venv` instead, by setting
  `UV_PROJECT_ENVIRONMENT=proj_venv` in every shell before running `uv`. Both names are
  git-ignored and excluded from the Docker build context. Either works; the README documents
  both.
- **Container packaging** (Phase 7 readiness finding M7): a multi-stage `Dockerfile`:
  - **builder**: `python:3.11-slim` with the `uv` binary copied in. It runs `uv sync --frozen
    --no-dev --no-editable` into `/app/.venv`, using the same Python 3.11, so the virtual
    environment works unchanged in the runtime stage. `README.md` must be in the build context,
    because `pyproject.toml` declares it as the package readme.
  - **test** (optional target, M5): the same base plus the dev group (`uv sync --frozen`). It
    runs `uv run pytest` under Python 3.11 with no credentials; this is how 3.11 compatibility
    is verified (spec NFR-001). The network is used only while dependencies are installed; the
    tests run offline under the usual guard.
  - **runtime**: `python:3.11-slim`, copies only `/app/.venv`, runs as a non-root user, with
    `ENTRYPOINT ["python", "-m", "intelliroute"]` (R14).
  - **Configuration**: `config/` is mounted read-only at runtime (`-v ./config:/app/config:ro`),
    and the image contains no client file.
  - **Health check**: a `HEALTHCHECK` that requests `GET /health` using Python's standard
    library (no `curl` in the slim image).
- **Continuous integration** (Phase 7 readiness finding L6): the MVP doesn't require a CI
  service. The quality gates are run by developers (T075, T082). A CI workflow is optional
  follow-up work; if one is added, it must never run `scripts/live_smoke.py` or use provider
  keys.
- **Rationale**: This is the minimal set that meets the NFRs and the constitution's lint and
  type-check gate. HTTPX provides `ASGITransport` for in-process integration tests. Coverage
  tooling can be added later if CI needs it.

## R18. Test-time network isolation

- **Decision**: A `conftest.py` fixture applies to every test automatically (autouse). It patches
  `socket.socket.connect` to raise an error for any non-loopback address, and it clears provider
  credential environment variables. The LiteLLM adapter test uses `mock_response`, so it needs
  no network access. The socket guard can't see LiteLLM's own Rust-level downloads, so those are
  turned off with LiteLLM's offline settings instead (R13, `tests/conftest.py`).
- **Rationale**: Proves SC-010 and NFR-010 ("no outbound network to providers") without adding
  `pytest-socket` as a dependency. The OpenAI SDK compatibility test (SC-001a) passes an
  `httpx.AsyncClient(transport=ASGITransport(app))` as the SDK's `http_client`. Its traffic stays
  in-process and never reaches api.openai.com.
- **No exceptions** (Amendment A1, constitution Principle VI, spec NFR-010; owner-approved
  2026-12-31, analysis finding C1, Option A): every test, without exception, runs under the
  network guard with credentials cleared. No test marker or fixture bypasses them. Real
  free-tier providers are checked only by the **manual** script `scripts/live_smoke.py`
  (research R24). It lives outside `tests/`, so pytest never collects it, and nothing in CI/CD
  invokes it. Only its safety guards are unit-tested, offline and with the execution path
  stubbed.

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
  - **Acceptance evidence and failure handling** (owner-approved 2026-12-31, Phase 7 readiness
    finding H3):
    - Final SC-004 acceptance requires an **executed** holdout run: the accuracy test must pass,
      not skip. The evidence recorded with the release (T082) is the dataset version, holdout
      SHA-256, overall accuracy, per-class recall, agreement rate, and evaluation-cycle number.
      The test's skip while labels are missing is a "not yet measured" state, never a pass.
    - If the holdout run fails, the result is recorded as cycle *n*, failed. Thresholds and
      keywords may then be tuned using the development half only; holdout errors are never
      inspected to choose changes. The holdout is measured again only after the product owner
      approves a new evaluation cycle (*n* + 1), whose result is recorded the same way. The
      product owner may instead approve a new dataset version with a freshly labeled holdout.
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
  - **One clock** (Phase 6 readiness finding L6): `create_app` builds a single `Clock` instance
    and passes it to both the middleware and `RetryPolicy`. The request deadline
    (`t0 + total_deadline_s`, computed in the chat route) and the retry policy's time checks
    therefore always use the same timebase, including in tests that inject a fake clock.
- **Decision (unexpected errors)**, owner-approved 2026-12-31 (Phase 6 readiness finding H1,
  option A): the middleware also owns unexpected exceptions, because Starlette runs a
  catch-all `Exception` handler in `ServerErrorMiddleware`, *outside* this middleware. Such a
  handler would skip the request-id header and the record, and the exception would reach
  uvicorn's traceback logging. So no `Exception`/500 handler is registered with FastAPI.
  Instead, `RequestContextMiddleware` catches any exception that isn't the body-limit signal
  (that still becomes 413, unchanged):
  - **Before the response starts**: it sends a sanitized 500 `internal_error` envelope with the
    request id header. If a `ClientContext` is on the request state (the request was
    authenticated), it replaces any record left on the state with
    `RoutingRecord.minimal(request_id, client_id, internal_error, requested_model)`, where
    `requested_model` is the value the chat route stored on the state after parsing, or `""`.
    It finalizes that record through the normal `http.response.start` path, so exactly one
    `routing_decision` is emitted. Unauthenticated requests get no record.
  - **After the response has started**: it sends nothing more (a second response start is
    impossible). The record already finalized at `http.response.start` is emitted once,
    unchanged.
  - **Either way** it logs one `request_failed` event with only `error_class` (the exception's
    class name) and `response_started`, never the exception message, arguments, traceback,
    credentials, or request content. The exception is not re-raised, so the ASGI server never
    logs it. One flag guards the response start and another the record emission, so there are
    no duplicate sends and no duplicate records.
  - The application layer assembles the record (status, decision, usage, cost, attempts). It
    never emits it.
  - The body field `intelliroute.latency_ms` is built during response assembly, before `t1`, so
    it shows a slightly smaller provisional value. The routing record holds the authoritative
    value.
- **Decision (benchmark)** (refined 2026-12-31, Phase 7 readiness findings H2 and H4):
  - **File**: `tests/perf/test_bench_overhead.py` (pytest marker `perf`, excluded from the
    default run; the `test_` prefix lets pytest collect it with `-m perf`).
  - **Topology**: the gateway runs as its **own subprocess**, `python -m intelliroute` (one
    Uvicorn worker, loopback, INFO logging, access log disabled), with
    `tests/fixtures/models.bench.yaml` (20 mock `echo` models with 0 ms latency, 4 policies) and
    `tests/fixtures/clients.bench.yaml` (one test-only key per policy; its policies are exactly
    the bench registry's). The pytest process is the load generator, so its CPU time never lands
    in the gateway's measurements. The subprocess inherits the test environment: provider keys
    cleared and the LiteLLM offline flags set (R13). Only mock models exist, so no provider is
    contacted.
  - **Load**: 50 concurrent closed-loop `httpx.AsyncClient` tasks, each authenticated with a
    bench key. Requests are drawn round-robin from the eval dataset with an equal share per
    classification. The dataset's test-only `images` field is converted to `image_url` content
    parts, and the subprocess runs with `INTELLIROUTE_MAX_IMAGES` set to the largest image count
    in the dataset, so no request fails because of the default image limit. The bench registry
    includes `vision`, `tool_calling`, `structured_output`, and `advanced_reasoning` models so
    every entry can be routed.
  - **Sample**: 500 warm-up requests, then 10,000 measured requests, per run; 3 runs, each
    against a fresh subprocess. The measured phase starts only after all 500 warm-up records have
    been captured, and the first 500 records of each run are discarded.
  - **Record capture and integrity**: the subprocess writes JSON lines to stderr, which the
    benchmark parses for `routing_decision` events. It sets `INTELLIROUTE_LOG_QUEUE_CAPACITY`
    well above the request count. A run is **invalid and fails** if the number of captured
    records differs from the number of requests sent (10,500), if any `log_records_dropped`
    event appears, or if any request fails.
  - **Measurement boundary**: overhead per request is the record's middleware-finalized
    `overhead_ms` (request arrival to response prepared, minus the provider phase, excluding the
    record write; spec SC-009). Client-side end-to-end latency is reported for information only.
  - **Reporting and gate**: each run reports p50, p95, and p99 overhead, plus the CPU, OS,
    Python version, and run count. The p95 ≤ 50 ms assertion on the median run is enforced only
    when `IR_BENCH_REFERENCE=1` declares that the machine is the reference hardware (spec
    SC-009). (The name avoids the `INTELLIROUTE_` prefix, which the test fixtures clear.)
    Otherwise the results are diagnostic: printed, never asserted. The integrity checks always
    apply.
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
  | Request body | `INTELLIROUTE_MAX_REQUEST_BYTES` | 1,048,576 | Request middleware, before body parsing. A declared `Content-Length` is checked before authentication; a body without one is counted while it is read (after authentication) | 413 `payload_too_large` |
  | Messages | `INTELLIROUTE_MAX_MESSAGES` | 256 | `api/mappers.py`, after authentication and schema validation | 400 `invalid_request`, `param: messages` |
  | Image parts | `INTELLIROUTE_MAX_IMAGES` | 0 | `api/mappers.py`, as above | 400 `invalid_request`, `param: messages[i].content[j]` |

  - The middleware rejects at once when `Content-Length` exceeds the limit. Otherwise it wraps
    the ASGI `receive` channel, counts bytes as they arrive, and aborts with 413 as soon as the
    count passes the limit, so it never buffers more than the limit.
  - A 413 is logged as one `request_rejected` event: request id, reason, and declared length,
    never the body.
  - **Routing record** (owner-approved 2026-12-31, Phase 7 readiness finding C1, option A): the
    body is read by the route only after `require_client` has run, so a streamed oversized body is
    detected *after* authentication. Constitution Principle V requires exactly one routing record
    per authenticated request. So in its body-limit handler the middleware checks the request
    state: if a `ClientContext` is there, it puts `RoutingRecord.minimal(request_id, client_id,
    invalid_request, "")` on the state and sends the 413 through `send_with_context`, which
    finalizes the record; the record is emitted once after the response, as usual. The
    `request_rejected` event then also carries `client_id` (stamped from the context variable).
    Without a `ClientContext` (declared-length rejections, or a body passing the limit before
    authentication finished), there is no record and no client identity. Authentication still
    runs before the body is read, nothing is buffered before authentication, and the existing
    `invalid_request` status is used: `ExecutionStatus` has no body-size value, and 413's error
    `type` is already `invalid_request_error`.
  - **Rejected alternatives**: buffering the whole body before authentication (every
    unauthenticated client could make the gateway read up to 1 MB, and it changes the streaming
    design); amending the constitution (out of scope).
- **Why the declared-size check runs before authentication**: only middleware can stop an
  oversized body before it is read. The limit itself isn't sensitive, so returning 413 before 401
  reveals nothing useful.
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

## R24. Free-tier providers: GroqCloud and OpenRouter (Amendment A1)

- **Decision** (owner-approved 2026-12-31, spec FR-003.3, FR-003.4, FR-006.4, FR-010.5, FR-010.6):
  - **Providers**: `groq` and `openrouter` join the `Provider` enum. Both are executed by the
    existing `LiteLLMExecutor` with LiteLLM's built-in prefixes (`groq/<model>`,
    `openrouter/<vendor>/<model>`), `api_key` read from the model's `api_key_env`
    (conventionally `GROQ_API_KEY` and `OPENROUTER_API_KEY`), and LiteLLM's default endpoints, so
    `api_base` isn't needed. No provider-specific code is added anywhere else: classification,
    eligibility, ranking, and policy evaluation are unchanged, and `CompositeExecutor` still
    dispatches every non-mock provider to LiteLLM.
  - **Credentials**: `api_key_env` is required for both (they are hosted APIs). Neither is listed
    as `required` by default, so a missing key makes the model unavailable
    (`credentials_missing`) instead of failing startup.
  - **Prefix check** (owner-approved 2026-12-31): `provider_model` must start with the
    provider's LiteLLM prefix. LiteLLM picks the vendor from the model string, while the gateway
    picks the credential from the configured provider. If the two disagree (for example
    `provider: groq` with `openai/gpt-4o`), a Groq key would be sent to OpenAI. The check closes
    that gap for all providers.
    - **Where it runs**: in the `ModelConfig` schema validation, so `load_configuration`
      enforces it at startup for every entry (enabled or disabled), before credentials are
      resolved and before any model can be executed.
    - **Mapping**: one constant maps provider to prefix (`openai` → `openai/`, `anthropic` →
      `anthropic/`, `gemini` → `gemini/`, `groq` → `groq/`, `openrouter` → `openrouter/`,
      `vllm` → `hosted_vllm/`, `mock` → `mock/`). A new provider can't be added without an
      entry, which a test enforces.
    - **Comparison**: exact and case-sensitive on the text before the first `/`; there must be a
      non-empty model identifier after it.
    - **Compatibility**: all 44 existing entries in `config/models.yaml`, `config/models.mock.yaml`,
      and `tests/fixtures/models.test.yaml` already comply, so no existing configuration changes.
  - **No paid fallback**: each model carries `billing: free | paid` (default `paid`; `mock` is
    always `free` and may carry synthetic prices for cost-ranking tests; a non-mock `free` model
    has zero prices). `free_only_policies` names the policies that
    only free models may allow, and startup rejects any paid model that allows one. Because
    authorization is checked before every other eligibility step and the selected model is never
    replaced, a client limited to free-only policies can't reach a paid model by any path. Paid
    use requires an explicit grant: a client policy that a paid model allows. The billing label
    is configuration data, never a routing input, so routing logic and determinism (FR-005.4)
    are unchanged.
  - **Nothing hardcoded**: model identifiers, capabilities, context windows, prices (zero for
    free tiers), and availability are all configuration. Provider rate limits are handled only
    reactively (429 → retryable with `Retry-After`, R12). The gateway keeps no provider
    catalogs, quota tables, or rate-limit settings.
  - **Shipped free-tier registry**: `config/models.free.yaml` (contracts/configuration.md §1a)
    declares example Groq, OpenRouter (`:free`), and Gemini free-tier models plus one mock model,
    all `billing: free`, under a single free-only `general` policy, so it works with the
    `clients.example.yaml` template and runs with no keys at all (only the mock model is then
    available).
  - **Testing**: mocked tests use LiteLLM `mock_response=` or a patched `acompletion`, with no
    network: request shape (prefixed model string, `api_key` from the right variable,
    `num_retries=0`, `max_retries=0`), response normalization, 429 with `Retry-After`, 401 and 402
    as permanent, and `credentials_missing` when the key is unset. These, as client
    `client-free-dev`, are the only automated verification of Groq and OpenRouter.
  - **Manual verification script** `scripts/live_smoke.py` (not a test; R18):
    - **Invocation**: only by explicit developer action, `uv run python scripts/live_smoke.py
      --confirm-live`. Without the flag it does nothing (exit 2). It refuses to run when the `CI`
      environment variable is set, and pytest never collects it.
    - **Free models only, no paid fallback**: it loads `config/models.free.yaml` (overridable)
      through `load_configuration`, builds the gateway in-process with an in-memory key whose
      client holds only the file's `free_only_policies` (it refuses to run if there are none),
      and requests only `billing: free`, available, non-mock models by explicit id. It aborts if
      a response names a different or non-free model.
    - **Credentials**: read only from each model's `api_key_env`; reported as `set` or
      `missing`, never printed or logged. Missing keys mean `skipped`, and with nothing to call
      it exits 2 without any provider request.
    - **Small and rate-limit friendly**: one request per model, at most 3 by default (hard cap
      5), sent one at a time with a pause of at least 1 s. There are no retries beyond the
      gateway's bounded policy, and after a 429 the rest of that provider's models are skipped.
    - **How it learns the provider status** (owner-approved 2026-12-31, Phase 7 readiness
      finding M4): HTTP error bodies stay sanitized and never carry provider details (spec
      FR-009.5). The script builds the gateway with `create_app(settings, log_handler=…)`, using
      an in-memory handler that keeps the parsed `routing_decision` events. After each response
      it looks up the record whose `request_id` equals the response's
      `X-IntelliRoute-Request-Id` header, after flushing the log queue. The "provider returned
      429" signal is `provider_status_code == 429` in that record. The script reports only the
      record's `status`, `attempts`, `provider_execution_status`, and `provider_status_code`,
      never message content.
    - **Synthetic input**: a fixed built-in prompt, `max_tokens` ≤ 16, and no `user` field.
    - **Report**: model id, provider, HTTP status, status or error code, attempts, latency
      (client-measured and `intelliroute.latency_ms`), and the request id. No response content
      is printed. Exit 0 when everything succeeded, 1 on any failure.
- **Rationale**: Portfolio development without paid subscriptions, using the abstraction the
  constitution mandates (Principle III), with no new dependency and no change to the routing
  core (NFR-006, NFR-014 check 4).
- **Alternatives considered**:
  - *Treating Groq and OpenRouter as OpenAI-compatible `openai` models with a custom
    `api_base`*: works, but hides the real provider in logs and metadata, and it needs the
    credential to be sent to a non-OpenAI host under the `openai` provider name.
  - *A runtime budget guard instead of a configuration rule*: needs spend tracking and shared
    state, which is out of MVP scope ("advanced cost optimization and budget enforcement").
  - *A per-client `allow_paid` flag*: duplicates what usage policies already express, and it
    would change the authentication data model and every existing clients file.
