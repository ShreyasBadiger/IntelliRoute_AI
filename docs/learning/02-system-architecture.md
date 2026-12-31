# 02 — System Architecture

This guide explains *how the system is structured and why*. File-level details are in
[03-codebase-walkthrough.md](03-codebase-walkthrough.md); step-by-step runtime flows are in
[04-request-lifecycle.md](04-request-lifecycle.md). Status tags: ✅ implemented, 🟡 partial,
📋 planned, 🔭 future (see [01](01-project-overview.md)).

---

## 1. Architectural style: layered, ports-and-adapters

IntelliRoute AI is a **single process, single deployable** (NFR-013) organized as four layers with
a strict, one-directional dependency rule (plan.md §Architecture, constitution Principle VII):

```mermaid
flowchart TB
    subgraph API["api ✅ (FastAPI, Pydantic)"]
        APP[app.py<br/>composition root]
        MW[middleware.py]
        RT[routes/]
        SC[schemas/]
        MAP[mappers.py 📋]
    end
    subgraph APPL["application 📋 (pure Python)"]
        SVC[chat_service.py 📋]
        RETRY[retry.py 📋]
        REC[records.py 📋]
    end
    subgraph DOM["domain ✅ (stdlib only)"]
        TYPES[types.py]
        MODELS[models.py]
        RTYPES[routing_types.py]
        REG[registry.py]
        PORTS[ports.py]
        ERR[errors.py]
        ROUTER[tokens / classification / capabilities /<br/>eligibility / ranking / explanation / router ✅]
    end
    subgraph INFRA["infrastructure ✅/📋 (Pydantic, PyYAML, LiteLLM)"]
        SET[config/settings.py ✅]
        SCH[config/schemas.py ✅]
        LOAD[config/loader.py ✅]
        LOG[logging.py ✅]
        LLM[llm/* executors 📋]
        KEY[security/key_store.py 📋]
    end

    API --> APPL
    API --> DOM
    APPL --> DOM
    INFRA --> DOM
    APP -. "wires (composition root only)" .-> INFRA
```

**The rule** (enforced by `tests/unit/test_layering.py`, which parses every module with `ast`):

| Layer | May import | Must never import |
|-------|-----------|-------------------|
| `domain` | stdlib, `intelliroute.domain` | anything else — no FastAPI, Pydantic, LiteLLM, YAML |
| `application` | stdlib, `domain`, `application` | `api`, `infrastructure`, FastAPI, Starlette, Pydantic, pydantic-settings, LiteLLM |
| `infrastructure` | `domain`, Pydantic, PyYAML, LiteLLM (only `infrastructure.llm`) | `api`, `application` |
| `api` | `application`, `domain`, FastAPI, Pydantic; infrastructure via the composition root | — |

Why this matters:

* **Routing correctness is testable without any I/O.** The router is pure functions over frozen
  dataclasses. The SC-003 test (`tests/unit/domain/test_router.py`) makes about 80,000 routing
  decisions (80 dataset requests × 1,001 runs) in about 11 seconds, roughly 0.14 ms each, with
  no network, no HTTP, and no mocks of the domain.
* **LiteLLM is swappable.** Only `infrastructure/llm/` may import it (NFR-006). If LiteLLM changed
  its API, only one module would change.
* **The API contract can evolve independently.** API schemas (Pydantic) are converted to domain
  objects in `api/mappers.py` (📋, research R3), so the domain never depends on wire formats.

### Ports and adapters in this codebase

A *port* is an interface the inner layers depend on; an *adapter* is an outer-layer
implementation. Python expresses ports with `typing.Protocol` (structural typing — no inheritance
needed):

| Port (`domain/ports.py`) | Adapter(s) | Status |
|--------------------------|-----------|--------|
| `ModelExecutor.execute(model, request, timeout_s) -> ExecutionResult` | `MockModelExecutor`, `LiteLLMExecutor`, `CompositeExecutor` | ✅ port / 📋 adapters (T050–T052) |
| `Clock.monotonic()`, `Clock.sleep()` | `SystemClock` (✅), fake clocks in tests | ✅ |
| `FinalizableRecord.finalize(latency_ms)` (`api/middleware.py`) | `RoutingRecord` | ✅ port / 📋 adapter (T060) |

`Clock` is a good example of *why* ports exist: retry backoff and deadlines (📋 T053) need time.
Injecting a fake clock makes `sleep(1.0)` instant and deterministic in tests.

## 2. The composition root

`src/intelliroute/api/app.py::create_app(settings=None, *, log_handler=None)` is the **only** place
that:

1. Reads `Settings` (environment variables / `.env`).
2. Starts logging (`configure_logging` → `QueueListener.start()`).
3. Loads and validates configuration (`load_configuration(settings)`).
4. Stores the resulting objects on `app.state` (`registry`, `rules`, `clients`, `log_listener`).
5. Registers middleware with **plain values** (`max_request_bytes=int`, `clock=SystemClock()`).

Everything inside receives plain values or domain objects. This is the *dependency injection*
pattern without a DI framework: constructor parameters, wired once.

> **Why no DI container?** Principle VII (simplicity). With ~10 wired objects, explicit
> construction in one function is easier to read, debug and test than a container.

## 3. Configuration architecture ✅

```mermaid
flowchart LR
    ENV[".env / environment<br/>INTELLIROUTE_*"] --> S[Settings<br/>pydantic-settings]
    S -->|paths| L[load_configuration]
    Y1[models*.yaml] --> L
    Y2[routing.yaml] --> L
    Y3[clients*.yaml] --> L
    KEYS["Provider keys<br/>OPENAI_API_KEY, GROQ_API_KEY…"] -->|presence only| L
    L -->|validate_document| V[Pydantic schemas<br/>extra=forbid, frozen]
    V -->|map| D["Domain objects<br/>ModelRegistry, RoutingRules,<br/>tuple of ApiClient"]
    D --> ST[app.state]
```

Three sources, three purposes:

| Source | Contains | Secret? | Committed? |
|--------|----------|---------|------------|
| Environment (`Settings`) | Runtime knobs: timeouts, retries, limits, file paths, log level | No | `.env.example` only |
| YAML (`config/*.yaml`) | Models, prices, capabilities, policies, classification rules, client key **hashes** | Hashes are sensitive but not usable | Yes, except `clients*.yaml` (only the example) |
| Provider credential env vars | API keys named by each model's `api_key_env` | **Yes** | Never |

Design properties:

* **Validate everything at startup, all at once** (FR-010.2). `load_configuration` validates all
  three files and reports errors from each before failing — no partial loading.
* **Immutable after startup.** Domain objects are frozen dataclasses; `Settings` is `frozen=True`.
  Changing configuration means restarting (SC-008; hot reload is 🔭).
* **Availability is decided once.** A model is `available` only if enabled and (for non-mock
  providers with `api_key_env`) its variable is set. Required providers fail startup; optional ones
  degrade (FR-010.4). This is resolved in `loader.py::_resolve_availability`.

## 4. Runtime architecture

### Today ✅

```mermaid
flowchart LR
    U[uvicorn] --> MW[RequestContextMiddleware]
    MW -->|"GET /health"| H[routes/health.py]
    H --> REG[(app.state.registry)]
    MW -.->|"routing_decision<br/>(if a record exists)"| LOG
    MW -.->|request_rejected 413| LOG
    subgraph LOGGING[logging pipeline]
        LOG[root logger] --> QH[NonBlockingQueueHandler] --> Q[(bounded queue)] --> QL[DropReportingQueueListener thread] --> OUT[stderr JSON lines]
    end
```

### MVP target (routing ✅, the rest 📋)

```mermaid
flowchart LR
    MW[Middleware ✅] --> AUTH[require_client 📋] --> PARSE[model_validate_json 📋] --> MAP[mappers.to_domain 📋]
    MAP --> SVC[ChatCompletionService 📋]
    SVC --> ROUTER[RoutingEngine ✅<br/>classify → capabilities →<br/>eligibility → rank → explain]
    SVC --> RETRY[RetryPolicy 📋]
    RETRY --> EXEC[CompositeExecutor 📋]
    EXEC --> MOCK[MockModelExecutor 📋]
    EXEC --> LITE[LiteLLMExecutor 📋] --> PROV[(Providers)]
    SVC --> REC[RoutingRecord 📋] --> MW
```

The full flow is walked through in [04-request-lifecycle.md](04-request-lifecycle.md).

## 5. Data model at a glance

Canonical definitions: `specs/001-multi-llm-gateway-mvp/data-model.md`. Three groups:

| Group | Technology | Examples | Why this technology |
|-------|-----------|----------|---------------------|
| Domain entities | frozen `@dataclass` | `ModelDefinition`, `ApiClient`, `RoutingRules`, `RoutingRequest`, `RoutingDecision` | No framework dependency; immutable; cheap (research R3) |
| Configuration schemas | Pydantic v2, `extra="forbid"`, `frozen=True` | `ModelsFile`, `ModelConfig`, `RoutingFile`, `ClientsFile` | Rich validation and precise error locations for operators |
| API schemas | Pydantic v2 | `HealthResponse`, `ErrorResponse` ✅; `ChatCompletionRequest` 📋 | FastAPI integration, OpenAPI generation |

Domain entities **also** validate their own invariants in `__post_init__` (e.g. `ModelDefinition`
rejects priorities outside 0–1000). This is *defense in depth*: an invalid object cannot exist
even if built outside the loader (for example in a test).

## 6. Security architecture

| Concern | Mechanism | Status |
|---------|-----------|--------|
| No secrets in config | `extra="forbid"` rejects `api_key:` fields; `looks_like_secret()` rejects key-shaped strings | ✅ `schemas.py` |
| Credential ↔ vendor binding | `provider_model` must start with `PROVIDER_MODEL_PREFIXES[provider]` (FR-006.4) | ✅ `ModelConfig._cross_field_rules` |
| Key storage | Clients store only SHA-256 hex of keys; keys need ≥ 128 bits | ✅ schema/loader; 📋 verification (T056, `hmac.compare_digest`) |
| Body-size DoS | 413 before reading/parsing the body (FR-001.8) | ✅ `RequestContextMiddleware` |
| Auth before parsing | Chat route reads the body only after `require_client` (research R21) | 📋 T064 |
| Authorization before selection | Eligibility step 1 (constitution Principle II); explicit requests for unknown and unauthorized models raise the same `ModelNotFoundError` | ✅ `domain/eligibility.py` (T041); 📋 enforced over HTTP once auth exists (T056, T064) |
| Reserved routing keyword | No model may use the id `auto`, so `"model": "auto"` can never be mistaken for a real model | ✅ `ModelConfig._not_reserved`, `ModelDefinition.__post_init__` |
| No paid model for free-only clients | Startup check: paid model can't allow a free-only policy | ✅ `ModelsFile._cross_entry_rules` |
| No secrets in logs | Errors built without input values (`validate_document(... include_input=False)`); `ProviderRequest` hides `messages`/`user` from `repr` | ✅ |
| Tests never reach the network | `_network_guard` fixture blocks non-loopback connects | ✅ `tests/conftest.py` |

## 7. Production engineering considerations

### Scalability
* **Stateless request path.** All routing inputs are the request + immutable startup config, so
  you scale horizontally by running more processes/containers behind a load balancer. No sticky
  sessions are needed.
* **CPU cost is small by design.** The router is O(n) in the number of configured models (n is
  tens), with heuristic token estimation (no tokenizer). Measured in the SC-003 test: about
  0.14 ms per routing decision on a development machine, most of it keyword regex matching over
  long prompts. SC-009 budgets ≤ 50 ms p95 overhead at 50 concurrent clients on one worker.
* **Limits**: no shared state means no global rate limiting or quotas (🔭, needs Redis). Provider
  rate limits are only handled reactively (429 + `Retry-After`).

### Reliability
* Fail-fast startup for invalid config; degraded-but-running for optional missing credentials
  (`/health` → `degraded` when zero models are available).
* Bounded retries on the *same* model only, with a total deadline (📋 T053). No fallback to a
  different model (🔭) — a deliberate choice for determinism and policy safety.
* Logging can never block or crash a request: bounded queue, drop-and-count on overflow.

### Observability
* ✅ JSON logs with `request_id` / `client_id` stamped from `contextvars`; `x-intelliroute-request-id`
  on every response; `config_loaded`, `model_unavailable`, `request_rejected`, `startup_failed`,
  `log_records_dropped` events.
* 📋 `routing_decision` record with latency breakdown (`latency_ms`, `provider_latency_ms`,
  `overhead_ms`).
* 🔭 Prometheus metrics, Langfuse traces, Grafana dashboards — feature 002, required before external
  production traffic (constitution v1.1.0 phased adoption).

### Cost optimization
* Ranking (✅ `domain/ranking.py`) prefers the highest-priority model, then the **cheaper** one on
  ties (FR-005.3). The estimated cost is `(input tokens × input price + reserved output × output
  price) / 1,000,000` in exact `Decimal` arithmetic (prices are USD per million tokens, FR-005.7),
  and the routing reason shows it to six decimal places.
* Operators steer cost through configuration (priorities, policies, `billing`), not code
  (FR-010.6).
* `config/models.free.yaml` + `free_only_policies` let you develop entirely on free tiers without
  any risk of reaching a paid model.

### Security in production
* Mount `clients.yaml` as a secret; keep provider keys in a secret store; run as non-root in the
  container (📋 T077). Free tiers are for non-confidential data only.

## 8. Exercises

1. Draw the dependency graph of `src/intelliroute` from memory, then run
   `uv run pytest tests/unit/test_layering.py -q` and read `check_module()` to confirm each rule.
2. Add `import fastapi` to `src/intelliroute/domain/registry.py` (locally, don't commit), run the
   layering test, read the failure, revert. Explain *which* rule fired and *why* that rule exists.
3. Explain, in three sentences, why `create_app` takes an optional `log_handler`. (Hint: look at
   `tests/conftest.py::LogCapture`.)
4. Design question: where would you add a per-client monthly token budget? Which layer owns the
   rule, which layer owns the storage, and why does it require Redis/PostgreSQL (🔭)?
5. Open `domain/router.py` and list its imports. `RoutingEngine` holds the `ModelRegistry` but
   takes `RoutingRules` and `ClientContext` on every `route()` call (the T044 signature). What
   does that make easy to test? (Hint: look at how `tests/unit/domain/test_classification.py`
   swaps thresholds with `dataclasses.replace`.)
