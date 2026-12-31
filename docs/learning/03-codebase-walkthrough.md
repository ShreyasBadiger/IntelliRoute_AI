# 03 — Codebase Walkthrough

A guided tour of every implemented module, in dependency order (inner → outer). Keep the code
open beside this guide. Architecture context is in [02](02-system-architecture.md); runtime flow
in [04](04-request-lifecycle.md). Status tags: ✅ implemented, 🟡 partial, 📋 planned.

---

## 1. `src/intelliroute/domain/` — the pure core ✅

The domain imports only the standard library. Everything here is deterministic and side-effect
free.

### 1.1 `types.py` — the vocabulary (T008, T084)

Every enum is a `StrEnum`, so values serialize directly to JSON and compare equal to their string
(`Provider.GROQ == "groq"`). Key enums:

| Enum | Values | Used for |
|------|--------|----------|
| `Classification` | `simple`, `moderate`, `complex_reasoning`, `structured_extraction` | Request buckets (FR-004.1) |
| `Capability` | `chat`, `structured_output`, `tool_calling`, `vision`, `advanced_reasoning`, `long_context` | Model abilities / request needs |
| `Provider` | `openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `vllm`, `mock` | Executor dispatch + credential binding |
| `BillingTier` | `free`, `paid` | Paid-model authorization (FR-010.5); never a routing input |
| `ExclusionReason` | `policy_restricted` … `context_window_exceeded` | **Declared in evaluation order** — the planned eligibility pipeline relies on this order |
| `ExecutionStatus` | `success` … `internal_error` | Final request outcome in the routing record |
| `ProviderErrorCategory` | `transient_timeout`, `transient`, `permanent` | Retry decisions (first two are "retryable") |
| `MockBehaviorKind` | `echo`, `fixed`, `timeout`, `connection_error`, `transient`, `rate_limited`, `error`, `transient_then_success`, `no_usage`, `malformed` | Deterministic test providers |

> **Why enums instead of strings?** mypy catches typos (`Capability.VISON` fails type-checking),
> and Pydantic rejects unknown values in YAML automatically.

### 1.2 `models.py` — configured entities (T009, T084)

* **`ModelDefinition`** — one routable model. Notable fields: `model_id` (public id), `provider`,
  `provider_model` (LiteLLM string), `capabilities: frozenset[Capability]`, `priorities:
  Mapping[Classification, int]`, `allowed_policies: frozenset[str]`, `available` +
  `availability_reason`, `billing`, `execution: ExecutionTarget` (infrastructure-only details,
  `repr=False`).
  * `__post_init__` enforces data-model §2.1: id pattern `^[a-z0-9][a-z0-9._-]{0,63}$`, `chat` in
    capabilities, positive context window, non-negative prices, priorities 0–1000, non-empty
    policies, positive timeout, `available` consistent with `availability_reason`, and zero prices
    for `billing=free` on non-mock providers.
  * It then **freezes** collections with `object.__setattr__` (needed because the dataclass is
    `frozen=True`) and wraps mappings in `MappingProxyType` so nobody can mutate a shared registry.
* **`MockBehavior` / `ExecutionTarget`** — mock settings and `api_key_env` / `api_base`.
* **`ApiClient`** — `client_id`, `key_sha256: bytes` (32 bytes, `repr=False`), `enabled`,
  `policies`. Doubles as the tenant id in the single-organization MVP.
* **`ClientContext(client_id, policies)`** — the *only* client data inner layers will see after
  authentication (📋 T056/T057). The hash never leaves the auth component.
* **`RoutingRules`** — thresholds (`moderate_min_tokens=300`, `complex_min_tokens=2000`,
  `long_context_min_tokens=32000`, turn thresholds 3/8, `default_output_reserve_tokens=1024`),
  keyword tuples, and `classification_capabilities`. Validates ordering and keyword hygiene.

**Practical example** — why freezing matters:

```python
model = registry.get("mock-general")
model.priorities[Classification.SIMPLE] = 999   # TypeError: 'mappingproxy' object does not support item assignment
```

Without this, one request could silently change routing for every later request.

### 1.3 `routing_types.py` — per-request entities (T010)

Data carriers for the planned router: `RoutingRequest` (only the request facts routing may see —
`user_texts` for keyword rules, counts, `has_tools`, `structured_output_requested`,
`max_output_tokens`; **never** the client `user` field), `ClassificationResult`,
`CandidateEvaluation`, `RoutingDecision`, `TokenUsage`, `AssistantMessage`, `ExecutionResult`
(`attempt_latency_ms` is the duration of *one* provider attempt).

🟡 These types exist and are type-checked, but nothing produces them yet (T033–T044, T051).

### 1.4 `errors.py` — typed failure outcomes (T011)

`RoutingError` subclasses map one-to-one to routing steps (FR-005.2):

| Exception | Step | Planned HTTP result |
|-----------|------|--------------------|
| `NoAvailableModelsError` | 0 | 503 `no_available_models` |
| `ModelNotFoundError(model_id)` | 1, explicit | 404 `model_not_found` |
| `NoAuthorizedModelsError` | 1, auto | 403 `no_eligible_model` |
| `UnsupportedCapabilityError(unsatisfied)` | 2 | 422 `unsupported_capability` |
| `NoEligibleModelError(excluded_counts)` | 3–5 | 503 `no_eligible_model` |

`ProviderError(category, error_class, status_code, retry_after_s)` carries **no provider message
text** — only the category, class name, HTTP status and `Retry-After`. Its `retryable` property is
`category is not PERMANENT`.

### 1.5 `registry.py` — `ModelRegistry` (T012)

```python
registry = ModelRegistry(models, policies)
registry.get("mock-general")            # O(1) dict lookup, or None
registry.available_count()              # O(n)
registry.authorized_for({"general"})    # O(n), returns models in model_id order
```

**Algorithm**: the constructor sorts models by `model_id` (O(n log n), once at startup) and builds
an id → model dict, rejecting duplicates. Because the order is fixed by id, *the order of entries
in YAML can never influence routing* (FR-005.4). `authorized_for` keeps models whose
`allowed_policies` intersect the caller's (set intersection is O(min(a, b)) per model).

Edge cases: an empty registry is valid (`/health` → `degraded`); unknown ids return `None` rather
than raising, so callers decide the HTTP semantics.

### 1.6 `ports.py` — boundaries to the outside world (T013)

* `ProviderRequest(messages, params, user)` — the **only** carrier of full prompt content.
  `messages`, `params` and `user` are `repr=False`, so `logger.info(f"{req}")` can't leak a prompt.
* `ModelExecutor` protocol — `async execute(model, request, timeout_s) -> ExecutionResult`.
* `Clock` protocol + `SystemClock` (`time.monotonic`, `asyncio.sleep`).

## 2. `src/intelliroute/infrastructure/` ✅

### 2.1 `config/settings.py` — `Settings` (T015)

`pydantic_settings.BaseSettings` with `env_prefix="INTELLIROUTE_"`, `.env` support, `frozen=True`.
Each field encodes a constraint from data-model §3.1 using `Field(gt=…, ge=…, le=…)`:

| Field | Default | Constraint |
|-------|---------|-----------|
| `clients_file` | **required** | — |
| `default_timeout_s` | 30.0 | > 0 |
| `retry_count` | 2 | 0–2 |
| `retry_backoff_base_s` | 0.5 | ≥ 0 |
| `total_deadline_s` | 60.0 | > 0 |
| `max_request_bytes` | 1 048 576 | > 0 |
| `max_messages` / `max_images` | 256 / 0 | ≥ 1 / ≥ 0 |
| `log_queue_capacity` | 10 000 | ≥ 1 |

Tests construct it with `Settings(_env_file=None, ...)` so a developer's `.env` never leaks into a
test run.

### 2.2 `logging.py` — structured, non-blocking logging (T016, research R14)

Components and responsibilities:

| Component | Runs on | Job |
|-----------|---------|-----|
| `log_event(logger, event, level, **fields)` | caller | Logs `event` with fields in `extra={"event_fields": …}` (avoids clashes with `LogRecord` attribute names) |
| `RequestContextFilter` | caller thread | Stamps `request_id` / `client_id` from `contextvars` **before** enqueueing |
| `NonBlockingQueueHandler` | caller thread | `prepare()` snapshots the record; `enqueue()` uses `put_nowait`; on `queue.Full` drops and counts |
| `DropReportingQueueListener` | background thread | Writes records via the real handler; emits `log_records_dropped` at most every 60 s and at stop |
| `JsonFormatter` | background thread | One JSON object per line: `timestamp`, `level`, `logger`, `event`, context, fields, `exception` |
| `configure_logging` / `stop_logging` | lifespan | Install exactly one root handler / flush, report drops, restore previous handlers |

Why stamp context in the caller thread? `contextvars` are per-task; the listener thread can't see
the request's context. Stamping before enqueueing is the only correct place.

### 2.3 `config/schemas.py` — configuration validation (T021, T084)

Key pieces:

* `_Strict` base: `extra="forbid"` (unknown keys — e.g. `api_key:` — are errors) and `frozen=True`.
* `ModelConfig._cross_field_rules` (order matters for stable error messages):
  1. `chat` required → 2. `api_key_env` for openai/anthropic/gemini/groq/openrouter →
  3. `api_base` for vllm, no userinfo/query → 4. `mock` block only for mock → 5. mock can't be
  `paid` → 6. non-mock `free` needs zero prices → 7. **provider prefix** check using
  `PROVIDER_MODEL_PREFIXES`.
* `ModelConfig.resolved_billing` — explicit value, else `free` for mock, `paid` otherwise.
* `ModelsFile`:
  * `_reject_secret_looking_values` (`mode="before"`) walks **every string** in the raw document
    with `_iter_strings` and calls `looks_like_secret`;
  * `_cross_entry_rules` — no `mock` under `providers`, unique ids, declared policies, required
    vLLM needs `api_key_env`, `free_only_policies ⊆ policies`, and no paid model on a free-only
    policy.
* `RoutingFile` (`thresholds`, `keywords`, `classification_capabilities` covering all four
  classifications), `ClientsFile` (unique ids and hashes, 64-hex hashes).
* `validate_document(model_cls, raw, source)` converts Pydantic errors to a single
  `ConfigurationError` using `include_input=False` — **the offending value is never printed**.
  `_format_location` turns `('models', 3, 'pricing', 'input_per_mtok')` into
  `models[3] (id 'x').pricing.input_per_mtok`.

**Algorithm — `looks_like_secret(value)`**

* Input: any string from the models file.
* Steps: (1) match `sk-…`/`sk-ant-…` (not preceded by an alphanumeric, so `task-runner` is safe)
  or `AIza…`; (2) for every run of ≥ 32 characters from `[A-Za-z0-9+=_-]`, flag it if it is pure
  hex, or contains a digit **and** upper **and** lower case letters.
* Output: `bool`. Complexity: O(len(value)).
* Edge cases: hyphenated model names and `openrouter/...:free` strings pass (`/`, `.`, `:` break
  runs); false positives fail *closed* (startup error naming the field, never the value).

### 2.4 `config/loader.py` — `load_configuration` (T023, T084)

```mermaid
flowchart TD
    A[read 3 YAML files<br/>_read_yaml + _load] -->|any error| E1[ConfigurationError<br/>all file errors joined]
    A --> B[check_client_policies]
    B -->|undeclared policy| E2[ConfigurationError]
    B --> C[_resolve_availability per model]
    C -->|required provider, key missing| E3[ConfigurationError<br/>names provider, model, VAR]
    C --> D[_to_definition / _to_rules / ApiClient]
    D --> F[ModelRegistry sorted]
    F --> G[log model_unavailable per model<br/>log config_loaded once]
    G --> H[LoadedConfig]
```

`_resolve_availability` decision table (FR-010.4): disabled → `disabled_in_config`; mock or no
`api_key_env` → `enabled`; variable set → `enabled`; otherwise `credentials_missing`, plus a
startup error if the provider is `required`. Only the **presence** of the key is checked; the
value is never read into the domain or logged. `_read_yaml` reports YAML syntax errors with
line/column only — the YAML snippet (which could contain a secret) is never echoed.

## 3. `src/intelliroute/api/` ✅/🟡

* `schemas/health.py::HealthResponse` (✅) and `schemas/errors.py::ErrorResponse` (✅ schema; 🟡
  not yet used by exception handlers, T063). `error_type_for(code)` encodes the rule
  "type = code, except `authentication_error` (401) and `invalid_request_error` (400/413)".
* `middleware.py::RequestContextMiddleware` (✅) — a **pure ASGI** middleware (not
  `BaseHTTPMiddleware`) so it can wrap `receive` to count body bytes and intercept
  `http.response.start` to finalize latency. Details in [04](04-request-lifecycle.md).
* `routes/health.py::health` (✅) — reads `request.app.state.registry`; `ok` if any model is
  available, else `degraded`; counts only.
* `app.py::create_app` (✅) — composition root (see [02](02-system-architecture.md) §2).
* `main.py` (✅) — `app = create_app()` for `uvicorn intelliroute.main:app`. Importing it reads
  `Settings()`, so `INTELLIROUTE_CLIENTS_FILE` must be set.

## 4. `config/` — shipped configuration ✅

| File | Purpose | Notable content |
|------|---------|-----------------|
| `models.yaml` | Real-provider example | `providers.openai.credentials: required` → fails without `OPENAI_API_KEY` (quickstart S15) |
| `models.mock.yaml` | Local dev, no keys | Standard mock ids (`mock-timeout`, `mock-flaky`…), `text-only` policy with `mock-text` |
| `models.free.yaml` | Free-tier dev (A1) | Groq/OpenRouter/Gemini + `mock-general`; `free_only_policies: [general]` |
| `routing.yaml` | Classification rules | Thresholds, keyword lists, `classification_capabilities` |
| `clients.example.yaml` | Template | All-zero placeholder hash; key generation instructions |

## 5. How to extend the system (recipes)

### Recipe A — add a new provider (e.g. "mistral")
1. Spec first: amend FR-003.3 and data-model §1 (this is how A1 added Groq/OpenRouter).
2. `domain/types.py`: add `Provider.MISTRAL = "mistral"`.
3. `config/schemas.py`: add it to `PROVIDER_MODEL_PREFIXES` (`test_prefix_table_covers_every_provider`
   fails until you do) and, if it's a hosted API, to `PROVIDERS_REQUIRING_API_KEY_ENV`.
4. Add YAML entries with `provider_model: mistral/<model>` and `api_key_env: MISTRAL_API_KEY`.
5. No routing code changes: the planned `CompositeExecutor` sends every non-mock provider to
   LiteLLM.

### Recipe B — add a new environment setting
1. Add the field with constraints to `Settings`; document it in data-model §3.1 and
   `contracts/configuration.md` §4; add it to `.env.example`.
2. Read it **only** in `create_app` and pass a plain value inward.
3. Add default + rejection tests to `tests/unit/infrastructure/test_settings.py`.

### Recipe C — add a configuration validation rule
1. Put single-entry rules in `ModelConfig._cross_field_rules` (append at the end to keep existing
   messages stable); cross-entry rules in `ModelsFile._cross_entry_rules`.
2. Write the message without the offending value.
3. Add one failing case in `test_config_schemas.py` using `_reject(cls, doc, *fragments)`.

## 6. Exercises

1. Read `ModelConfig._cross_field_rules` and explain why the prefix check is **last**. (Hint: the
   existing test `test_missing_api_key_env_is_rejected_for_hosted_providers` uses
   `provider: anthropic` with `openai/...`.)
2. Write a scratch test that builds a `ModelDefinition` with `billing=BillingTier.FREE`,
   `provider=Provider.GROQ` and a non-zero price. Predict the error, run it, then repeat with
   `Provider.MOCK`. Which spec clause explains the difference?
3. In `logging.py`, what happens if 20,000 records arrive while the listener thread is blocked by a
   slow terminal? Trace `enqueue`, `take_unreported_drops` and `_maybe_report`.
4. Implement (on a scratch branch) Recipe A for a fictional provider and confirm which tests force
   you to touch each file.
