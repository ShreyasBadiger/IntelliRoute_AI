# 03 — Codebase Walkthrough

A guided tour of every module, in dependency order (inner → outer). Keep the code
open beside this guide. Architecture context is in [02](02-system-architecture.md); runtime flow
and the routing algorithms (inputs, steps, edge cases) are in [04](04-request-lifecycle.md). This
guide covers code structure: functions, signatures, and implementation details. Every module
below is implemented (✅); the only planned work left is Phase 7 polish.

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
* **`ClientContext(client_id, policies)`** — the *only* client data inner layers see after
  authentication (`ApiKeyStore.authenticate`, T056). The hash never leaves the auth component.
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
* `TokenUsage`, `AssistantMessage` and `ExecutionResult` ✅ are produced by the executors
  (T050–T052). `ExecutionResult.attempt_latency_ms` is the duration of *one* provider attempt;
  `provider_response_id` is the provider's own response id, when it sent one.

### 1.4 `errors.py` — typed failure outcomes (T011)

`RoutingError` subclasses map one-to-one to routing steps (FR-005.2). `api/errors.py` turns them
into HTTP responses (§4.4):

| Exception | Step | HTTP result |
|-----------|------|-------------|
| `NoAvailableModelsError` | 0 | 503 `no_available_models` |
| `ModelNotFoundError(model_id)` | 1, explicit | 404 `model_not_found` |
| `NoAuthorizedModelsError` | 1, auto | 403 `no_eligible_model` |
| `UnsupportedCapabilityError(unsatisfied)` | 2 | 422 `unsupported_capability` |
| `NoEligibleModelError(excluded_counts)` | 3–5 | 503 `no_eligible_model` |

`ProviderError(category, error_class, status_code, retry_after_s)` carries **no provider message
text** — only the category, class name, HTTP status and `Retry-After`. Its `retryable` property is
`category is not PERMANENT`. `MALFORMED_RESPONSE_ERROR_CLASS` marks a response with no choices or
no message; the retry policy reports it as `malformed_response`.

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

### 1.7 `tokens.py` — token estimation and message counting (T033, T050) ✅

* Constants `CHARS_PER_TOKEN = 4`, `MESSAGE_OVERHEAD_TOKENS = 4`, `IMAGE_TOKENS = 85`,
  `USER_ROLE = "user"`.
* `count_message_parts(messages) -> MessageParts` is the **single** function that walks
  OpenAI-shaped message dicts (analysis finding L1). It returns `text_part_chars` (one count per
  text part, all roles), `user_texts`, `message_count`, `turn_count` (user messages) and
  `image_count`. String content counts as one text part; `None` content (an assistant message
  with only `tool_calls`) counts as none. Three callers reuse it, so they can never disagree:
  the API mapper (`api/mappers.py`), the mock executor's usage calculation, and the test helper
  `tests/support/eval_dataset.py::routing_request`.
* `text_parts(content)` returns one message's text parts in order (used by `echo` and by the
  "at least one user message with text" schema check).
* `estimate_tokens(text_part_chars, message_count, image_count)` is the FR-005.7 formula;
  `estimate_text_tokens(text)` is ⌈len/4⌉ for one string (the mock's `completion_tokens`).
* `TokenEstimator` protocol (`estimate_input_tokens(request) -> int`) and the default
  `HeuristicTokenEstimator`. The ceiling is written `-(-chars // 4)`: integer-only, so there's
  no float rounding.
* `select_max_output_tokens(max_completion_tokens, max_tokens)`: the precedence helper that the
  API mapper uses to fill `RoutingRequest.max_output_tokens`.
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
classification, required = engine.analyze(routing_request, rules)  # steps a–b only
```

It chains classify (T034) → capabilities (T035) → `evaluate_candidates` (T041) → `rank` (T042,
automatic mode only) → `build_reason` (T043). It holds no per-request state, so one instance is
safe to share across concurrent requests. Any `RoutingError` propagates to the caller, the
application service (§3.3). `analyze()` (added in Phase 6) runs only classification and
capability resolution and never raises a routing error; the service calls it after a routing
failure so the record still shows how the request was classified.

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

### 2.5 `llm/mock_executor.py` — `MockModelExecutor` (T050) ✅

Implements `ModelExecutor` for `provider: mock`, with no credentials and no network. The
behavior comes from `model.execution.mock` (default `echo`):

| Behavior | Result |
|----------|--------|
| `echo` | The last user message's text parts joined with `"\n"` (`echo_content`), or `""` |
| `fixed` | `fixed_content` |
| `timeout` | Sleeps the full `timeout_s`, then `ProviderError(transient_timeout, "Timeout", 408)` |
| `connection_error`, `transient`, `rate_limited` | Retryable `ProviderError`s (`rate_limited` carries `retry_after_s`) |
| `error`, `malformed` | Permanent `ProviderError`s |
| `transient_then_success` | Fails once per request lifecycle, then succeeds |
| `no_usage` | Succeeds with `usage=None` |

* `latency_ms` is simulated with `asyncio.sleep`; if it exceeds `timeout_s`, the attempt times
  out instead (that's how `mock-slow` produces a 504).
* **Deterministic usage** (`_usage`): `prompt_tokens` = the FR-005.7 estimate over the
  `ProviderRequest` messages (via `count_message_parts`), `completion_tokens` = ⌈len(content)/4⌉,
  `total_tokens` = the sum. Example: `"Capital of France?"` (18 chars) → prompt ⌈18/4⌉ + 4 = 9,
  completion 5, total 14.
* **`transient_then_success` state** (research R11): `_failed_once` maps `id(request)` to a
  `weakref.ref` of that `ProviderRequest`. The first attempt stores it and fails; the retry finds
  the same object (`ref() is request`), deletes the entry and succeeds. Why this design:
  * no global counter, so independent and concurrent requests never affect each other;
  * the weak reference keeps nothing alive, and its callback removes the entry when the request
    is garbage-collected (so a crash between attempts can't leak);
  * checking `ref() is request` protects against `id()` reuse by a new object at the same
    address;
  * there's no `await` inside the check, so two coroutines can't interleave in it.

  The contract that makes it work: **one `ProviderRequest` per HTTP request, reused by every
  retry** (the mapper creates it, the service's closure reuses it).

### 2.6 `llm/litellm_executor.py` — `LiteLLMExecutor` (T051) ✅

* **Offline at import**: before `import litellm`, the module sets
  `LITELLM_LOCAL_MODEL_COST_MAP=True` and `LITELLM_OFFLINE_MODE=true` with `os.environ.setdefault`.
  Otherwise LiteLLM downloads its remote cost map on import, from native code the socket guard
  can't see (research R13; finding L5). `tests/conftest.py` sets the same flags first.
* `harden_litellm()` (called once at startup): `suppress_debug_info`, no telemetry, no
  success/failure callbacks, and LiteLLM's loggers routed to the gateway's JSON handler at
  `WARNING`, so prompts are never printed.
* `execute(model, request, timeout_s)`:
  1. reads the key named by `model.execution.api_key_env` **at call time**; if it's missing, a
     permanent `ProviderError("CredentialsMissing")` (never LiteLLM's own env lookup);
  2. builds kwargs from a deep copy of `request.params` and messages (`_plain`), so LiteLLM can't
     mutate the shared request; adds `user` if present;
  3. calls `litellm.acompletion(model=provider_model, api_key=…, api_base=…, timeout=timeout_s,
     num_retries=0, max_retries=0)`. `litellm.acompletion` is looked up per call, so tests can
     monkeypatch it;
  4. maps any exception with `map_exception`, and any response with `normalize_response`.
* `map_exception(exc)` is research R12 in one place. Exception classes first, in order
  (`Timeout` before `APIConnectionError`, because it subclasses it), then the HTTP status
  (408 → timeout; 429, 500, 502, 503, 504, 529 → transient); anything else is permanent.
  `Retry-After` is parsed (seconds or HTTP date, never negative) only for retryable errors. The
  result holds the class name, never the provider's message.
* `normalize_response(response, latency)` returns an `ExecutionResult`. It raises a permanent
  malformed-response error when there are no choices or no message; `tool_calls` pass through
  as plain dicts; missing usage becomes `None`.

### 2.7 `llm/composite_executor.py` — `CompositeExecutor` (T052) ✅

Dispatches on `model.provider` alone: `mock` → the mock executor, anything else → LiteLLM. No
provider-specific branches, so adding a provider is configuration only (NFR-014 check 4).

### 2.8 `security/key_store.py` — `ApiKeyStore` (T056) ✅

```python
store = ApiKeyStore(loaded.clients)
store.authenticate(raw_key)  # ClientContext | None
```

* `None` for every failure (missing, short, unknown, disabled), so callers can't tell them apart.
* Keys shorter than `MIN_KEY_LENGTH = 22` return `None` **before any hashing**.
* Otherwise the key is hashed once with SHA-256 and compared with **every** configured digest
  using `hmac.compare_digest`. The loop doesn't stop at the first match, so the work done doesn't
  reveal whether or where a key matched.
* The module imports `hashlib` and `hmac` as modules (not their functions) so tests can spy on
  them and prove "no hashing for short keys" and "three comparisons for three clients".

## 3. `src/intelliroute/application/` — orchestration ✅

Pure Python: imports only `domain` and its own modules (enforced by the layering test).

### 3.1 `retry.py` — `RetryPolicy` and `ExecutionOutcome` (T053)

```python
policy = RetryPolicy(retry_count=2, backoff_base_s=0.5, clock=clock)
outcome = await policy.run(call, deadline, attempt_timeout_s)  # call(timeout_s) -> ExecutionResult
outcome.result, outcome.error, outcome.attempts, outcome.provider_execution_status
outcome.provider_status_code, outcome.provider_phase_ms, outcome.status  # success/timeout/error
```

* Stores no deadline: the absolute `deadline` arrives with each `run` call.
* Each attempt gets `min(attempt_timeout_s, deadline − now)`, wrapped in `asyncio.wait_for` as a
  safety net in case an executor overruns.
* Permanent errors stop immediately; retryable ones wait `max(base × 2^n, retry_after_s)`, unless
  that wait would reach the deadline. The algorithm is in [04](04-request-lifecycle.md) §6.7.
* `ExecutionOutcome.status` maps the final failure to the client outcome: a timeout category (or
  no attempt at all) → `provider_timeout`, anything else → `provider_error`.

### 3.2 `records.py` — `RoutingRecord` and `usage_cost` (T060)

A mutable `@dataclass` that collects everything about one request, then serves three views:

| Method | Purpose |
|--------|---------|
| `minimal(request_id, client_id, status, requested_model="")` | For authenticated requests that fail before (or outside) the service: invalid JSON, limits, unexpected errors |
| `apply_classification(...)`, `apply_decision(decision)`, `apply_execution(outcome)` | Filled in as the request progresses |
| `finalize(latency_ms) -> dict` | Called by the middleware at `http.response.start`; sets `latency_ms` and `overhead_ms` and returns `to_log_dict()` |
| `to_log_dict()` | The operator view: always-present keys plus optional keys only when known; enums as strings, capabilities sorted |
| `to_client_metadata(latency_ms)` | The `intelliroute` body object; never `client_id`, `matched_rules`, `excluded_counts` or `policy_restricted_count` |
| `headers()` | `X-IntelliRoute-Model/-Provider/-Classification`, only for known values |

`usage_cost(model, usage)`: `None` without usage; `"0.000000"` for `billing: free`; otherwise
`(prompt × input price + completion × output price).scaleb(-6)`, formatted by the same
`format_cost` used in routing reasons (six decimals, `ROUND_HALF_EVEN`). Example: 1,000 prompt
and 500 completion tokens at $3.00/$15.00 per million → `"0.010500"`.

### 3.3 `outcomes.py` and `chat_service.py` — `ChatCompletionService` (T061)

```python
service = ChatCompletionService(engine, rules, executor, retry_policy)
outcome = await service.complete(routing_request, provider_request, client, request_id, deadline)
# ChatOutcome(result, record, selected), or raises ChatFailed(status, record, cause)
```

1. Starts a `RoutingRecord` for the request.
2. `engine.route(...)`. On a `RoutingError`: calls `engine.analyze(...)` to fill classification
   and capabilities, copies `excluded_counts` from a `NoEligibleModelError`, maps the error to an
   `ExecutionStatus` (`routing_status`), and raises `ChatFailed(status, record, cause=error)`.
3. Runs the retry policy with a closure that calls `executor.execute(selected, provider_request,
   timeout_s)`: always the **same model and the same request object**.
4. Applies the outcome to the record. A failure raises `ChatFailed(outcome.status, record,
   outcome.error)`; `cause` is `None` only when the deadline passed before any attempt.
5. On success sets usage and the usage-based cost, and returns `ChatOutcome`.

It never logs the routing record (the middleware does), and it doesn't catch unexpected
exceptions: they propagate to the middleware's 500 handling.

## 4. `src/intelliroute/api/` ✅

### 4.1 `middleware.py` — `RequestContextMiddleware` (T026, T063)

A **pure ASGI** middleware (not `BaseHTTPMiddleware`) so it can wrap `receive` to count body
bytes and intercept `http.response.start` to finalize latency. It also owns unexpected errors
(finding H1): an `except Exception` after the body-limit handler logs `request_failed` with only
`error_class` and `response_started`, sends a sanitized 500 if nothing has been sent yet
(replacing any record with a minimal `internal_error` record for authenticated callers), and
never re-raises. State keys shared with the API layer: `STATE_REQUEST_ID`, `STATE_T0`,
`STATE_ROUTING_RECORD`, `STATE_CLIENT`, `STATE_REQUESTED_MODEL`. Details in
[04](04-request-lifecycle.md) §3–§4.

### 4.2 `dependencies.py` — `require_client` (T057)

An **`async def`** FastAPI dependency (finding M3): a plain `def` dependency runs in a worker
thread with a *copy* of the context variables, so the `client_id` it set would be lost. It
matches the header with `re.fullmatch(r"bearer (\S+)", value, re.IGNORECASE)`: any letter case,
exactly one space, a non-empty key with no whitespace (finding L3). On failure it logs
`auth_rejected` (no client id) and raises `AuthenticationFailed`; on success it puts the
`ClientContext` on `request.state` and sets `client_id_var`.

### 4.3 `schemas/` — the wire formats (T058, T068)

* `chat.py::ChatCompletionRequest` (`extra="ignore"`): field rules from data-model §4, such as
  `temperature` 0–2, `n: Literal[1]`, `stream: Literal[False]`, `stop` with at most 4 entries,
  `user: str` (an int is rejected, not coerced). A field validator requires at least one user
  message with non-blank text. `ContentPart` is one model with a check rather than a tagged
  union, which keeps error locations simple (`messages.0.content`).
* `chat.py::ChatCompletionResponse` / `RoutingMetadata`: used for the OpenAPI document; the
  route returns plain dicts built from the record.
* `models.py::ModelList` / `ModelInfo.from_definition(model)`: public fields only; prices as
  strings (`format(Decimal, "f")`).
* `errors.py::ErrorResponse.build(code, message, request_id, param)` and `error_type_for(code)`
  ("type = code, except `authentication_error` for 401 and `invalid_request_error` for 400/413").

### 4.4 `errors.py` — exception handlers (T063)

* `describe_errors(errors)` turns the first Pydantic error into `(param, message)`. `param` is
  the dotted location without Pydantic's union tags (`str`, `list[...]`, …); malformed JSON and
  non-object bodies give `None`. The message uses only the field path and error type (our own
  `ValueError` text for custom checks), never the submitted value.
* `InvalidRequestError(message, param)` → 400, with `RequestLimitError`,
  `MessageLimitExceeded` (param `messages`) and `ImageLimitExceeded`
  (`messages.{i}.content.{j}`) as subclasses (finding L1). FastAPI's own
  `RequestValidationError` is mapped the same way instead of its default 422.
* `AuthenticationFailed` → 401 with one fixed message.
* `ChatFailed` → `chat_failure()` picks status, code and message **by cause type first**
  (data-model §2.13), because `no_eligible_model` is 403 for `NoAuthorizedModelsError` but 503
  for `NoEligibleModelError`. The record goes on `request.state`, and the record's headers are
  added.
* There is deliberately **no** `Exception` handler: Starlette would run it outside the
  middleware (see D25 in [05](05-technical-decisions.md)).

### 4.5 `mappers.py` — API → domain (T064)

`to_domain(chat, limits) -> (RoutingRequest, ProviderRequest)`:

1. checks `max_messages`, then counts image parts and raises at the first one over
   `max_images`;
2. dumps each message (`exclude_none`, but `content` is always present, even as `None`);
3. counts with `count_message_parts` (no counting loop of its own);
4. builds `RoutingRequest` (`structured_output_requested` for `json_object`/`json_schema`,
   `max_output_tokens` via `select_max_output_tokens`);
5. builds a **new** `ProviderRequest` with `params` limited to `FORWARDED_PARAMS` (never `stream`
   or `user`) and `user` in its own field.

### 4.6 `routes/` — the endpoints (T029, T064, T069)

* `health.py::health` — counts only, `ok` or `degraded`.
* `chat.py::create_chat_completion` — no Pydantic body parameter (so FastAPI never parses the
  body before authentication). It depends on `require_client`, then reads and validates the body,
  stores `requested_model` on the state, maps it, computes `deadline = t0 + total_deadline_s`,
  calls the service, and builds the response: `id` is the provider id or
  `"chatcmpl-" + request_id[4:]`, `created` is `int(time.time())`, and `intelliroute` comes
  from `to_client_metadata` with a provisional latency. `request_body_openapi()` publishes the
  request schema in the OpenAPI document, since no parameter declares it.
* `models.py::list_models` — `registry.authorized_for(client.policies)` in id order, plus a
  minimal success record.

### 4.7 `app.py` and `main.py`

`create_app` is the composition root ([02](02-system-architecture.md) §2). `main.py` is
`app = create_app()` for `uvicorn intelliroute.main:app`; importing it reads `Settings()`, so
`INTELLIROUTE_CLIENTS_FILE` must be set.

## 5. `config/` — shipped configuration ✅

| File | Purpose | Notable content |
|------|---------|-----------------|
| `models.yaml` | Real-provider example | `providers.openai.credentials: required` → fails without `OPENAI_API_KEY` (quickstart S15) |
| `models.mock.yaml` | Local dev, no keys | Standard mock ids (`mock-timeout`, `mock-flaky`…), `text-only` policy with `mock-text` |
| `models.free.yaml` | Free-tier dev (A1) | Groq/OpenRouter/Gemini + `mock-general`; `free_only_policies: [general]` |
| `routing.yaml` | Classification rules | Thresholds, keyword lists, `classification_capabilities` |
| `clients.example.yaml` | Template | All-zero placeholder hash; key generation instructions |

## 6. How to extend the system (recipes)

### Recipe A — add a new provider (e.g. "mistral")
1. Spec first: amend FR-003.3 and data-model §1 (this is how A1 added Groq/OpenRouter).
2. `domain/types.py`: add `Provider.MISTRAL = "mistral"`.
3. `config/schemas.py`: add it to `PROVIDER_MODEL_PREFIXES` (`test_prefix_table_covers_every_provider`
   fails until you do) and, if it's a hosted API, to `PROVIDERS_REQUIRING_API_KEY_ENV`.
4. Add YAML entries with `provider_model: mistral/<model>` and `api_key_env: MISTRAL_API_KEY`.
5. No routing or execution code changes: `CompositeExecutor` sends every non-mock provider to
   LiteLLM, and `test_mock_executor.py` checks the dispatch for every `Provider` value.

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
2. Add the field to `RoutingRequest`; fill it in `api/mappers.py::to_domain` and in the test
   helper `tests/support/eval_dataset.py::routing_request` (`test_mappers.py` checks the two
   agree over the evaluation dataset).
3. Add the rule in `RuleBasedClassifier.classify` within the right precedence group, with a
   stable `matched_rules` string.
4. Add one test per rule plus the mixed-signal pairs in `test_classification.py` (the `SIGNALS`
   table generates the pairs for you).

### Recipe F — forward a new OpenAI request parameter (e.g. `logprobs`)
1. Spec first: add it to FR-001.6, data-model §4 and `contracts/openapi.yaml`.
2. Add the validated field to `ChatCompletionRequest` (today unknown fields like `logprobs` are
   silently dropped by `extra="ignore"`).
3. Add its name to `FORWARDED_PARAMS` in `api/mappers.py`.
4. Add one accepted and one rejected case to `test_chat_schemas.py`, and update the exact
   `params` assertion in `test_mappers.py::test_unknown_fields_never_reach_params_and_supported_ones_do`.

## 7. Exercises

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
7. In `mock_executor.py::_first_attempt`, remove the `ref() is request` check and keep only the
   dictionary lookup. Describe a sequence of two unrelated requests that would now behave
   wrongly. (Hint: CPython reuses the memory address of a freed object.)
8. In `key_store.py`, add `break` after the first match. Which test fails, and what could an
   attacker learn from the difference in timing?
9. Explain why `api/errors.py::chat_failure` checks the cause type before `failed.status`. Which
   two failures share `ExecutionStatus.NO_ELIGIBLE_MODEL`, and which HTTP statuses do they get?
