# Implementation Plan: Intelligent Multi-LLM Gateway MVP

**Branch**: `001-multi-llm-gateway-mvp` | **Date**: 2026-12-31 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-multi-llm-gateway-mvp/spec.md` (clarified
2026-12-31), plus the planning input (stack, layering, routing workflow, API surface).

## Summary

We are building a single-process FastAPI application, structured as a modular monolith with four
layers: api, application, domain, and infrastructure. It exposes an OpenAI-compatible
`POST /v1/chat/completions`. For each request it does the following:

1. Authenticates the caller by comparing the SHA-256 hash of its API key against the configured
   hashes, in constant time.
2. Classifies the request with deterministic rules.
3. Works out which model capabilities the request needs.
4. Runs the fixed eligibility steps from spec FR-005.2:
   - step 0: at least one model is available anywhere in the registry;
   - step 1: authorization (the caller's policies);
   - step 2: capability, checked over the authorized, configured models;
   - steps 3–5: availability, per-classification priority, and context window.

   The step at which no candidates remain decides the error: 503 `no_available_models`,
   404/403, 422, or 503 `no_eligible_model`.
5. Ranks the remaining models by `(-priority, estimated cost, model id)`. This is a total order
   and doesn't depend on the order of models in the configuration file.
6. Produces a plain-language explanation of the choice. Restricted models are never named or
   counted in anything sent to the client.
7. Runs the request through a `ModelExecutor` port. The production adapter uses LiteLLM; tests use
   a mock adapter.

Temporary failures are retried on the same model at most `retry_count` times (default 1). Every
request that passes authentication produces one structured `routing_decision` log record. Routing
metadata is returned in `X-IntelliRoute-*` headers and an `intelliroute` field in the response
body. The domain layer contains all routing logic and does not import FastAPI, LiteLLM, or
Pydantic. Research decisions R1–R20 are in [research.md](./research.md).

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

- Async end to end.
- Per-attempt provider timeout (default 30 s), with total time ≤ timeout × (retries + 1).
- No outbound network calls in tests.
- No secrets in code, config, logs, or responses.

**Scale/Scope**:

- About 5–20 registered models and about 1–50 API clients.
- One process. It is stateless, so it can scale horizontally later.
- The registry is small, so a linear scan of models per request is fine.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design (see below).*

| # | Principle | How the plan complies | Status |
|---|-----------|----------------------|--------|
| I | Policy-driven, provider-agnostic routing | Routing uses only declared signals (classification, capabilities, availability, policy, priority, cost); the domain has no provider SDK imports; registry and rules come from YAML; ordering is fully deterministic (sorted registry, total-order ranking key); each decision records candidates, exclusions, and the deciding factor (R5–R7). | ✅ |
| II | Security & tenant isolation | Bearer API key checked by hashed, constant-time lookup before anything else (R9); authorization is step 1 of eligibility, so forbidden models can't be selected and are never named or counted in client output; an explicitly requested forbidden model returns the same 404 as an unknown model (R8); 422 is evaluated over authorized models only (R6); no fallback to other models; credentials referenced only by env var name, and literals that look like secrets are rejected (R10); LiteLLM debug logging and callbacks are turned off (R13); `routing_decision` records contain no content or keys. | ✅ |
| III | Build on LiteLLM | LiteLLM handles provider adapters, request translation, and response normalization. Its Router is not used, because it would replace our deterministic routing (R1). Retries are owned by the application layer, a justified exception (R2; see Complexity Tracking). | ✅ (1 justified deviation) |
| IV | Resilience & graceful degradation | Explicit per-attempt timeout; at most 2 retries, transient errors only; async end to end; startup succeeds when credentials are missing (those models are just unavailable); typed errors in OpenAI format with no internal details (R12); `/health` reports `degraded`. | ✅ |
| V | Observability & cost transparency | MVP scope (spec FR-007.5): structured JSON logs; a request ID on every entry and response; one `routing_decision` record per request with model, reason, total and provider latency, provider execution status, usage, and estimated cost (R14). Prometheus metrics and Langfuse tracing are deferred under the **phased-adoption clause of constitution v1.1.0** (approved 2026-12-31). All four clause conditions are met: structured logs with request IDs; one routing record per request with the required fields; a record designed for later metrics and tracing (NFR-014); and a "Gateway metrics & tracing" spec required before production (tracked follow-up). | ✅ (phased adoption, v1.1.0) |
| VI | Test-backed quality with mocked providers | Unit tests for every classification, exclusion step, and tie-break; integration tests for every FR-009.2 status; contract tests including the in-process OpenAI SDK compatibility test; a labeled 80-request evaluation dataset with a frozen holdout for SC-004/SC-005 (R19); tests never use real providers, paid APIs, or the network (R11, R18). | ✅ |
| VII | Simplicity & modular architecture | Four layers with one-way dependencies (api → application → domain ← infrastructure); domain logic depends on ports, and dependencies are wired in one composition root; no extra services; new dependencies limited to the stack (R17). | ✅ |
| Stack | Technology constraints | Python, FastAPI, Pydantic, LiteLLM, uv with a committed lockfile, pytest, Docker image. The constitution's PostgreSQL/SQLAlchemy rule ("persistent state") does not apply, because the MVP has no persistent state (only read-only config); this is recorded in Complexity Tracking. | ✅ |
| Workflow | Spec-driven gates | Spec clarified; this plan has a Constitution Check; ruff, mypy, pytest, and secret-free diffs are merge gates. | ✅ |

**Gate result (pre-research)**: PASS (evaluated against constitution v1.1.0). The Principle III
and stack deviations are justified below. The Principle V deferral is no longer a deviation: it
is allowed by the phased-adoption clause ratified on 2026-12-31.

**Post-design re-check (after Phase 1, revised 2026-12-31 after the checklist conflict
resolution and constitution v1.1.0)**: PASS. The data model, contracts, and quickstart keep:
- the layer boundaries;
- the security rules: hash-only keys, credential references by name only, authorization at
  step 1, identical 404s, a 422 evaluated over authorized models only, and restricted models
  never counted in client output;
- determinism: the registry is sorted by id, the ranking is a total order, and the configuration
  order doesn't matter;
- the constitution's fail-fast rule: invalid configuration and missing **required** credentials
  stop startup.

No new violations were introduced.

## Architecture

### Layers and dependency rule

```text
            ┌──────────────────────────────────────────────┐
 HTTP  ───▶ │ api  (FastAPI routers, auth, schemas, errors)│
            └───────────────┬──────────────────────────────┘
                            │ calls
            ┌───────────────▼──────────────────────────────┐
            │ application (ChatCompletionService,          │
            │   RetryPolicy, RoutingRecord assembly)       │
            └───────┬──────────────────────────┬───────────┘
                    │ uses                     │ via ports (Protocols)
            ┌───────▼──────────────┐   ┌───────▼───────────────────────────┐
            │ domain (pure Python) │◀──│ infrastructure (LiteLLM executor, │
            │ classifier, router,  │   │ mock executor, YAML/env config,   │
            │ eligibility, ranking,│   │ key store, JSON logging)          │
            │ explanation, ports   │   └───────────────────────────────────┘
            └──────────────────────┘
```

- `domain` imports only the standard library.
- `application` imports `domain`.
- `infrastructure` imports `domain`, Pydantic, LiteLLM, and PyYAML.
- `api` imports `application`, `domain` types, and FastAPI and Pydantic. It reaches
  infrastructure only through the composition root.
- These rules are enforced by a unit test that checks the imports of each layer's modules
  (`tests/unit/test_layering.py`).

### Module responsibilities

| Module | Responsibility |
|--------|----------------|
| `domain/types.py` | Enums and frozen dataclasses (data-model §1–2). |
| `domain/registry.py` | `ModelRegistry`, sorted by id when loaded and never changed afterwards (it may be empty); `available_count()` and `authorized_for(policies)`. |
| `domain/tokens.py` | `TokenEstimator` protocol and the default heuristic (R4). |
| `domain/classification.py` | `RuleBasedClassifier`: precedence rules, returns `ClassificationResult` (R5). |
| `domain/capabilities.py` | `resolve_required_capabilities()` (R6). |
| `domain/eligibility.py` | Ordered filters returning `CandidateEvaluation`s (R7). |
| `domain/ranking.py` | Total-order ranking key and deciding-factor detection (R7). |
| `domain/explanation.py` | Deterministic reason-string builder (data-model §2.8). |
| `domain/router.py` | `RoutingEngine.route(request, client, rules) -> RoutingDecision`: runs the 9-step workflow and raises domain errors. |
| `domain/errors.py` | `NoAvailableModelsError`, `ModelNotFoundError`, `NoAuthorizedModelsError`, `UnsupportedCapabilityError`, `NoEligibleModelError`, `ProviderError`. |
| `domain/ports.py` | `ModelExecutor` protocol (`async execute(model, request) -> ExecutionResult`), `Clock`. |
| `application/chat_service.py` | `ChatCompletionService.complete()`: builds `RoutingRequest`, routes, executes with retry, computes cost, assembles `RoutingRecord`, emits a log event. |
| `application/retry.py` | `RetryPolicy`: transient-only retry, counts attempts, enforces the time bound (R2). |
| `application/records.py` | `RoutingRecord` assembly and redaction-safe serialization. |
| `infrastructure/config/settings.py` | `Settings` (pydantic-settings, `INTELLIROUTE_` prefix). |
| `infrastructure/config/schemas.py` | Pydantic schemas for the models, routing, and clients files (contracts/configuration.md). |
| `infrastructure/config/loader.py` | Loads and validates all files together; builds `ModelRegistry`, `RoutingRules`, `ApiClient`s; resolves credentials per provider policy (fails startup for `required`, marks models unavailable for `optional`) (R10). |
| `infrastructure/security/key_store.py` | `ApiKeyStore.authenticate(raw_key) -> ClientContext or None` (R9). |
| `infrastructure/llm/litellm_executor.py` | Calls `litellm.acompletion`, normalizes responses, maps exceptions (R12), hardens LiteLLM settings (R13). |
| `infrastructure/llm/mock_executor.py` | Deterministic mock behaviors (R11). |
| `infrastructure/llm/composite_executor.py` | Sends each request to the mock or LiteLLM executor by provider. |
| `infrastructure/logging.py` | JSON formatter, request-ID context variable and filter, logger setup. |
| `api/app.py` | `create_app(settings=None)` factory and lifespan; the composition root that wires everything into `app.state`. |
| `api/dependencies.py` | FastAPI dependencies: `get_service`, `require_client` (auth). |
| `api/middleware.py` | Request-ID generation, timing, `X-IntelliRoute-Request-Id` on every response. |
| `api/schemas/` | `chat.py`, `models.py`, `errors.py`, `health.py` (data-model §4). |
| `api/errors.py` | Exception handlers that map domain and application errors to `ErrorResponse` and status codes. |
| `api/routes/` | `chat.py`, `models.py`, `health.py`. |
| `main.py` | `app = create_app()` for Uvicorn. |

## Routing workflow

```text
POST /v1/chat/completions
 1. middleware: request_id = new id; start timer
 2. require_client: Bearer → sha256 → constant-time lookup → ClientContext | 401 (auth_rejected log)
 3. Pydantic validation → 400 invalid_request_error (param = field path)
 4. application: RoutingRequest.from_api(req)                        [no content leaves this step except user_texts for keywords]
 5. domain.RoutingEngine.route():
    a. classify (FR-004.2 inputs only; precedence rules)              → ClassificationResult
    b. resolve required capabilities (FR-005.1)                       → set[Capability]
    c. step 0: registry.available_count() == 0                       → NoAvailableModelsError (503 no_available_models)
    d. step 1: authorized = registry.authorized_for(client.policies)
         explicit: model unknown or not in authorized                → ModelNotFoundError (404, identical bodies)
         auto: authorized empty                                       → NoAuthorizedModelsError (403 no_eligible_model)
    e. step 2: keep authorized models having all required caps;
         none                                                         → UnsupportedCapabilityError (422)
    f. steps 3–5: availability → classification priority (auto only) → context window
         none                                                         → NoEligibleModelError (503 no_eligible_model)
    g. rank (-priority, est_cost, model_id); detect deciding factor
    h. build explanation (authorized counts only)                     → RoutingDecision
 6. application: RetryPolicy.run(executor.execute(selected, request))
       transient → retry same model (≤ retry_count); permanent → stop
       → ExecutionResult | ProviderError (504 if last was timeout, else 502)
 7. compute cost from usage × registry prices (if usage present)
 8. assemble RoutingRecord (incl. provider_execution_status, provider_status_code,
    operator-only policy_restricted_count); log event "routing_decision" (always)
 9. api: ChatCompletionResponse (+ intelliroute) and X-IntelliRoute-* headers; or ErrorResponse
```

## Error handling strategy

- **Domain errors are typed exceptions.** The api layer has one exception handler per type, each
  producing an `ErrorResponse` with the mapping below. Stack traces are never returned. Anything
  unexpected becomes `500 internal_error`, and the exception class is logged with the request ID
  but no exception message.
- **Provider error messages are never passed to the client.** The client gets a generic message
  plus the request ID. The log gets `error_class` and `status_code` only.
- **Configuration errors stop startup.** `create_app` raises during the lifespan, Uvicorn exits
  non-zero, and the error names the file, entry, and field path, without values. This includes
  missing credentials for a provider declared `required`. Missing *optional* credentials don't
  stop startup; they only mark models unavailable (spec FR-010.4).

The authoritative mapping is spec FR-009.2:

| Condition | HTTP | `error.code` |
|-----------|------|--------------|
| Missing, unknown, or disabled key | 401 | `invalid_api_key` (type `authentication_error`) |
| Schema or validation failure, `stream=true`, `n>1`, no user text | 400 | `invalid_request` (type `invalid_request_error`) |
| Explicit model unknown or not authorized (identical bodies) | 404 | `model_not_found` |
| No authorized, configured model supports the required capabilities (step 2) | 422 | `unsupported_capability` |
| Automatic routing, caller authorized for no models (step 1) | 403 | `no_eligible_model` |
| Authorized models support the required capabilities, but none is currently eligible: unavailable, not configured for the classification, or context window too small (steps 3–5) | 503 | `no_eligible_model` |
| No models configured, or none available (step 0) | 503 | `no_available_models` |
| Final attempt timed out | 504 | `provider_timeout` |
| Provider failure, persistent provider rate limit, or malformed response | 502 | `provider_error` |
| Unexpected exception | 500 | `internal_error` |

## Security design

- **Authentication**: `Authorization: Bearer <key>`. SHA-256 hashes are compared against every
  configured hash with `hmac.compare_digest`, so timing doesn't reveal a match. Disabled clients
  are rejected. There is no fallback to anonymous access. Every route except `/health` requires
  authentication.
- **Authorization**: `ClientContext.policies` must intersect `ModelDefinition.allowed_policies`.
  This is step 1 of eligibility, and it runs before the capability, availability, classification,
  and context checks. `/v1/models` is filtered the same way.
- **Secrets**: provider keys come only from the environment variables named in config. `.env`,
  `clients.yaml`, and `clients.local.yaml` are git-ignored; only `*.example` files are committed.
  The config schema forbids literal credential fields and rejects values that look like secrets.
- **Leak prevention**: the gateway never logs message content. LiteLLM debug output, telemetry,
  and callbacks are turned off. Routing records and error bodies are built from allowlisted fields
  only. A test asserts that no prompt marker string appears in captured logs or error bodies.
- **Information disclosure**: restricted models are never named **or counted** in client-facing
  explanations, errors, or the model list. The count appears only in the operator log. An
  explicitly requested restricted model gets the same 404 as an unknown one. A 422 is evaluated
  over authorized models only. `/health` exposes no model ids. `api_key_env`, `api_base`, and
  `provider_model` are never serialized.

## Testing strategy

| Level | Location | What it covers |
|-------|----------|----------------|
| Unit | `tests/unit/domain/` | Classifier: each rule, precedence, user-only keyword scope, word boundaries, threshold boundaries (±1 token or turn). Capability resolver. Each eligibility step and the outcome when it leaves no candidates (503 `no_available_models`, 404, 403, 422, 503 `no_eligible_model`). Ranking: priority, cost tie-break, id tie-break, single candidate. Explanation text, including that restricted models are never named or counted. Determinism over 1,000 repetitions, with the configuration order reversed (SC-003). |
| Unit | `tests/unit/application/` | RetryPolicy: transient vs permanent, attempt counts for 0–2 retries, final timeout → timeout status. Cost computation. RoutingRecord field completeness (including provider execution status) and redaction. |
| Unit | `tests/unit/infrastructure/` | Config validation: one test per rejection rule in contracts/configuration.md. Credential resolution matrix: required/optional/mock × set/unset × enabled/disabled. Empty `models: []` accepted. Key store: match, miss, disabled, duplicates rejected. LiteLLM exception mapping table (R12). |
| Unit | `tests/unit/test_layering.py` | Import-boundary enforcement (Principle VII). |
| Integration | `tests/integration/` | `httpx.AsyncClient(transport=ASGITransport(app))` with `models.mock.yaml`: user-story acceptance scenarios US1–US6; every FR-009.2 status and code, including an empty-registry app and an all-unavailable app (503 `no_available_models`); byte-identical 404s for unknown and restricted models; headers and body metadata; exactly one `routing_decision` log per authenticated request; no content in logs; `/v1/models` policy filtering; `/health`. |
| Integration | `tests/integration/test_litellm_adapter.py` | The real `LiteLLMExecutor` with `mock_response=`: request translation and response normalization, no network. |
| Contract | `tests/contract/` | Responses validated against the schemas in `contracts/openapi.yaml`. **SDK compatibility (SC-001a)**: the official `openai` Python SDK, with `http_client=httpx.AsyncClient(transport=ASGITransport(app))`, runs `chat.completions.create(model="auto")` and `models.list()`, and gets the SDK's standard exception class for each documented error status. |
| Evaluation | `tests/eval/` + `tests/fixtures/classification_eval.yaml` | 80-request labeled dataset with a dev/holdout split (R19). Holdout overall accuracy ≥ 90% and per-class recall ≥ 80% (SC-004). 0 ineligible selections across 3 policy profiles (SC-005). The frozen holdout is protected by a SHA-256 manifest. |
| Perf (opt-in) | `tests/perf/bench_overhead.py` (marker `perf`) | The R20 methodology: 1 Uvicorn worker, 20 mock models, 50 concurrent clients, 500 warm-up + 10,000 measured requests, 3 runs; median-run p95 of `latency_ms − provider_latency_ms` ≤ 50 ms on the reference hardware (SC-009). |

An autouse fixture blocks non-loopback sockets and clears provider credential environment
variables (R18). This applies to every test, including the SDK compatibility test, which stays
in-process. Async tests use pytest-asyncio in auto mode. The default `uv run pytest` excludes
`perf` and needs no credentials or paid providers (SC-010).

## Dependency management

- **uv** with `pyproject.toml` and a committed `uv.lock`. `requires-python = ">=3.11"`.
- **Runtime**: `fastapi`, `uvicorn[standard]`, `pydantic>=2`, `pydantic-settings`, `litellm`,
  `pyyaml`.
- **Dev group**: `pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`, `types-PyYAML`, `openai`
  (the reference client for the in-process compatibility test only; it never calls OpenAI).
- Version bounds use compatible lower bounds, with an upper bound only on LiteLLM's minor version
  because it changes quickly. Reproducibility comes from the lockfile.
- **Docker**: multi-stage build. The builder stage runs `uv sync --frozen --no-dev`; the runtime
  stage is `python:3.11-slim` running as a non-root user, with `config/` mounted read-only.

## Implementation dependencies (build order)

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
7. **Logging infrastructure**. Depends on 1. Needed by 6 and 8.
8. **API layer**: schemas, middleware, auth dependency, error handlers, routes, `create_app`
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
| App-owned retry (R2) | Exact attempt count, transient-only retries, time bound | Duplicates a small LiteLLM feature (justified) |
| Heuristic token estimation (R4) | Deterministic, no dependencies, provider-neutral | Estimates can be off by ±20–30%; covered by the output reserve and large context windows |
| Static config, applied on restart | Simple, validated as a whole, no partial states | No hot reload (future: dynamic configuration) |
| SHA-256 key hashes (R9) | A leaked config isn't usable; negligible latency | Not suitable for low-entropy secrets (keys are random by policy) |
| 404 for forbidden explicit models (R8) | No disclosure of which restricted models exist | Clients can't tell "forbidden" from "missing" (by design) |
| Logs-only routing records | No database needed (NFR-013) | No query or audit UI until PostgreSQL and Langfuse are added |
| `/v1/models` filtered by policy (R15) | Self-service discovery without an admin role | Operators need a policy granting all models to see the full registry |

## Project Structure

### Documentation (this feature)

```text
specs/001-multi-llm-gateway-mvp/
├── plan.md              # This file
├── research.md          # Phase 0 decisions R1–R20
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
pyproject.toml
uv.lock
Dockerfile
.env.example
config/
├── models.yaml              # real-provider registry (no secrets)
├── models.mock.yaml         # mock-only registry for local/dev/tests
├── routing.yaml
└── clients.example.yaml     # example hash for the local dev key only
src/intelliroute/
├── __init__.py
├── main.py
├── api/
│   ├── app.py               # create_app + lifespan (composition root)
│   ├── dependencies.py
│   ├── middleware.py
│   ├── errors.py
│   ├── routes/{chat.py, models.py, health.py}
│   └── schemas/{chat.py, models.py, errors.py, health.py}
├── application/
│   ├── chat_service.py
│   ├── retry.py
│   └── records.py
├── domain/
│   ├── types.py
│   ├── registry.py
│   ├── tokens.py
│   ├── classification.py
│   ├── capabilities.py
│   ├── eligibility.py
│   ├── ranking.py
│   ├── explanation.py
│   ├── router.py
│   ├── errors.py
│   └── ports.py
└── infrastructure/
    ├── logging.py
    ├── config/{settings.py, schemas.py, loader.py}
    ├── security/key_store.py
    └── llm/{litellm_executor.py, mock_executor.py, composite_executor.py}
tests/
├── conftest.py              # network guard, env isolation, app/client fixtures
├── fixtures/{models.test.yaml, models.empty.yaml, models.bench.yaml, routing.test.yaml,
│             clients.test.yaml, classification_eval.yaml, classification_eval.holdout.sha256}
├── unit/{domain/, application/, infrastructure/, test_layering.py}
├── integration/
├── contract/                # incl. OpenAI SDK compatibility test (in-process)
├── eval/                    # SC-004/SC-005 evaluation
└── perf/                    # SC-009 benchmark (marker: perf)
```

**Structure Decision**: a single project using the `src/` layout and one installable package,
`intelliroute`. Its layer subpackages match the constitution's layering rules (Principle VII).
Tests are split by level. No frontend or extra services.

## Complexity Tracking

| Violation / deviation | Why needed | Simpler / compliant alternative rejected because |
|-----------------------|------------|-----------------------------------------------|
| ~~Principle V: Prometheus metrics and Langfuse tracing not in the MVP~~ **Resolved, no longer a deviation** | Constitution v1.1.0 (ratified 2026-12-31) allows pre-production releases to defer metrics and tracing under four conditions, all met by spec FR-007.5. | N/A. **Remaining obligation**: a "Gateway metrics & tracing" feature spec must be created and completed before any production deployment that serves external traffic. Production observability is still required. |
| Principle III: retry implemented in the application layer instead of LiteLLM `num_retries` | FR-009.4 needs an exact attempt count, transient-only retries, and a total time bound (R2). | LiteLLM's internal retries don't report attempts, and they retry other error classes. |
| Constitution stack: PostgreSQL/SQLAlchemy for "persistent state (policies, tenants, model catalog)" | The MVP has no persistent state that it writes. The catalog, policies, and clients are read-only configuration, as the spec requires (FR-010) and the planning input directs ("do not introduce Redis or PostgreSQL"). | Adding a database would break NFR-013 (single application, no external database). This will be revisited with dynamic configuration and multi-tenant governance. |
