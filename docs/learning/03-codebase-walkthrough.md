# 03 — Codebase Walkthrough

A guided tour of every implemented module, in dependency order (inner → outer). Keep the code
open beside this guide. Architecture context is in [02](02-system-architecture.md); runtime flow
and the routing algorithms (inputs, steps, edge cases) are in [04](04-request-lifecycle.md). This
guide covers code structure: functions, signatures, and implementation details. Status tags:
✅ implemented, 🟡 partial, 📋 planned.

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
| `ExclusionReason` | `policy_restricted` … `context_window_exceeded` | **Declared in evaluation order**: `eligibility.py` checks steps in this order, and `explanation.py` lists exclusion counts in this order |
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
  * `__post_init__` enforces data-model §2.1: id pattern `^[a-z0-9][a-z0-9._-]{0,63}$` and never
    the reserved `AUTO_MODEL_ID` (`"auto"`, spec FR-001.2), `chat` in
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
model.priorities[Classification.SIMPLE] = (
    999  # TypeError: 'mappingproxy' object does not support item assignment
)
```

Without this, one request could silently change routing for every later request.

### 1.3 `routing_types.py` — per-request entities (T010)

Data carriers for the router:

* `RoutingRequest`: only the request facts routing may see. That's `user_texts` (user-role text,
  for keyword rules only), `text_part_chars` (one character count per text part across **all**
  roles), `message_count`, `turn_count`, `image_count`, `has_tools`,
  `structured_output_requested`, and `max_output_tokens`. It **never** holds the client `user`
  field.
  * `all_text_chars` is a derived property (the sum of `text_part_chars`). The per-part tuple
    replaced a stored total in Phase 3, because FR-005.7 rounds ⌈chars/4⌉ *per part* and a total
    can't reproduce that (two 5-character parts are 2 + 2 = 4 tokens, but ⌈10/4⌉ = 3).
* `ClassificationResult`, `CandidateEvaluation` and `RoutingDecision` ✅ are produced by the
  router (§1.7–§1.13).
* `TokenUsage`, `AssistantMessage` and `ExecutionResult` 📋 will be produced by the executors
  (T050–T052). `ExecutionResult.attempt_latency_ms` is the duration of *one* provider attempt.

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
registry.get("mock-general")  # O(1) dict lookup, or None
registry.available_count()  # O(n)
registry.authorized_for({"general"})  # O(n), returns models in model_id order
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

### 1.7 `tokens.py` — token estimation (T033) ✅

* Constants `CHARS_PER_TOKEN = 4`, `MESSAGE_OVERHEAD_TOKENS = 4`, `IMAGE_TOKENS = 85`.
* `TokenEstimator` protocol (`estimate_input_tokens(request) -> int`) and the default
  `HeuristicTokenEstimator`. The ceiling is written `-(-chars // 4)`: integer-only, so there's
  no float rounding.
* `select_max_output_tokens(max_completion_tokens, max_tokens)`: the precedence helper that the
  API mapper (📋 T064) will use to fill `RoutingRequest.max_output_tokens`.
* `reserved_output_tokens(request, rules)`: the request's value, else
  `rules.default_output_reserve_tokens`.

### 1.8 `classification.py` — `RuleBasedClassifier` (T034) ✅

* `RuleBasedClassifier(estimator=None).classify(request, rules) -> ClassificationResult`. The
  estimator is injectable; tests pass a fixed one to force a token count.
* `_keyword_pattern(keyword)` (cached with `lru_cache`) compiles `\bword\s+word\b` with
  `re.IGNORECASE`. Each keyword is compiled once, and `\s+` lets a phrase span any whitespace.
* `_matched_keywords(...)` first runs a cheap substring **prefilter** on case-folded text
  (`_fold`, `_prefilter_needle`). It skips the regex only when the keyword's first word can't be
  present, so the regex still makes every final decision. Why this is provably safe is decision
  D20 in [05](05-technical-decisions.md).
* Every rule is evaluated, so `matched_rules` lists all that fired, grouped in precedence order.
  The strings are `response_format`, `keyword:<kw>`, `tokens>=<n>`, `turns>=<n>`, `tools`,
  `images`, or `("default",)` when nothing fired. Duplicates are removed with `dict.fromkeys`,
  which keeps the first occurrence in order.

### 1.9 `capabilities.py` — `resolve_required_capabilities` (T035) ✅

A 15-line pure function: `{chat}`, plus the configured mapping for the classification (looked up
with `.get`, so a missing key means "nothing extra"), plus `tool_calling`, `vision`, or
`long_context` when the request needs them. It returns a `frozenset`.

### 1.10 `eligibility.py` — `evaluate_candidates` (T041) ✅

```python
evaluation = evaluate_candidates(
    registry, client, requested_model, classification, required, input_tokens, reserved_output
)
evaluation.mode  # "auto" or "explicit"
evaluation.candidates  # tuple[CandidateEvaluation, ...]
evaluation.eligible  # the candidates with no exclusion
evaluation.considered_count, evaluation.excluded_counts, evaluation.policy_restricted_count
```

* Step 0 is checked first; then `requested_model == AUTO_MODEL_ID` selects `_evaluate_auto` or
  `_evaluate_explicit`.
* `_first_exclusion` runs steps 2–5 in order for one model and returns the first failing
  `ExclusionReason`, or `None`. A `check_priority` flag turns step 4 off for explicit requests.
* `_evaluation` builds the `CandidateEvaluation`. Only eligible candidates get an
  `estimated_cost_usd` (via `ranking.estimate_cost`); excluded ones get `None`.
* `_client_facing_counts` counts exclusions for steps 2–5 only, in `ExclusionReason` order, and
  leaves out zeros. `policy_restricted` is never in this mapping; it lives only in
  `policy_restricted_count`, which is operator-only.

### 1.11 `ranking.py` — `estimate_cost` and `rank` (T042) ✅

* `estimate_cost(model, input_tokens, reserved_output) -> Decimal` multiplies by the per-million
  prices and then calls `.scaleb(-6)`. That's an exact decimal shift (÷ 1,000,000) with no
  division rounding and no float.
* `rank(candidates) -> (CandidateEvaluation, DecidingFactor)` ignores non-eligible candidates,
  sorts by `(-priority, estimated_cost_usd, model_id)`, and compares the winner with the
  runner-up to name the deciding factor. It takes no `classification` argument, because each
  candidate's `priority` is already the priority for this request's classification (analysis
  finding L3).

### 1.12 `explanation.py` — `build_reason` (T043) ✅

`build_reason(classification, required_capabilities, considered_count, excluded_counts, selected,
deciding_factor) -> str`:

* `format_cost` quantizes to `COST_QUANTUM = Decimal("0.000001")` with `ROUND_HALF_EVEN` and
  formats with `format(value, "f")`. The `"f"` matters: `str(Decimal("0E-6"))` would print
  scientific notation instead of `0.000000`.
* `CLIENT_FACING_EXCLUSIONS` is every `ExclusionReason` except `policy_restricted`, in enum
  order.
* Explicit requests print `priority n/a`.

### 1.13 `router.py` — `RoutingEngine` (T044) ✅

```python
engine = RoutingEngine(registry)  # optional: RoutingEngine(registry, estimator)
decision = engine.route(routing_request, client_context, rules)  # RoutingDecision
```

It chains classify (T034) → capabilities (T035) → `evaluate_candidates` (T041) → `rank` (T042,
automatic mode only) → `build_reason` (T043). It holds no per-request state, so one instance is
safe to share across concurrent requests. Any `RoutingError` propagates to the caller, which will
be the application service in Phase 6 (📋 T061).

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
* `ModelConfig._not_reserved` (a `field_validator` on `id`) rejects the reserved id `auto` with
  "'auto' is reserved for automatic routing and cannot be a model id". Only the exact value is
  reserved; `auto-fast` is fine.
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

### Recipe D — tune classification (configuration only)
1. Edit thresholds or keyword lists in `config/routing.yaml` (lowercase, unique, non-empty
   keywords; `moderate < complex < long_context` token thresholds).
2. Check the effect on the **dev** split only:
   `uv run pytest tests/eval/test_classification_accuracy.py -s` prints the dev confusion matrix.
   Never tune against the holdout split (SC-004); once part (b) has frozen it, its hash check
   would fail anyway.
3. Re-run `tests/unit/domain/test_classification.py`. Its tests build their own `RoutingRules`,
   so they pin the *algorithm*, not your configuration.

### Recipe E — add a new routing signal (code change)
1. Spec first: add the signal to FR-004.2 (inputs) and FR-004.5 (rules), and the field to
   data-model §2.5 `RoutingRequest`.
2. Add the field to `RoutingRequest`; fill it in `api/mappers.py` (📋 T064) and in the test
   helper `tests/support/eval_dataset.py::routing_request`.
3. Add the rule in `RuleBasedClassifier.classify` within the right precedence group, with a
   stable `matched_rules` string.
4. Add one test per rule plus the mixed-signal pairs in `test_classification.py` (the `SIGNALS`
   table generates the pairs for you).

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
5. In `ranking.py`, replace `.scaleb(-6)` with `/ Decimal(1_000_000)` and run
   `tests/unit/domain/test_ranking.py`. The tests still pass. Explain why both are exact for
   these magnitudes, and when division could start rounding (hint: the `decimal` context
   precision is 28 digits). Then revert.
6. In `eligibility.py::_first_exclusion`, swap the capability and availability checks and run
   `test_eligibility.py`. Which test fails, and which spec rule (FR-005.2: "each excluded model
   records the reason for the first step that rejected it") did you break? Why does the 422
   behavior *not* change? (Hint: look at where `_evaluate_auto` raises
   `UnsupportedCapabilityError`.)
