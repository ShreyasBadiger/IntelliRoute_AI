# Implementation Plan: Intelligent Multi-LLM Gateway MVP

**Branch**: `001-multi-llm-gateway-mvp` | **Date**: 2026-12-31 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-multi-llm-gateway-mvp/spec.md` (clarified
2026-12-31), plus the planning input (stack, layering, routing workflow, API surface).

## Summary

We are building a single-process FastAPI application, structured as a modular monolith with four
layers: api, application, domain, and infrastructure. It exposes an OpenAI-compatible
`POST /v1/chat/completions`. For each request it does the following:

1. The request middleware assigns a request id, starts the latency clock, and rejects bodies over
   the configured size limit with 413 before parsing: a declared oversized `Content-Length`
   before authentication, a streamed body while it is read (R21).
2. Authenticates the caller by comparing the SHA-256 hash of its API key against the configured
   hashes, in constant time.
3. Validates the request in the API layer, enforces the configurable message and image limits,
   and converts it into plain domain objects (`RoutingRequest`, `ProviderRequest`).
4. Classifies the request with deterministic rules.
5. Works out which model capabilities the request needs.
6. Runs the fixed eligibility steps from spec FR-005.2:
   - step 0: at least one model is available anywhere in the registry;
   - step 1: authorization (the caller's policies);
   - step 2: capability, checked over the authorized, configured models;
   - steps 3–5: availability, per-classification priority, and context window.

   The step at which no candidates remain decides the error: 503 `no_available_models`,
   404/403, 422, or 503 `no_eligible_model`.
7. Ranks the remaining models by `(-priority, estimated cost, model id)`. This is a total order
   and doesn't depend on the order of models in the configuration file.
8. Produces a plain-language explanation of the choice. Restricted models are never named or
   counted in anything sent to the client.
9. Runs the request through a `ModelExecutor` port. The production adapter uses LiteLLM; tests use
   a mock adapter.

Retryable failures (connection errors, timeouts, rate limits, retryable 5xx) are retried on the
same model:
- at most `retry_count` times (default 2);
- with exponential backoff, honoring `Retry-After`;
- always within a total request deadline (default 60 s).

`RetryPolicy` is the only retry mechanism; LiteLLM's retries are disabled.

The application layer assembles one routing record per authenticated request. The request
middleware finalizes its latency and overhead after the response is prepared, and writes it as a
structured `routing_decision` log event. Routing metadata is also returned in `X-IntelliRoute-*`
headers and an `intelliroute` field in the response body. The domain layer contains all routing
logic and imports no FastAPI, LiteLLM, Pydantic, API, or infrastructure module. Research
decisions R1–R24 are in [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11

**Primary Dependencies**:

- FastAPI and Uvicorn
- Pydantic v2 and pydantic-settings
- LiteLLM (SDK `acompletion` only, no Router or Proxy; research R1)
- PyYAML

**Storage**: None. Configuration is read from YAML files and environment variables at startup and
never changed afterwards. Routing records go to structured logs only. PostgreSQL and Redis are
explicitly excluded from the MVP.

**Testing**: pytest, pytest-asyncio, HTTPX (`ASGITransport` for in-process integration tests),
the mock `ModelExecutor`, LiteLLM `mock_response` for the adapter test, and an autouse network
guard.

**Target Platform**: Linux container (`python:3.11-slim`). It also runs locally on Windows, macOS,
and Linux through `uv run`.

**Project Type**: A single web service, structured as a modular monolith.

**Performance Goals**: The gateway adds ≤ 50 ms at p95 with an instant mock provider and 50
concurrent requests (SC-009).

**Constraints**:

- Async end to end; log writes go through a queue, so file and console I/O never block the event
  loop (R14).
- Per-attempt provider timeout (default 30 s), capped by a total request deadline (default 60 s)
  that covers all attempts and retry waits (spec FR-006.3).
- Request limits: 1 MB body, 256 messages, 0 images by default; all configurable (spec FR-001.8).
- No outbound network calls in tests.
- No secrets in code, config, logs, or responses. The client `user` value never appears in logs,
  metadata, or errors (spec FR-001.9).

**Scale/Scope**:

- About 5–20 registered models and about 1–50 API clients.
- One process. It is stateless, so it can scale horizontally later.
- The registry is small, so a linear scan of models per request is fine.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design (see below).*

| # | Principle | How the plan complies | Status |
|---|-----------|----------------------|--------|
| I | Policy-driven, provider-agnostic routing | Routing uses only declared signals (classification, capabilities, availability, policy, priority, cost); the domain has no provider SDK imports; registry and rules come from YAML; ordering is fully deterministic (sorted registry, total-order ranking key); each decision records candidates, exclusions, and the deciding factor (R5–R7). | ✅ |
| II | Security & tenant isolation | Bearer API key checked by hashed, constant-time lookup before anything else except the body-size check (R9); keys need at least 128 bits of randomness, and presented keys under 22 characters are rejected (spec FR-002.5); authorization is step 1 of eligibility, so forbidden models can't be selected and are never named or counted in client output; an explicitly requested forbidden model returns the same 404 as an unknown model (R8); 422 is evaluated over authorized models only (R6); no fallback to other models; credentials referenced only by env var name, and literals that look like secrets are rejected (R10); LiteLLM debug logging and callbacks are turned off (R13); request-size limits (R21); the `user` value and other submitted values are never logged or echoed (R22); `routing_decision` records contain no content or keys. | ✅ |
| III | Build on LiteLLM | LiteLLM handles provider adapters, request translation, and response normalization. Its Router is not used, because it would replace our deterministic routing (R1). Retries are orchestrated in the application layer only where the requirements need it, and LiteLLM's and the provider SDKs' own retries are disabled (`num_retries=0`, `max_retries=0`), so retries are never duplicated (R2). This is an approved deviation (Complexity Tracking). | ✅ (approved deviation) |
| IV | Resilience & graceful degradation | Explicit per-attempt timeouts capped by a total request deadline; at most 2 retries, retryable errors only, with exponential backoff and `Retry-After` support (R2, R12); async end to end with non-blocking logging (R14); startup succeeds when optional credentials are missing (those models are just unavailable); typed errors in OpenAI format with no internal details; `/health` reports `degraded`. | ✅ |
| V | Observability & cost transparency | MVP scope (spec FR-007.5): structured JSON logs; a request ID on every entry and response; `client_id` as the tenant ID on every entry after authentication (approved, Complexity Tracking); one `routing_decision` record per authenticated request, assembled by the application layer and finalized by the middleware after the response is prepared, with model, reason, total and provider latency, overhead, provider execution status, usage, and estimated cost (R14, R20). Prometheus metrics and Langfuse tracing are deferred under the **phased-adoption clause of constitution v1.1.0** (approved 2026-12-31). Conditions 1–3 are met by this design. Condition 4 requires a *tracked* feature specification: [specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md) ("Gateway Metrics and Distributed Tracing") is committed (`343adbe`), so Gate G1 in [tasks.md](./tasks.md) is satisfied. It must still be completed before any production deployment that serves external traffic. | ✅ (phased adoption, v1.1.0; Gate G1 satisfied) |
| VI | Test-backed quality with mocked providers | Unit tests for every classification, exclusion step, and tie-break; integration tests for every FR-009.2 status; contract tests including the in-process OpenAI SDK compatibility test; a labeled 80-request evaluation dataset with a frozen holdout for SC-004/SC-005 (R19); deterministic retry and deadline tests through an injectable clock; tests never use real providers, paid APIs, or the network (R11, R18). | ✅ |
| VII | Simplicity & modular architecture | Four layers with one-way dependencies (api → application → domain ← infrastructure); the API layer converts API schemas into domain objects, so the application and domain layers never import `intelliroute.api` (R3); domain logic depends on ports, and dependencies are wired in one composition root, which passes plain configuration values inward; no extra services; new dependencies limited to the stack (R17). | ✅ |
| Stack | Technology constraints | Python, FastAPI, Pydantic, LiteLLM, uv with a committed lockfile, pytest, Docker image. PostgreSQL persistence is deferred to a later phase: the MVP has no persistent state (only read-only config). This is an approved deviation (Complexity Tracking). | ✅ (approved deviation) |
| Workflow | Spec-driven gates | Spec clarified; this plan has a Constitution Check; ruff, mypy, pytest, and secret-free diffs are merge gates. | ✅ |

**Gate result (pre-research)**: PASS (evaluated against constitution v1.1.0). The Principle III
and stack deviations are approved and recorded in Complexity Tracking. Principle V passes under
the phased-adoption clause. Its condition 4 needs a *tracked* metrics-and-tracing feature
specification, and [specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md)
is committed in `343adbe`, which satisfies Gate G1 in [tasks.md](./tasks.md). The spec must stay in
the repository until this feature is merged.

**Post-design re-check (after Phase 1, revised 2026-12-31 after the checklist conflict
resolution, constitution v1.1.0, and the analysis remediation decisions)**: PASS (Gate G1
satisfied). The data model, contracts, and quickstart keep:
- the layer boundaries, with API-to-domain conversion in the API layer and no API or
  infrastructure imports in the application or domain layers;
- the security rules: hash-only keys of at least 128 bits, credential references by name only,
  authorization at step 1, identical 404s, a 422 evaluated over authorized models only,
  restricted models never counted in client output, request-size limits, and a `user` value that
  is never logged or echoed;
- determinism: the registry is sorted by id, the ranking is a total order, and the configuration
  order doesn't matter (retry timing doesn't affect routing);
- the constitution's fail-fast rule: invalid configuration and missing **required** credentials
  stop startup;
- a single, bounded retry mechanism with a total request deadline.

No new violations were introduced.

**Amendment A1 re-check (free-tier providers, 2026-12-31)**: PASS, with the constitution unchanged
(v1.1.0):
- **I**: Groq and OpenRouter are configuration-only. Routing inputs are unchanged, and `billing`
  is never a routing input.
- **II**: authorization stays step 1; a paid model can't allow a free-only policy (startup check),
  and there is no fallback, so a free-only client can't reach a paid model. The `provider_model`
  prefix rule keeps each credential with its own vendor. Clients whose policies match no model
  fail closed (spec FR-010.7).
- **III**: execution stays in LiteLLM, with no provider-specific code (R24).
- **VI**: every automated test uses mocked providers under the network guard with no bypass.
  Real free-tier checks are only the manual script `scripts/live_smoke.py`, which is not a test,
  is never run by pytest or CI, and is excluded from the image (R18, R24).
- **VII**: no new layer or service.

## Architecture

### Layers and dependency rule

```text
            ┌──────────────────────────────────────────────┐
 HTTP  ───▶ │ api  (middleware, FastAPI routers, auth,     │
            │ schemas, API→domain mappers, errors)         │
            └───────────────┬──────────────────────────────┘
                            │ calls with domain objects only
            ┌───────────────▼──────────────────────────────┐
            │ application (ChatCompletionService,          │
            │   RetryPolicy, RoutingRecord assembly)       │
            └───────┬──────────────────────────┬───────────┘
                    │ uses                     │ via ports (Protocols)
            ┌───────▼──────────────┐   ┌───────▼───────────────────────────┐
            │ domain (pure Python) │◀──│ infrastructure (LiteLLM executor, │
            │ classifier, router,  │   │ mock executor, YAML/env config,   │
            │ eligibility, ranking,│   │ key store, JSON queue logging)    │
            │ explanation, ports   │   └───────────────────────────────────┘
            └──────────────────────┘
```

- `domain` imports only the standard library and `intelliroute.domain`.
- `application` imports `domain` only. It never imports `intelliroute.api`,
  `intelliroute.infrastructure`, FastAPI, Pydantic, or LiteLLM. It receives domain objects and
  plain configuration values (for example the retry settings) from its callers.
- `infrastructure` imports `domain`, Pydantic, LiteLLM, and PyYAML.
- `api` imports `application`, `domain` types, and FastAPI and Pydantic. It converts API schemas
  into domain objects (`api/mappers.py`) and reaches infrastructure only through the composition
  root (`api/app.py`), which reads `Settings` and passes plain values inward.
- These rules are enforced by a unit test that checks the imports of each layer's modules
  (`tests/unit/test_layering.py`). It explicitly forbids `intelliroute.api` in `domain` and
  `application`.

### Module responsibilities

| Module | Responsibility |
|--------|----------------|
| `domain/types.py` | Enums (data-model §1). |
| `domain/models.py` | Frozen dataclasses for entities loaded from configuration: `ModelDefinition`, `ExecutionTarget`, `MockBehavior`, `ApiClient`, `ClientContext`, `RoutingRules` (data-model §2.1, §2.3, §2.4). |
| `domain/routing_types.py` | Frozen dataclasses for per-request entities: `RoutingRequest`, `ClassificationResult`, `CandidateEvaluation`, `RoutingDecision`, `ExecutionResult`, `TokenUsage`, `AssistantMessage` (data-model §2.5–§2.9). |
| `domain/registry.py` | `ModelRegistry`, sorted by id when loaded and never changed afterwards (it may be empty); `available_count()` and `authorized_for(policies)`. |
| `domain/tokens.py` | `TokenEstimator` protocol and the default heuristic (R4); `select_max_output_tokens`; the single shared message-counting function `count_message_parts` and the FR-005.7 helpers `estimate_tokens`/`estimate_text_tokens`, used by the API mapper and the mock executor (R11). |
| `domain/classification.py` | `RuleBasedClassifier`: precedence rules, returns `ClassificationResult` (R5). |
| `domain/capabilities.py` | `resolve_required_capabilities()` (R6). |
| `domain/eligibility.py` | Ordered filters returning `CandidateEvaluation`s (R7). |
| `domain/ranking.py` | Total-order ranking key and deciding-factor detection (R7). |
| `domain/explanation.py` | Deterministic reason-string builder (data-model §2.8). |
| `domain/router.py` | `RoutingEngine.route(request, client, rules) -> RoutingDecision`: runs the routing workflow steps a–h and raises domain errors. |
| `domain/errors.py` | `NoAvailableModelsError`, `ModelNotFoundError`, `NoAuthorizedModelsError`, `UnsupportedCapabilityError`, `NoEligibleModelError`, `ProviderError` (with `retry_after_s`). |
| `domain/ports.py` | `ModelExecutor` protocol (`async execute(model, request: ProviderRequest, timeout_s) -> ExecutionResult`), `Clock` protocol (monotonic time and `async sleep`), and the `ProviderRequest` dataclass (data-model §2.12): full messages, forwarded parameters, and `user`, passed through to the executor and never read by routing logic. |
| `application/chat_service.py` | `ChatCompletionService.complete(routing_request, provider_request, client, request_id, deadline)`: routes, executes with retry, computes the usage-based cost, and returns `ChatOutcome` or raises `ChatFailed`, both carrying the assembled `RoutingRecord` (it never logs it). Receives domain objects only. |
| `application/outcomes.py` | `ChatOutcome(result, record, selected)` and the `ChatFailed(status, record, cause)` exception (data-model §2.13). Imports only `domain` and `application/records.py`. |
| `application/retry.py` | `RetryPolicy(retry_count, backoff_base_s, clock)`, all plain values; it stores no deadline. `run(call, deadline, attempt_timeout_s)`: the absolute `deadline` is computed once at the API boundary and passed in; retryable-only retries, exponential backoff with `Retry-After`, each attempt's timeout `min(attempt_timeout_s, deadline − now)`, no attempt or wait past the deadline, attempt counting, phase timing (R2). |
| `application/records.py` | `RoutingRecord` assembly, `finalize(latency_ms)` (sets `latency_ms` and `overhead_ms`), and redaction-safe, JSON-round-trippable serialization. |
| `infrastructure/config/settings.py` | `Settings` (pydantic-settings, `INTELLIROUTE_` prefix), including the retry, deadline, and request-limit values. Read only by the composition root. |
| `infrastructure/config/schemas.py` | Pydantic schemas for the models, routing, and clients files (contracts/configuration.md). |
| `infrastructure/config/loader.py` | Loads and validates all files together; builds `ModelRegistry`, `RoutingRules`, `ApiClient`s; resolves credentials per provider policy (fails startup for `required`, marks models unavailable for `optional`) (R10). |
| `infrastructure/security/key_store.py` | `ApiKeyStore.authenticate(raw_key) -> ClientContext or None`, which rejects keys shorter than 22 characters before hashing (R9). |
| `infrastructure/llm/litellm_executor.py` | Calls `litellm.acompletion` with `num_retries=0` and `max_retries=0`, normalizes responses, maps exceptions and `Retry-After` (R12), hardens LiteLLM settings (R13). |
| `infrastructure/llm/mock_executor.py` | Deterministic mock behaviors, including slow, connection-error, retryable, and rate-limited behaviors (R11). |
| `infrastructure/llm/composite_executor.py` | Sends each request to the mock or LiteLLM executor based on the model's configured provider. Every non-mock provider (openai, anthropic, gemini, groq, openrouter, vllm) goes to LiteLLM; adding a provider needs no routing change (R24). |
| `infrastructure/logging.py` | JSON formatter, request-ID and client-ID context variables and filter, and the `QueueHandler`/`QueueListener` setup (R14). |
| `api/app.py` | `create_app(settings=None)` factory and lifespan; the composition root that reads `Settings`, starts and stops the log listener, and wires everything into `app.state`, passing plain values inward. It builds **one** `Clock` and gives it to both the middleware and `RetryPolicy` (R20). |
| `api/dependencies.py` | FastAPI dependencies: `get_service`, and `require_client` (an `async def`, so the `client_id` context variable it sets stays visible for the rest of the request; authentication; stores `ClientContext` on the request). |
| `api/middleware.py` | Pure-ASGI middleware: request id, latency clock, body-size limit (413; a minimal `invalid_request` record when the limit is passed after authentication), `X-IntelliRoute-Request-Id` on every response, finalizing and emitting the routing record after the response is prepared, and handling unexpected exceptions with a sanitized 500 and exactly one record (R20, R21). |
| `api/mappers.py` | Converts a validated `ChatCompletionRequest` into `RoutingRequest` and `ProviderRequest`, enforcing the message and image limits (R3, R21). |
| `api/schemas/` | `chat.py`, `models.py`, `errors.py`, `health.py` (data-model §4). |
| `api/errors.py` | Exception handlers that map domain and application errors (including `ChatFailed`, data-model §2.13) to `ErrorResponse` and status codes, and the request-limit error types raised by the mapper. They never echo submitted values (R22), and they build a minimal record for authenticated requests that fail before the service runs. A handler for Starlette's `HTTPException` rewrites framework 404/405 responses into the envelope (R15). No catch-all `Exception` handler is registered; the middleware owns unexpected errors (R20). |
| `api/routes/` | `chat.py` (takes the raw `Request`: authenticate first, then read and validate the body with `ChatCompletionRequest.model_validate_json`, then map), `models.py`, `health.py`. |
| `main.py` | `app = create_app()` for Uvicorn. |
| `__main__.py` | `python -m intelliroute`: reads `Settings` and runs Uvicorn on `host`/`port` with `access_log=False` and `log_config=None`; the supported start command (R14, spec NFR-013). |

## Routing workflow

```text
POST /v1/chat/completions
 1. middleware: request_id = new id; t0 = clock; declared Content-Length > max_request_bytes
       → 413 payload_too_large (request_rejected log; no record; body never read)
    (a body streamed past the limit while the route reads it → 413 as well; after
     authentication this adds one minimal invalid_request record, R21)
 2. route (takes the raw FastAPI Request; declares NO Pydantic body parameter, so FastAPI
    doesn't read or parse the body before authentication):
       require_client: Bearer → key < 22 chars? reject : sha256 → constant-time lookup
       → ClientContext stored on the request | 401 (auth_rejected log; no record)
       Authentication runs before any body parsing, so a missing or invalid key always gets
       401, even with malformed JSON.
 3. route, after authentication: body = await request.body() (already size-limited by the
    middleware); ChatCompletionRequest.model_validate_json(body)
       malformed JSON or schema failure → 400 invalid_request (param = field path, or null for
       malformed JSON; values never echoed) with a minimal routing record for the
       authenticated client
 4. api/mappers.py: enforce max_messages / max_images → 400 invalid_request;
       build RoutingRequest (routing signals; only user-message text, for keywords)
       and ProviderRequest (full messages + forwarded params + user, opaque to routing)
       deadline = t0 + total_deadline_s
 5. application.ChatCompletionService.complete(routing_request, provider_request, client,
       request_id, deadline)   [domain objects and plain values only]
 6. domain.RoutingEngine.route(routing_request, client, rules):
    a. classify (FR-004.2 inputs only; precedence rules)              → ClassificationResult
    b. resolve required capabilities (FR-005.1)                       → set[Capability]
    c. step 0: registry.available_count() == 0                       → NoAvailableModelsError (503 no_available_models)
    d. step 1: authorized = registry.authorized_for(client.policies)
         explicit: model unknown or not in authorized                → ModelNotFoundError (404, identical bodies)
         explicit and authorized: only the named model goes on to steps 2, 3, 5 (no step 4,
           no ranking, no fallback; considered_count = 1; research R8)
         auto: authorized empty                                       → NoAuthorizedModelsError (403 no_eligible_model)
    e. step 2: keep authorized models having all required caps;
         none                                                         → UnsupportedCapabilityError (422)
    f. steps 3–5: availability → classification priority (auto only) → context window
         none                                                         → NoEligibleModelError (503 no_eligible_model)
    g. rank (-priority, est_cost, model_id); detect deciding factor
    h. build explanation (authorized counts only)                     → RoutingDecision
 7. application: RetryPolicy.run(call=lambda timeout_s: executor.execute(selected, provider_request, timeout_s),
       deadline=deadline, attempt_timeout_s=selected.timeout_s)
       each attempt's timeout = min(attempt_timeout_s, deadline − now); no attempt starts at or
       after the deadline
       retryable error (connection, timeout, 429, 500/502/503/504/529) → wait max(backoff, Retry-After),
         unless the wait would reach the deadline → retry same model (≤ retry_count)
       non-retryable → stop
       → ExecutionResult | ProviderError (504 if last was timeout, else 502)
 8. compute the usage-based cost (if usage present): (prompt × input price + completion ×
    output price) / 1,000,000 in Decimal, six decimals; "0.000000" for billing: free models
 9. assemble RoutingRecord (status, decision, attempts, provider_execution_status,
    provider_status_code, provider phase latency, operator-only policy_restricted_count)
    and return it to the API layer in ChatOutcome, or raise ChatFailed carrying it
    (data-model §2.13)
10. api: ChatCompletionResponse (+ intelliroute, provisional latency) and X-IntelliRoute-*
    headers, or ErrorResponse; record placed on request.state
11. middleware, at http.response.start: latency_ms = now − t0; overhead_ms = latency_ms −
    provider_latency_ms; after the response is passed on, emit the single "routing_decision" event
    (the write itself is not measured)
```

## Error handling strategy

- **Domain errors are typed exceptions.** The api layer has one exception handler per type, each
  producing an `ErrorResponse` with the mapping below; routing and provider failures from the
  service arrive as `ChatFailed`, mapped by cause type (data-model §2.13). Stack traces are never
  returned. Anything unexpected becomes `500 internal_error` **in the request middleware**, not
  in a FastAPI `Exception` handler, which Starlette would run outside the middleware. Only the
  exception class is logged, with the request ID; never its message (R20).
- **Provider error messages are never passed to the client.** The client gets a generic message
  plus the request ID. The log gets `error_class` and `status_code` only.
- **Configuration errors stop startup.** `create_app` raises during the lifespan, Uvicorn exits
  non-zero, and the error names the file, entry, and field path, without values. This includes
  missing credentials for a provider declared `required`. Missing *optional* credentials don't
  stop startup; they only mark models unavailable (spec FR-010.4).

The authoritative mapping is spec FR-009.2:

| Condition | HTTP | `error.code` |
|-----------|------|--------------|
| Missing, unknown, or disabled key, or a key shorter than 22 characters | 401 | `invalid_api_key` (type `authentication_error`) |
| Body larger than `max_request_bytes` (declared length checked before auth; streamed bodies while read) | 413 | `payload_too_large` (type `invalid_request_error`) |
| Malformed JSON (after authentication), schema or validation failure, `stream=true`, `n>1`, no user text, too many messages or images | 400 | `invalid_request` (type `invalid_request_error`) |
| Explicit model unknown or not authorized (identical bodies) | 404 | `model_not_found` |
| No authorized, configured model supports the required capabilities (step 2) | 422 | `unsupported_capability` |
| Automatic routing, caller authorized for no models (step 1) | 403 | `no_eligible_model` |
| Authorized models support the required capabilities, but none is currently eligible: unavailable, not configured for the classification, or context window too small (steps 3–5) | 503 | `no_eligible_model` |
| No models configured, or none available (step 0) | 503 | `no_available_models` |
| Final attempt timed out (including deadline exhaustion during an attempt) | 504 | `provider_timeout` |
| Provider failure (non-retryable, or retryable but retries exhausted or cut short by the deadline), persistent provider rate limit, or malformed response | 502 | `provider_error` |
| Unexpected exception | 500 | `internal_error` |
| Unknown path / unsupported method (framework response rewritten, R15) | 404 / 405 | `invalid_request` (type `invalid_request_error`) |

## Security design

- **Authentication**: `Authorization: Bearer <key>`. SHA-256 hashes are compared against every
  configured hash with `hmac.compare_digest`, so timing doesn't reveal a match. Disabled clients
  are rejected. There is no fallback to anonymous access. Every route except `/health` (and the
  informational documentation pages while `INTELLIROUTE_DOCS_ENABLED` is true, R15) requires
  authentication, and on the chat route it runs **before** the body is parsed (only the size
  limit runs earlier), so missing or invalid keys always get 401. Keys must carry at least 128
  bits of randomness; presented keys under 22 characters are rejected before hashing; no usable
  key is shipped in `config/`, `docs/`, `README.md`, or `quickstart.md` (isolated test-only keys
  are allowed in `tests/`; spec FR-002.5); key
  rotation is out of scope (spec FR-002.5, R9).
- **Authorization**: `ClientContext.policies` must intersect `ModelDefinition.allowed_policies`.
  This is step 1 of eligibility, and it runs before the capability, availability, classification,
  and context checks. `/v1/models` is filtered the same way.
- **Paid-model authorization** (Amendment A1, spec FR-010.5, R24): a paid model can't allow a
  policy listed in `free_only_policies` (checked at startup). Together with step 1 and the
  no-fallback rule, a free-only client can never be routed to a paid model.
- **Credential-to-vendor binding** (spec FR-006.4): `provider_model` must start with its
  provider's LiteLLM prefix, so a credential named for one provider is never sent to another
  vendor.
- **Request limits**: body ≤ 1 MB (413 before parsing; declared sizes before authentication), ≤ 256 messages, and
  0 images by default (400); all configurable (spec FR-001.8, R21).
- **Secrets**: provider keys come only from the environment variables named in config. `.env`,
  `clients.yaml`, and `clients.local.yaml` are git-ignored; only `*.example` files are committed.
  The config schema forbids literal credential fields and rejects values that look like secrets.
- **Leak prevention**: the gateway never logs message content or the client `user` value.
  LiteLLM debug output, telemetry, and callbacks are turned off. Routing records and error bodies
  are built from allowlisted fields only, and validation errors never echo submitted values
  (R22). One shared test helper asserts that no prompt marker, `user` marker, key, or hash
  appears in captured logs, records, headers, or error bodies.
- **Information disclosure**: restricted models are never named **or counted** in client-facing
  explanations, errors, or the model list. The count appears only in the operator log. An
  explicitly requested restricted model gets the same 404 as an unknown one. A 422 is evaluated
  over authorized models only. `/health` exposes no model ids. `api_key_env`, `api_base`, and
  `provider_model` are never serialized.

## Testing strategy

| Level | Location | What it covers |
|-------|----------|----------------|
| Unit | `tests/unit/domain/` | Classifier: each rule, precedence, user-only keyword scope, word boundaries, threshold boundaries (±1 token or turn). Capability resolver. Each eligibility step and the outcome when it leaves no candidates (503 `no_available_models`, 404, 403, 422, 503 `no_eligible_model`). Ranking: priority, cost tie-break, id tie-break, single candidate. Explanation text, including that restricted models are never named or counted. Determinism over 1,000 repetitions, with the configuration order reversed (SC-003). |
| Unit | `tests/unit/application/` | RetryPolicy, with a fake `Clock` (deterministic, no real waiting): retryable vs non-retryable classes; attempts for 0–2 retries; exponential backoff values; `Retry-After` honored, and skipped when it would pass the deadline; per-attempt timeout capped by the remaining deadline; total phase time ≤ deadline including backoff; retry exhaustion; slow-response and connection-timeout simulations; constructed from plain values only. Cost computation. RoutingRecord field completeness (including provider execution status and overhead), redaction (no `user` value), and JSON round-trip (NFR-014). ChatCompletionService receives only domain objects and returns the record without logging it. |
| Unit | `tests/unit/infrastructure/` | Config validation: one test per rejection rule in contracts/configuration.md, including `RoutingFile.version` and `ClientsFile.version`. Credential resolution matrix: required/optional/mock × set/unset × enabled/disabled. Empty `models: []` accepted. Settings defaults and ranges for retry, deadline, and limits. Queue-based logging: records enqueue without blocking and are flushed on shutdown. Key store: match, miss, disabled, short key rejected without lookup, duplicates rejected. LiteLLM exception mapping table and `Retry-After` parsing (R12). |
| Unit | `tests/unit/api/` | Chat schema field rules (data-model §4); mapper limits (messages, images) and the split into `RoutingRequest` and `ProviderRequest`, with `user` only in `ProviderRequest`. |
| Unit | `tests/unit/test_layering.py` | Import-boundary enforcement (Principle VII, NFR-014 checks 2–3), including no `intelliroute.api` imports in `domain` or `application`. |
| Integration | `tests/integration/` | `httpx.AsyncClient(transport=ASGITransport(app))` with `models.mock.yaml`. Covers: user-story acceptance scenarios US1–US6; every FR-009.2 status and code, including 413, message and image limits, an empty-registry app, and an all-unavailable app (503 `no_available_models`); byte-identical 404s for unknown and restricted models; retry exhaustion and `Retry-After` through mock behaviors with short timeouts; headers and body metadata; exactly one middleware-emitted `routing_decision` log per authenticated request, with `overhead_ms`; no content or `user` value in logs, records, headers, or errors (shared helper `tests/support/assertions.py`); `/v1/models` policy filtering; `/health`; configuration-driven classification changes and provider dispatch (NFR-014 check 4). |
| Integration | `tests/integration/test_litellm_adapter.py` | The real `LiteLLMExecutor` with `mock_response=`: request translation, response normalization, `num_retries=0` and `max_retries=0` passed, per-attempt timeout passed, no network. Includes Groq and OpenRouter request shapes (prefixed model string, `api_key` from `GROQ_API_KEY` or `OPENROUTER_API_KEY`). |
| Integration | `tests/integration/test_free_tier_providers.py` | Groq and OpenRouter through the full HTTP path with `acompletion` patched (no network): success and metadata, 429 with `Retry-After` retried, 401 and 402 not retried, `credentials_missing` models excluded, and a free-only client never routed to a paid model (R24). |
| Contract | `tests/contract/` | Responses validated against the schemas in `contracts/openapi.yaml`. **SDK compatibility (SC-001a)**: the official `openai` Python SDK, with `http_client=httpx.AsyncClient(transport=ASGITransport(app))`, runs `chat.completions.create(model="auto")` and `models.list()`, and gets the SDK's standard exception class for each documented error status. |
| Evaluation | `tests/eval/` + `tests/fixtures/classification_eval.yaml` | 80-request labeled dataset with a dev/holdout split (R19). Holdout overall accuracy ≥ 90% and per-class recall ≥ 80% (SC-004). 0 ineligible selections across 3 policy profiles (SC-005). The frozen holdout is protected by a SHA-256 manifest. |
| Perf (opt-in) | `tests/perf/test_bench_overhead.py` (marker `perf`) | The R20 methodology: the gateway in its own subprocess (`python -m intelliroute`, 1 Uvicorn worker), 20 mock models, a bench clients file, 50 concurrent clients, 500 warm-up + 10,000 measured requests, 3 runs; captured record count must equal requests and no log records may be dropped; median-run p95 of the middleware-finalized `overhead_ms` ≤ 50 ms, asserted only on the reference hardware (`IR_BENCH_REFERENCE=1`; SC-009). |
| Manual (not a test) | `scripts/live_smoke.py`, run by hand with `--confirm-live` | Verifies real free-tier providers (Gemini, Groq, OpenRouter) through the in-process gateway with `config/models.free.yaml`: free models only, a client limited to free-only policies, a few synthetic requests one at a time, and keys never printed. Refuses when `CI` is set; pytest never collects it. Only its safety guards are unit-tested, offline (`tests/unit/test_live_smoke_guards.py`) (spec NFR-010, R18, R24). |
| Manual review | Quickstart run (T082) | 10 sampled routing explanations reviewed by a person who doesn't read the code (SC-006). |

An autouse fixture blocks non-loopback sockets and clears provider credential environment
variables (R18). This applies to every test without exception, including the SDK compatibility
test, which stays in-process. Async tests use pytest-asyncio in auto mode. The default
`uv run pytest` excludes `perf` and needs no credentials or paid providers (SC-010). No test
marker or fixture bypasses the guard. Real-provider checks are only the manual script
`scripts/live_smoke.py`, which isn't part of the suite or CI (constitution Principle VI).

## Dependency management

- **uv** with `pyproject.toml` and a committed `uv.lock`. `requires-python = ">=3.11"`.
- **Runtime**: `fastapi`, `uvicorn[standard]`, `pydantic>=2`, `pydantic-settings`, `litellm`,
  `pyyaml`.
- **Dev group**: `pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`, `types-PyYAML`, `openai`
  (the reference client for the in-process compatibility test only; it never calls OpenAI).
- Version bounds use compatible lower bounds, with an upper bound only on LiteLLM's minor version
  because it changes quickly. Reproducibility comes from the lockfile.
- **Docker**: multi-stage build (R17): a builder stage (`python:3.11-slim` plus `uv`) runs
  `uv sync --frozen --no-dev --no-editable`; an optional `test` stage adds the dev group and runs
  the suite under Python 3.11 (spec NFR-001); the runtime stage is `python:3.11-slim` running as
  a non-root user, entry point `python -m intelliroute`, a `HEALTHCHECK` on `/health`, and
  `config/` mounted read-only. `README.md` must be committed and in the build context (it is the
  package readme). `.dockerignore` keeps `.env`, virtual environments (`.venv`, `proj_venv`),
  `tests/` (except for the `test` stage), `specs/`, `scripts/` (manual verification scripts),
  and real clients files out of the build context.
- **Local environment**: uv's default is `.venv`; this repository's developers set
  `UV_PROJECT_ENVIRONMENT=proj_venv` (R17).
- **CI**: optional and outside the MVP scope; the gates below are run by developers (R17).
- **Quality gates**: `ruff check`, `ruff format --check`, `mypy src` (strict), and
  `mypy scripts/live_smoke.py` under the same strict settings, plus the default `pytest` suite,
  which never calls a real provider.

## Implementation dependencies (build order)

Before step 1, Pre-Implementation Gate G1 in [tasks.md](./tasks.md) must hold: the feature 002
spec is committed.

1. **Project skeleton**: `pyproject.toml`, uv lock, ruff/mypy/pytest config, `.gitignore`
   (`.env`, `config/clients*.yaml` except `*.example.yaml`), `.env.example`, network-guard
   `conftest.py`.
2. **Domain types, registry, token estimator**. No dependencies.
3. **Classifier → capability resolver → eligibility → ranking → explanation → RoutingEngine**,
   each with unit tests. Depends on 2.
4. **Configuration schemas and loader, settings, key store**. Depends on 2. Can be built in
   parallel with 3.
5. **Executor port implementations**: mock executor, LiteLLM executor, composite executor.
   Depends on 2.
6. **Application layer**: RetryPolicy, ChatCompletionService, RoutingRecord. Depends on 3 and 5.
7. **Logging infrastructure** (queue-based). Depends on 1. Needed by 6 and 8.
8. **API layer**: schemas, API-to-domain mappers, middleware (body limit, latency
   finalization), authentication dependency, error handlers, routes, and the `create_app`
   composition root. Depends on 4, 6, and 7.
9. **Integration, contract (including the OpenAI SDK compatibility test), evaluation-dataset, and
   perf benchmark**. Depends on 8. The evaluation dataset must be labeled, and its holdout frozen,
   *before* classification thresholds are tuned (R19).
10. **Dockerfile and quickstart verification**. Depends on 8.

## Key architectural decisions & trade-offs

| Decision | Benefit | Trade-off / cost |
|----------|---------|------------------|
| Modular monolith, one process (NFR-013) | Simple to deploy and debug; no network between our own components | Can't scale layers independently (not needed at MVP scale) |
| Domain uses plain dataclasses, not Pydantic (R3) | Pure, fast, immutable, framework-free domain | Mapping code at the boundaries |
| LiteLLM SDK only, not Router or Proxy (R1) | Routing stays ours, deterministic and explainable | We give up LiteLLM's load-balancing and fallback (out of scope anyway) |
| App-owned retry (R2) | Exact attempt count, a closed list of retryable errors, `Retry-After`, a total deadline, and deterministic tests | Reimplements a small LiteLLM feature; LiteLLM's and the SDKs' retries must stay disabled to avoid duplicates (approved deviation) |
| Middleware-finalized latency (R20) | The measurement covers authentication, validation, response assembly, and logging, matching SC-009 | The body's `intelliroute.latency_ms` is only provisional; the routing record holds the authoritative value |
| Body-size check before authentication (R21) | Bodies with an oversized declared length are never read, and no body is read past the limit | Unauthenticated oversized requests get 413 instead of 401 (the limit isn't sensitive); a streamed body is only caught while read, after authentication, and then gets a minimal record |
| Chat route parses the body itself, after authentication (R21) | Missing or invalid keys always get 401, even with malformed JSON; authenticated malformed requests still get a routing record | No automatic FastAPI body binding; the route calls `model_validate_json` and the error handler maps its errors |
| Queue-based logging (R14) | File and console writes never block the event loop | One extra listener thread; logs must be flushed on shutdown |
| Heuristic token estimation (R4) | Deterministic, no dependencies, provider-neutral | Estimates can be off by ±20–30%; covered by the output reserve and large context windows |
| Static config, applied on restart | Simple, validated as a whole, no partial states | No hot reload (future: dynamic configuration) |
| SHA-256 key hashes (R9) | A leaked config isn't usable; negligible latency | Requires high-entropy keys: at least 128 bits by requirement (spec FR-002.5) |
| 404 for forbidden explicit models (R8) | No disclosure of which restricted models exist | Clients can't tell "forbidden" from "missing" (by design) |
| Logs-only routing records | No database needed (NFR-013) | No query or audit UI until PostgreSQL and Langfuse are added (Langfuse tracing: deferred feature [002](../002-gateway-observability/spec.md)) |
| `/v1/models` filtered by policy (R15) | Self-service discovery without an admin role | Operators need a policy granting all models to see the full registry |
| Free-tier providers via LiteLLM, paid use gated by policy (R24, Amendment A1) | Groq and OpenRouter need no new code paths; a free-only client can never reach a paid model, enforced at startup, with no routing change | Operators must label models `billing` and keep free-tier identifiers current; there's no runtime spend tracking |
| Provider-prefix check on `provider_model` (R24) | A credential is never sent to the wrong vendor | Model strings must use LiteLLM's provider prefixes |

## Project Structure

### Documentation (this feature)

```text
specs/001-multi-llm-gateway-mvp/
├── plan.md              # This file
├── research.md          # Phase 0 decisions R1–R24
├── data-model.md        # Phase 1 entities, config & API schemas
├── quickstart.md        # Phase 1 validation guide
├── constitution-amendment-proposal.md  # Principle V phased adoption (approved; ratified as constitution v1.1.0)
├── contracts/
│   ├── openapi.yaml     # HTTP API contract
│   └── configuration.md # YAML/env configuration contract
├── checklists/
│   ├── requirements.md  # built-in spec quality checklist
│   └── gateway.md       # reviewer requirements-quality checklist
└── tasks.md             # Phase 2 output (/speckit-tasks; not created here)
```

### Source Code (repository root)

```text
README.md                    # overview, setup, usage (T078)
pyproject.toml
uv.lock
Dockerfile
.dockerignore
.env.example
config/
├── models.yaml              # real-provider registry (no secrets)
├── models.mock.yaml         # mock-only registry for local/dev/tests
├── models.free.yaml         # free-tier registry: Groq, OpenRouter, Gemini, mock; all billing: free (Amendment A1)
├── routing.yaml
└── clients.example.yaml     # placeholder hash only; no usable key is shipped
docs/
├── api.md                   # API usage (T079)
├── configuration.md         # environment and configuration guide (T080)
├── architecture.md          # layers, workflow, decisions (T081); links docs/learning/
└── learning/                # learning guides 01–07 (existing; linked, not duplicated)
src/intelliroute/
├── __init__.py
├── __main__.py              # `python -m intelliroute`: Settings → uvicorn.run (no access log)
├── main.py
├── api/
│   ├── app.py               # create_app + lifespan (composition root; reads Settings, passes plain values)
│   ├── dependencies.py
│   ├── middleware.py        # request id, body-size limit, latency finalization, record emission
│   ├── mappers.py           # API schemas → RoutingRequest + ProviderRequest; message and image limits
│   ├── errors.py
│   ├── routes/{chat.py, models.py, health.py}
│   └── schemas/{chat.py, models.py, errors.py, health.py}
├── application/
│   ├── chat_service.py
│   ├── outcomes.py          # ChatOutcome, ChatFailed (data-model §2.13)
│   ├── retry.py
│   └── records.py
├── domain/
│   ├── types.py             # enums
│   ├── models.py            # entities loaded from configuration
│   ├── routing_types.py     # per-request entities
│   ├── registry.py
│   ├── tokens.py
│   ├── classification.py
│   ├── capabilities.py
│   ├── eligibility.py
│   ├── ranking.py
│   ├── explanation.py
│   ├── router.py
│   ├── errors.py
│   └── ports.py             # ModelExecutor, Clock, ProviderRequest
└── infrastructure/
    ├── logging.py           # JSON formatter, context filters, QueueHandler/QueueListener
    ├── config/{settings.py, schemas.py, loader.py}
    ├── security/key_store.py
    └── llm/{litellm_executor.py, mock_executor.py, composite_executor.py}
tests/
├── conftest.py              # network guard, env isolation, app/client fixtures
├── support/assertions.py    # shared no-leak assertion helper (prompt, user, key, hash markers)
├── fixtures/{models.test.yaml, models.empty.yaml, models.bench.yaml, clients.bench.yaml,
│             routing.test.yaml, clients.test.yaml, classification_eval.yaml,
│             classification_eval.holdout.sha256}
├── unit/{domain/, application/, infrastructure/, api/, test_layering.py, test_network_guard.py,
│         test_live_smoke_guards.py}   # last file: offline guard tests for the manual script (A1)
├── integration/
├── contract/                # incl. OpenAI SDK compatibility test (in-process)
├── eval/                    # SC-004/SC-005 evaluation
└── perf/test_bench_overhead.py  # SC-009 benchmark (marker: perf)
scripts/
└── live_smoke.py            # MANUAL free-tier verification; not a test; never in CI or the image (A1, R24)
```

**Structure Decision**: a single project using the `src/` layout and one installable package,
`intelliroute`. Its layer subpackages match the constitution's layering rules (Principle VII).
Domain types are split by concern into small modules (enums, configuration entities, per-request
entities, ports), for a simple modular organization. Tests are split by level, with one shared
assertion helper. User documentation lives in `README.md` and `docs/`. No frontend or extra
services.

## Complexity Tracking

| Violation / deviation | Why needed | Simpler / compliant alternative rejected because |
|-----------------------|------------|-----------------------------------------------|
| ~~Principle V: Prometheus metrics and Langfuse tracing not in the MVP~~ **No longer a deviation (Gate G1 satisfied)** | Constitution v1.1.0 (ratified 2026-12-31) allows pre-production releases to defer metrics and tracing under four conditions. Spec FR-007.5 meets conditions 1–3. Condition 4 is met because [specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md) is tracked: committed in `343adbe` (tasks.md Gate G1). | N/A. **Remaining obligation**: complete feature 002 before any production deployment that serves external traffic. Production observability is still required. |

**Approved deviations** (recorded at the project owner's direction on 2026-12-31; constitution
Governance requires deviations to be justified and approved before merge):

| # | Approved deviation | Constitution reference | Why needed | Simpler / compliant alternative rejected because | Conditions of approval |
|---|--------------------|------------------------|------------|--------------------------------------------------|------------------------|
| D-1 | **PostgreSQL persistence is deferred to a later phase.** | Technology Stack: PostgreSQL/SQLAlchemy for persistent state (policies, tenants, model catalog, usage/audit records) | The MVP writes no persistent state. The catalog, policies, and clients are read-only configuration (spec FR-010), routing records go to structured logs, and the planning input says not to introduce PostgreSQL. | A database would break NFR-013 (single application, no external database) and add infrastructure the MVP doesn't need. | Revisit with dynamic configuration, persistent audit records, or multi-tenant governance. The routing record stays JSON-serializable (spec NFR-014, check 1). |
| D-2 | **Application-level retry orchestration is permitted only where required.** | Principle III (build on LiteLLM; don't reimplement its features) | Spec FR-009.4 and FR-006.3 need an exact attempt count, a closed list of retryable errors, `Retry-After` support, and a total request deadline (R2). | LiteLLM's internal retries don't report attempts, take no cross-attempt deadline, and can't be limited to the approved error list. | Limited to the single `RetryPolicy` in `application/retry.py`; no other component may add retries. |
| D-3 | **Retry mechanisms must not duplicate LiteLLM's internal retry behavior.** | Principle III; Principle IV (bounded retries) | Stacked retries would multiply attempts beyond the approved maximum of 2 and break the deadline and attempt counting. | Not applicable; this condition limits D-2. | Every LiteLLM call passes `num_retries=0` and `max_retries=0`, and the Router is never used (R1, R2). T048 verifies the parameters. |
| D-4 | **`client_id` serves as the tenant identifier for the single-organization MVP.** | Principle V ("tenant ID" in logs; each request attributable to a tenant) | The MVP serves one organization and has no separate tenant model (spec Assumptions). | A tenant entity would add multi-tenant governance, which is out of MVP scope. | `client_id` appears on every log entry after authentication and in every routing record (spec FR-007.5, NFR-011). Usage policies give no multi-tenant isolation guarantee. Revisit with multi-tenant governance. |
