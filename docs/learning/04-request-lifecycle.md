# 04 — Request Lifecycle

This guide follows a request through the system step by step. Everything described here is
implemented and tested (✅): startup, `/health`, the 413 limit, logging, authentication, the
chat completion path (parsing, routing, execution, retries, response), error mapping, and the
handling of unexpected exceptions.

---

## 1. Startup lifecycle ✅

Everything a request depends on is prepared once, at startup, in the FastAPI **lifespan**
(`api/app.py::create_app.<locals>.lifespan`).

```mermaid
sequenceDiagram
    autonumber
    participant UV as uvicorn
    participant APP as create_app()
    participant S as Settings
    participant LOG as configure_logging
    participant L as load_configuration
    participant ST as app.state

    UV->>APP: import intelliroute.main → create_app()
    APP->>S: Settings() reads INTELLIROUTE_* and .env
    APP->>APP: clock = SystemClock() (one instance)
    APP->>APP: add RequestContextMiddleware(max_request_bytes, clock)
    APP->>APP: register error handlers; include health, chat, models routers
    UV->>APP: lifespan startup
    APP->>LOG: configure_logging(level, queue_capacity, handler)
    LOG-->>APP: DropReportingQueueListener (unstarted)
    APP->>LOG: listener.start()
    APP->>L: load_configuration(settings)
    alt configuration invalid
        L-->>APP: ConfigurationError (no values in message)
        APP->>LOG: startup_failed event
        APP->>LOG: stop_logging(listener)  (flush)
        APP-->>UV: re-raise → process does not serve traffic
    else valid
        L-->>APP: LoadedConfig(registry, rules, clients)
        APP->>APP: harden_litellm()
        APP->>ST: registry, rules, clients, key_store, engine, executor,<br/>retry_policy, service, limits, total_deadline_s, clock
        APP-->>UV: ready (logs config_loaded, model_unavailable…)
    end
    Note over UV,APP: on shutdown: stop_logging flushes the queue and restores root handlers
```

**Why fail fast here?** Constitution technology constraints and FR-010.2: a gateway that starts
with a half-valid registry could route traffic to a misconfigured model. Optional credentials are
the deliberate exception: their models become `credentials_missing` instead (FR-010.4).

## 2. `GET /health` ✅

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant MW as RequestContextMiddleware
    participant R as routes/health.py
    participant REG as app.state.registry

    C->>MW: GET /health
    MW->>MW: request_id = new_request_id(); t0 = clock.monotonic()
    MW->>MW: scope["state"] ← request_id, request_t0; set request_id contextvar
    MW->>MW: Content-Length > max_request_bytes? (no)
    MW->>R: call app with limited_receive / send_with_context
    R->>REG: available_count(), len(models)
    R-->>MW: http.response.start (200)
    MW->>MW: add x-intelliroute-request-id header<br/>no routing record on state → nothing to finalize
    MW-->>C: 200 {"status":"ok",...}
    MW->>MW: reset contextvars
```

### Algorithm — `new_request_id()`
* **Output**: `req_` + 26 Crockford base32 characters (e.g. `req_01MB5S4ED8BV875TFM95RNJQ1C`).
* **Steps**: build a 128-bit integer = 48-bit millisecond timestamp (high bits) | 80 random bits
  from `secrets.randbits`; emit 26 × 5-bit symbols.
* **Why ULID-like?** Time-sortable (useful when grepping logs) and collision-resistant without
  coordination between processes. Complexity O(1).

## 3. Body-size enforcement (413) ✅

`RequestContextMiddleware._handle` enforces FR-001.8 **before** any route, parser or
authentication runs.

```mermaid
flowchart TD
    A[request arrives] --> B{Content-Length header<br/>> max_request_bytes?}
    B -- yes --> R1[log request_rejected<br/>reason=content_length_exceeds_limit] --> X[send 413 payload_too_large]
    B -- no / absent --> C[wrap receive: count bytes per http.request chunk]
    C --> D{running total > limit?}
    D -- no --> E[route continues normally]
    D -- yes --> F[raise _BodyTooLargeError inside receive]
    F --> G{response already started?}
    G -- no --> R2[log request_rejected<br/>reason=body_exceeds_limit] --> X
    G -- yes --> H[log only; cannot change status]
```

* **Inputs**: ASGI `scope` headers and the `receive` stream; `max_request_bytes` (default
  1,048,576).
* **Edge cases**: a missing or invalid `Content-Length` (for example chunked uploads) falls through
  to the streaming counter, so a lying client is still stopped once the running total passes the
  limit, without buffering more. 413 responses carry no client identity and produce no routing
  record (research R21).
* **Complexity**: O(body bytes) counting, O(1) memory overhead.
* **Why before authentication?** The limit isn't sensitive, and rejecting before reading avoids
  parsing attacker-controlled megabytes. Trade-off: an unauthenticated oversized request gets 413
  rather than 401.

## 4. Latency finalization, the routing record, and unexpected errors ✅

1. A route (or an exception handler) puts a `RoutingRecord` on `request.state.routing_record`
   (`STATE_ROUTING_RECORD`).
2. When the app sends `http.response.start`, `send_with_context` checks
   `isinstance(record, FinalizableRecord)` and calls `record.finalize((now − t0) × 1000)`. The
   response is fully prepared at this point, so `latency_ms` covers authentication, validation,
   routing, execution and response assembly (SC-009).
3. **After** the app returns (the response has been passed on), the middleware logs exactly one
   `routing_decision` event. Writing the log is therefore neither measured nor on the client's
   critical path.

Which requests get a record? Every **authenticated** request, whatever its outcome: success,
invalid JSON, limits, routing and provider failures, and unexpected errors. Requests rejected
with 413 or 401 get none (there's no client identity to record).

The body's `intelliroute.latency_ms` is measured a moment earlier, while the response is being
built, so it's *provisional*. The record's value is authoritative and always at least as large.

### Unexpected exceptions (finding H1; research R20)

Starlette sends a FastAPI `Exception`/500 handler to `ServerErrorMiddleware`, which sits
**outside** user middleware. Such a handler would run after the request context (request id,
record) was gone. So no catch-all handler is registered; instead the middleware catches the
exception itself:

```mermaid
flowchart TD
    E[exception escapes the app] --> T{_BodyTooLargeError?}
    T -- yes --> R413[413, as in §3]
    T -- no --> L[log request_failed<br/>error_class + response_started only]
    L --> S{response started?}
    S -- no --> A{ClientContext on state?}
    A -- yes --> M[replace record with RoutingRecord.minimal<br/>status internal_error, requested_model from state]
    A -- no --> P[drop any record]
    M --> X[send 500 internal_error envelope<br/>through send_with_context]
    P --> X
    X --> F[record finalized at response start → one routing_decision]
    S -- yes --> N[send nothing more; the record finalized<br/>at the first start is logged once]
```

The exception is never re-raised, so uvicorn doesn't print a traceback, and the exception's
message never reaches a log or a response.

Latency vocabulary (data-model.md, latency definitions):

| Field | Meaning |
|-------|---------|
| `attempt_latency_ms` | One provider attempt |
| `provider_latency_ms` | Whole provider phase: all attempts **plus** retry waits |
| `latency_ms` | Middleware: request arrival → response prepared |
| `overhead_ms` | `latency_ms − provider_latency_ms` — the gateway's own cost |

## 5. Logging path for every request ✅

```mermaid
sequenceDiagram
    participant Code as any module (event loop thread)
    participant F as RequestContextFilter
    participant QH as NonBlockingQueueHandler
    participant Q as queue.Queue(maxsize=capacity)
    participant QL as DropReportingQueueListener (thread)
    participant OUT as stderr / test handler

    Code->>F: log_event(logger, "x", **fields)
    F->>F: stamp request_id, client_id from contextvars
    F->>QH: handle(record)
    QH->>QH: prepare(): copy record, render message, format exc
    QH->>Q: put_nowait(record)
    alt queue full
        QH->>QH: drop + increment dropped counters (never blocks)
    end
    QL->>Q: get()
    QL->>OUT: JsonFormatter → one JSON line
    QL->>OUT: log_records_dropped {count} (≤ once / 60 s, and at stop)
```

The event loop thread never performs file or console I/O (NFR-011, constitution Principle IV).

## 6. The chat completion lifecycle ✅

This is the core of the product (T030–T072).

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (OpenAI SDK)
    participant MW as Middleware
    participant RT as routes/chat.py
    participant AUTH as require_client
    participant MAP as mappers.to_domain
    participant SVC as ChatCompletionService
    participant ENG as RoutingEngine
    participant RP as RetryPolicy
    participant EX as CompositeExecutor
    participant P as Provider (via LiteLLM) or mock

    C->>MW: POST /v1/chat/completions
    MW->>RT: (413 already enforced)
    RT->>AUTH: Bearer key → SHA-256 → compare_digest vs every hash
    AUTH-->>RT: ClientContext or 401 (body never read)
    RT->>RT: body = await request.body(); ChatCompletionRequest.model_validate_json(body)
    Note right of RT: malformed JSON → 400 + minimal routing record
    RT->>RT: request.state.requested_model = chat.model
    RT->>MAP: to_domain(request, limits) → RoutingRequest + new ProviderRequest
    RT->>RT: deadline = t0 + total_deadline_s (computed once, here)
    RT->>SVC: complete(routing_request, provider_request, client, request_id, deadline)
    SVC->>ENG: route(request, client, rules)
    ENG-->>SVC: RoutingDecision or RoutingError → ChatFailed (403/404/422/503)
    SVC->>RP: run(call, deadline, attempt_timeout_s=selected.timeout_s)
    loop at most 1 + retry_count attempts, within deadline
        RP->>EX: execute(model, same provider_request, min(attempt_timeout, deadline − now))
        EX->>P: mock behavior, or litellm.acompletion(num_retries=0, max_retries=0, …)
        P-->>EX: response / error
        EX-->>RP: ExecutionResult or ProviderError(category)
    end
    RP-->>SVC: ExecutionOutcome (attempts, status, provider_phase_ms)
    SVC-->>RT: ChatOutcome(result, record, selected) or ChatFailed (502/504)
    RT->>RT: request.state.routing_record = record
    RT-->>MW: 200 OpenAI response + intelliroute metadata + X-IntelliRoute-* headers
    MW->>MW: finalize latency; log routing_decision
    MW-->>C: response
```

### 6.0 What the client gets back

```json
{
  "id": "chatcmpl-01MB68DF100Z8KSJR63KBT836N",
  "object": "chat.completion",
  "created": 1798731000,
  "model": "mock-general",
  "choices": [{"index": 0, "message": {"role": "assistant", "content": "Capital of France?"},
               "finish_reason": "stop"}],
  "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14},
  "intelliroute": {
    "request_id": "req_01MB68DF100Z8KSJR63KBT836N",
    "selected_model": "mock-general", "provider": "mock", "classification": "simple",
    "required_capabilities": ["chat"], "deciding_factor": "priority",
    "routing_reason": "Classified as simple (default); …", "attempts": 1,
    "latency_ms": 3.1, "provider_latency_ms": 0.4, "estimated_cost_usd": "0.000000"
  }
}
```

* `id` is the provider's response id when it sent one, otherwise `"chatcmpl-"` + the 26
  characters after `req_` (finding L4). `created` is the gateway's clock when the response is
  built.
* `model` is the **public** id; the provider model string is never exposed.
* `usage` is `null` when the provider reported none (`mock-nousage`); then
  `estimated_cost_usd` is `null` too.
* `message.tool_calls` and `content: null` pass through unchanged.
* Headers: `x-intelliroute-request-id`, `-model`, `-provider`, `-classification` (the last three
  only when known; a 404 still carries the classification).

### 6.1 Algorithm — token estimation ✅ (FR-005.7; `domain/tokens.py`, T030/T033)
* **Inputs**: `RoutingRequest.text_part_chars` (one count per text part, all roles),
  `message_count`, `image_count`, `max_output_tokens`, and
  `RoutingRules.default_output_reserve_tokens`.
* **Steps**:
  * input = Σ ⌈chars/4⌉ per text part + 4 × messages + 85 × images;
  * reserved output = `max_output_tokens`, otherwise the default (1024). The mapper fills
    `max_output_tokens` with `select_max_output_tokens`, so `max_completion_tokens` takes
    precedence over `max_tokens`.
* **Output**: two `int`s. Complexity O(number of text parts); character counting is done once,
  by the mapper.
* **Example**: one user message `"hello"` → ⌈5/4⌉ + 4 = **6** tokens. Two 5-character parts →
  2 + 2 + 8 = 12, not ⌈10/4⌉ + 8 = 11. Rounding is per part.
* **Why a heuristic, not a tokenizer?** Deterministic, provider-neutral, zero dependencies; errors
  of ±20–30% are absorbed by the output reserve (research R4).

### 6.2 Algorithm — classification ✅ (FR-004; `domain/classification.py`, T031/T034)
* **Inputs** (FR-004.2, nothing else): estimated input tokens, user-turn count, structured-output
  signal (`response_format.type` ∈ {`json_object`, `json_schema`}), keyword hits in **user-role
  text only** (case-insensitive, whole words or phrases), tools present, images present.
* **Steps**: evaluate **every** rule, then pick the first non-empty group in the precedence order
  **structured extraction → complex reasoning → moderate → simple** (FR-004.4):

  | Bucket | Rule strings that can fire |
  |--------|----------------------------|
  | structured_extraction | `response_format`, `keyword:<extraction keyword>` |
  | complex_reasoning | `keyword:<reasoning keyword>`, `tokens>=2000`, `turns>=8` |
  | moderate | `tokens>=300`, `turns>=3`, `tools`, `images` |
  | simple | `default` (only when nothing fired) |
* **Output**: `ClassificationResult(classification, matched_rules, estimated_input_tokens)`.
  `matched_rules` lists every rule that fired, groups in precedence order and keywords in
  configured order, for example
  `("response_format", "keyword:extract", "keyword:analyze", "tokens>=2000", "tokens>=300")`.
* **Edge cases**:
  * keywords in `system`, `developer`, `assistant` or `tool` text are ignored, because only
    `user_texts` is searched;
  * `Analyze` and `re-analyze` match `analyze`, but `psychoanalyzed` and `analyzer` don't;
  * `step  by\nstep` matches the phrase `step by step`, because phrase words are joined with
    `\s+`;
  * thresholds are inclusive (`>=`), so exactly 300 tokens is *moderate*.
* **Complexity**: O(total user-text length × keywords) in the worst case. A substring prefilter
  skips most regex calls in practice (D20 in [05](05-technical-decisions.md)).

### 6.3 Algorithm — required capabilities ✅ (FR-005.1; `domain/capabilities.py`, T032/T035)
`{chat}` ∪ `rules.classification_capabilities[classification]` ∪ `{tool_calling}` if tools ∪
`{vision}` if images ∪ `{long_context}` if tokens ≥ 32,000 → `frozenset[Capability]`.
Example: a structured request with tools and one image →
`{chat, structured_output, tool_calling, vision}`.

### 6.4 Algorithm — eligibility pipeline ✅ (FR-005.2, research R6–R8; `domain/eligibility.py`, T037/T041)

Ordered filters; each excluded model records the **first** step that rejected it:

| Step | Keep models that… | If none remain |
|------|-------------------|----------------|
| 0 | (registry-wide) at least one model is available | 503 `no_available_models` |
| 1 | allowed policies ∩ caller policies ≠ ∅ (explicit: the named model must exist and be authorized) | explicit 404 `model_not_found`; auto 403 `no_eligible_model` |
| 2 | have every required capability (availability ignored) | 422 `unsupported_capability` |
| 3 | are available | 503 `no_eligible_model` |
| 4 | have a priority for the classification (auto only) | 503 `no_eligible_model` |
| 5 | context_window ≥ input estimate + reserved output | 503 `no_eligible_model` |

* **Automatic mode**: every registry model gets a `CandidateEvaluation` (restricted ones with
  `policy_restricted`). For a 422, `unsatisfied` lists the capabilities no authorized model
  offers. If each capability exists *somewhere* but no single model has them all, it lists the
  whole required set.
* **Explicit mode** (R8): after step 0 and authorization, **only the named model** is evaluated
  (steps 2, 3, 5; no step 4, no ranking, no fallback). `unsatisfied` = the required capabilities
  that model lacks. The 503s carry exactly `{unavailable: 1}` or `{context_window_exceeded: 1}`.
  On success, `considered_count = 1` and `policy_restricted_count = 0`.
* **Worked example** (`tests/fixtures/models.test.yaml`, `general` caller, `"hello"`): 14 models
  are authorized. `mock-disabled` and `test-openai-small` → `unavailable`; `mock-reasoner` has no
  `simple` priority → `not_configured_for_classification`. The other 11 are eligible.
* **Complexity**: O(n · c) for n models and c capabilities (n is tens).
* **Security property**: step 1 runs first, so unauthorized models never appear in counts,
  explanations or errors (Principle II). An explicitly requested forbidden model gets the *same*
  404 as a nonexistent one; only the caller's own input is echoed.
* **Why 422 vs 503?** 422 means "no authorized model could *ever* do this" (client error); 503
  means "capable models exist but none can serve right now" (server state).

### 6.5 Algorithm — cost, ranking and tie-break ✅ (FR-005.3, FR-005.7; `domain/ranking.py`, T038/T042)
* **Cost**: `estimated_cost_usd = (input_tokens × input_price + reserved_output × output_price)
  / 1,000,000` in exact `Decimal` (prices are USD per million tokens). Example from the test
  fixture: `mock-alpha` ($1.00 / $2.00), 42 input tokens, 1,024 reserved →
  (42 + 2,048) / 10⁶ = **$0.002090**.
* **Ranking**: sort eligible candidates by **(−priority, estimated_cost_usd, model_id)** and take
  the first. Model ids are unique, so the key is a **total order**: the result can't depend on
  config order or timing (FR-005.4). Exact costs are compared; rounding happens only for display.
* **Deciding factor**: `single_candidate` if only one is eligible. Otherwise compare with the
  runner-up: `priority` if its priority is strictly higher, else `cost_tiebreak` if its cost is
  strictly lower, else `identifier_tiebreak`. Explicit requests are always `explicit_request`.
* **Fixture example** (`internal-only` caller):
  * `"hello"` (simple): `mock-alpha` and `mock-beta` tie on 500, and beta is cheaper →
    `cost_tiebreak`.
  * 3 turns (moderate): alpha, beta and gamma tie on 500; beta and gamma also tie on cost →
    `mock-beta` by `identifier_tiebreak`.
* Complexity O(m log m) for m eligible models.

### 6.6 Algorithm — the routing reason ✅ (FR-005.5, data-model §2.8; `domain/explanation.py`, T039/T043)
One line, three sentences, built only from the decision:

```text
Classified as simple (default); required capabilities: chat. 14 authorized candidate(s) considered; excluded: unavailable=2, not_configured_for_classification=1. Selected mock-general by priority (priority 100, est. cost $0.000000).
```

* Matched rules are joined with `", "` in classifier order; capabilities are sorted.
* Exclusions follow `ExclusionReason` order, zeros are left out, and the text is `none` when
  nothing was excluded. `policy_restricted` never appears.
* Cost is quantized to exactly six decimals (`ROUND_HALF_EVEN`); explicit requests show
  `priority n/a`.
* **Why so strict?** SC-003 compares reasons across 1,000 runs and a reversed config, so any
  nondeterminism (set iteration order, float formatting) would fail it.

### 6.7 Algorithm — retry with an absolute deadline ✅ (FR-006.3, FR-009.4; `application/retry.py`, T049/T053)
* **Inputs**: `retry_count` (≤ 2), `backoff_base_s` (0.5), absolute `deadline` (request start +
  60 s, computed once in the chat route), `attempt_timeout_s` (model's `timeout_s`).
* **Steps**: for attempt n = 1…1+retry_count: if `now ≥ deadline` stop; call with timeout
  `min(attempt_timeout_s, deadline − now)`; on success return; on a **permanent** error return
  immediately; on a **retryable** error (`transient_timeout`, `transient`) wait
  `max(base × 2^(n−1), retry_after_s)` unless that wait would reach the deadline.
* **Outputs**: result or final error, attempts, `ProviderExecutionStatus`, `provider_phase_ms`.
* **Never**: change model, create a second `ProviderRequest`, retry inside LiteLLM
  (`num_retries=0`, `max_retries=0`), or exceed the deadline.
* **Worked examples** (fixture models, all with the default `retry_count=2`):

  | Model | Attempts | Result |
  |-------|----------|--------|
  | `mock-flaky` (`transient_then_success`) | 2 | 200, `intelliroute.attempts == 2` |
  | `mock-unstable` (always 503) | 3 | 502 `provider_error` |
  | `mock-timeout` | 3 | 504 `provider_timeout` |
  | `mock-error` (400, permanent) | 1 | 502, no retry |
  | `mock-ratelimited` (`Retry-After: 1`) with `total_deadline_s=0.5` | 1 | 502: the wait would pass the deadline |

### 6.8 Algorithm — provider error classification ✅ (research R12; `litellm_executor.py::map_exception`)

| Raised by LiteLLM | Category | Retried? |
|-------------------|----------|----------|
| `Timeout`, `TimeoutError`, status 408 | `transient_timeout` | yes |
| `APIConnectionError`, `RateLimitError`, status 429/500/502/503/504/529 | `transient` | yes |
| anything else (400, 401, 403, 404, 422, unknown classes) | `permanent` | no |
| no choices / no message in a response | `permanent` (`malformed_response`) | no |

Classes are checked before statuses, and `Timeout` before `APIConnectionError` (it's a
subclass). A connection error has no HTTP response, so its placeholder status is dropped.

### 6.9 Error mapping summary (FR-009.2; `api/errors.py`, T063) ✅

| Status | `code` | Typical cause | Message (exact where fixed) |
|--------|--------|---------------|-----------------------------|
| 400 | `invalid_request` | Malformed JSON *after* auth, schema error, too many messages/images | Field-based; `param` names the field, `null` for malformed JSON |
| 401 | `invalid_api_key` | Missing, malformed, unknown, disabled, or too-short key | `Invalid or missing API key` (identical for all) |
| 403 | `no_eligible_model` | Auto routing; caller authorized for no model | `The caller is not authorized to use any model.` |
| 404 | `model_not_found` | Explicit model unknown **or** not authorized (indistinguishable) | `The model '<id>' does not exist or you do not have access to it.` |
| 413 | `payload_too_large` | Body over limit (middleware) | `Request body exceeds the maximum allowed size.` |
| 422 | `unsupported_capability` | No authorized model has a required capability | `No authorized model supports required capabilities: tool_calling` |
| 502 | `provider_error` | Permanent provider error, malformed response, or exhausted retries | Generic; no provider text |
| 503 | `no_available_models` | Step 0 | `No models are currently available` |
| 503 | `no_eligible_model` | Steps 3–5 | `No eligible model: unavailable=1` (non-zero counts, enum order) |
| 504 | `provider_timeout` | Final attempt timed out | Generic |
| 500 | `internal_error` | Unexpected failure (middleware, §4) | Generic; no stack trace or exception text |

Every error body is `{"error": {"message", "type", "code", "param", "request_id"}}`, and
`request_id` matches the `x-intelliroute-request-id` header.

## 7. Exercises

1. Set a breakpoint in `RequestContextMiddleware.send_with_context` (see
   [06](06-testing-and-debugging.md) for the launch config), call `/health`, and inspect
   `message["headers"]` before and after the request-id header is appended.
2. Run `curl.exe -i -X POST -H "Content-Length: 5000000" http://127.0.0.1:8000/health` and find
   the `request_rejected` log line. Why does it have a `request_id` but no `client_id`?
3. On paper, classify: (a) a 3-turn chat with "please compare these options" in the user message;
   (b) a request with `response_format: {"type":"json_object"}` and 5,000 tokens. List every
   matched rule and the final bucket.
4. On paper, rank `mock-alpha`, `mock-beta`, `mock-gamma` from `tests/fixtures/models.test.yaml`
   for a *moderate* request of 1,000 input tokens with the default output reserve, as a client
   holding `internal-only`. Which deciding factor wins? *(These three models were built for exactly
   this tie-break case.)*
5. Check your answers to exercises 3 and 4 against the real engine. Use the snippet in
   [06](06-testing-and-debugging.md) §6.5 and compare `decision.reason` with your paper version,
   character for character.
6. Predict the outcome of an **explicit** request for `mock-gamma` from an `internal-only` caller
   that includes tool definitions. Which error, which `unsatisfied` set, and why doesn't the
   gateway use `mock-alpha` instead?
7. Send the same malformed body (`{"model": "auto",`) three times to a running gateway: with no
   key, with a wrong key, and with your valid key. Predict the three status codes and how many
   `routing_decision` lines appear, then check the log (quickstart S16b).
8. Request `"model": "mock-flaky"` (with `config/models.mock.yaml`) and read the
   `routing_decision` line: find `attempts`, `provider_latency_ms` and `overhead_ms`. Why is
   `provider_latency_ms` larger than the mock's own latency? (Hint: backoff waits count.)
9. On paper, compute `usage` and `estimated_cost_usd` for `"hello"` sent to a **paid** model
   priced $3.00 / $15.00 per million tokens, if the provider reports exactly the gateway's
   estimate for the prompt and a 2-token reply.
