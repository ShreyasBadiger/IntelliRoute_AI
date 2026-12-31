# 04 — Request Lifecycle

This guide follows a request through the system step by step: what runs today (✅) and the
planned chat path (📋) with its algorithms. Where a step is planned, the algorithm comes from the
approved spec and tasks; the code does not exist yet.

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
    APP->>APP: add RequestContextMiddleware(max_request_bytes, SystemClock())
    APP->>APP: include health router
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
        APP->>ST: registry, rules, clients, log_listener
        APP-->>UV: ready (logs config_loaded, model_unavailable…)
    end
    Note over UV,APP: on shutdown: stop_logging flushes the queue and restores root handlers
```

**Why fail fast here?** Constitution technology constraints and FR-010.2: a gateway that starts
with a half-valid registry could route traffic to a misconfigured model. Optional credentials are
the deliberate exception: their models become `credentials_missing` instead (FR-010.4).

## 2. `GET /health` today ✅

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

## 4. Latency finalization and the routing record 🟡

The middleware already implements the **finalization hook**; the record type comes in T060.

1. A route will put a record on `request.state.routing_record` (`STATE_ROUTING_RECORD`).
2. When the app sends `http.response.start`, `send_with_context` checks
   `isinstance(record, FinalizableRecord)` and calls `record.finalize((now − t0) × 1000)`. The
   response is fully prepared at this point, so `latency_ms` covers authentication, validation,
   routing, execution and response assembly (SC-009).
3. **After** the app returns (the response has been passed on), the middleware logs exactly one
   `routing_decision` event. Writing the log is therefore neither measured nor on the client's
   critical path.

Today this path is exercised by `tests/unit/api/test_middleware.py` using a `FakeRecord`.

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

## 6. Planned: the chat completion lifecycle 📋

This is the core of the product (T054–T065). Read it as an implementation blueprint.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (OpenAI SDK)
    participant MW as Middleware ✅
    participant RT as routes/chat.py 📋
    participant AUTH as require_client 📋
    participant MAP as mappers.to_domain 📋
    participant SVC as ChatCompletionService 📋
    participant ENG as RoutingEngine 📋
    participant RP as RetryPolicy 📋
    participant EX as CompositeExecutor 📋
    participant P as Provider (via LiteLLM)

    C->>MW: POST /v1/chat/completions
    MW->>RT: (413 already enforced)
    RT->>AUTH: Bearer key → SHA-256 → compare_digest vs every hash
    AUTH-->>RT: ClientContext or 401 (body never read)
    RT->>RT: body = await request.body(); ChatCompletionRequest.model_validate_json(body)
    Note right of RT: malformed JSON → 400 + minimal routing record
    RT->>MAP: to_domain(request, limits) → RoutingRequest + ProviderRequest
    RT->>SVC: complete(routing_request, provider_request, client, request_id, deadline)
    SVC->>ENG: route(request, client, rules)
    ENG-->>SVC: RoutingDecision or RoutingError (403/404/422/503)
    SVC->>RP: run(call, deadline, attempt_timeout_s=selected.timeout_s)
    loop at most 1 + retry_count attempts, within deadline
        RP->>EX: execute(model, provider_request, min(attempt_timeout, deadline − now))
        EX->>P: litellm.acompletion(num_retries=0, max_retries=0, …)
        P-->>EX: response / error
        EX-->>RP: ExecutionResult or ProviderError(category)
    end
    RP-->>SVC: ExecutionOutcome (attempts, status, provider_phase_ms)
    SVC-->>RT: ChatOutcome + RoutingRecord
    RT->>RT: request.state.routing_record = record
    RT-->>MW: 200 OpenAI response + intelliroute metadata + X-IntelliRoute-* headers
    MW->>MW: finalize latency; log routing_decision
    MW-->>C: response
```

### 6.1 Algorithm — token estimation (FR-005.7, T030/T033)
* **Inputs**: every message (all roles), each text part and image part; `max_completion_tokens`,
  `max_tokens`, `RoutingRules.default_output_reserve_tokens`.
* **Steps**: input = Σ ⌈chars/4⌉ per text part + 4 per message + 85 per image part. Reserved
  output = `max_completion_tokens` → `max_tokens` → default 1024.
* **Output**: `(estimated_input_tokens, reserved_output_tokens)`. O(total characters).
* **Why a heuristic, not a tokenizer?** Deterministic, provider-neutral, zero dependencies; errors
  of ±20–30% are absorbed by the output reserve (research R4).

### 6.2 Algorithm — classification (FR-004, T031/T034)
* **Inputs** (FR-004.2, nothing else): estimated input tokens, user-turn count, structured-output
  signal (`response_format.type` ∈ {`json_object`, `json_schema`}), keyword hits in **user-role
  text only** (case-insensitive, word boundaries), tools present, images present.
* **Rules** (FR-004.5), evaluated with fixed precedence **structured extraction → complex reasoning
  → moderate → simple** (FR-004.4):

  | Bucket | Matches when |
  |--------|--------------|
  | structured_extraction | structured-output signal OR extraction keyword |
  | complex_reasoning | reasoning keyword OR tokens ≥ 2000 OR turns ≥ 8 |
  | moderate | tokens ≥ 300 OR turns ≥ 3 OR tools OR images |
  | simple | otherwise |
* **Output**: `ClassificationResult(classification, matched_rules, estimated_input_tokens)`;
  `matched_rules` lists every rule that fired (e.g. `keyword:step by step`) for the explanation.
* **Edge cases**: keywords in `system` prompts are ignored (prevents a system prompt forcing every
  request into the expensive bucket); mixed signals resolve by precedence.
* **Complexity**: O(text length × keywords) with precompiled word-boundary regexes.

### 6.3 Algorithm — required capabilities (FR-005.1, T032/T035)
`{chat}` ∪ `rules.classification_capabilities[classification]` ∪ `{tool_calling}` if tools ∪
`{vision}` if images ∪ `{long_context}` if tokens ≥ 32,000 → `frozenset[Capability]`.

### 6.4 Algorithm — eligibility pipeline (FR-005.2, T037/T041)

Ordered filters; each excluded model records the **first** step that rejected it:

| Step | Keep models that… | If none remain |
|------|-------------------|----------------|
| 0 | (registry-wide) at least one model is available | 503 `no_available_models` |
| 1 | allowed policies ∩ caller policies ≠ ∅ (explicit: the named model must exist and be authorized) | explicit 404 `model_not_found`; auto 403 `no_eligible_model` |
| 2 | have every required capability | 422 `unsupported_capability` |
| 3 | are available | 503 `no_eligible_model` |
| 4 | have a priority for the classification (auto only) | 503 `no_eligible_model` |
| 5 | context_window ≥ input estimate + reserved output | 503 `no_eligible_model` |

* **Complexity**: O(n · c) for n models and c capabilities (n is tens).
* **Security property**: step 1 runs first, so unauthorized models never appear in counts,
  explanations or errors (Principle II); an explicitly requested forbidden model gets the *same*
  404 as a nonexistent one.
* **Why 422 vs 503?** 422 means "no authorized model could *ever* do this" (client error); 503
  means "capable models exist but none can serve right now" (server state).

### 6.5 Algorithm — ranking and tie-break (FR-005.3, T038/T042)
Sort survivors by the key **(−priority[classification], estimated_cost_usd, model_id)** and take
the first. `estimated_cost = input_tokens × input_price/1e6 + reserved_output × output_price/1e6`
using `Decimal`. Because model ids are unique, the key is a **total order**, so the result is
deterministic regardless of config order or timing (FR-005.4). The `DecidingFactor` records which
component decided (`priority`, `cost_tiebreak`, `identifier_tiebreak`, `single_candidate`,
`explicit_request`). Complexity O(m log m) for m survivors.

### 6.6 Algorithm — retry with an absolute deadline (FR-006.3, FR-009.4, T049/T053)
* **Inputs**: `retry_count` (≤ 2), `backoff_base_s` (0.5), absolute `deadline` (request start +
  60 s, computed once at the API boundary), `attempt_timeout_s` (model's `timeout_s`).
* **Steps**: for attempt n = 1…1+retry_count: if `now ≥ deadline` stop; call with timeout
  `min(attempt_timeout_s, deadline − now)`; on success return; on a **permanent** error return
  immediately; on a **retryable** error (`transient_timeout`, `transient`) wait
  `max(base × 2^(n−1), retry_after_s)` unless that wait would reach the deadline.
* **Outputs**: result or final error, attempts, `ProviderExecutionStatus`, `provider_phase_ms`.
* **Never**: change model, retry inside LiteLLM (`num_retries=0`, `max_retries=0`), or exceed the
  deadline.

### 6.7 Error mapping summary (FR-009.2)

| Status | `code` | Typical cause |
|--------|--------|---------------|
| 400 | `invalid_request` | Malformed JSON *after* auth, schema error, too many messages/images |
| 401 | `invalid_api_key` | Missing, unknown, disabled, or too-short key |
| 403 | `no_eligible_model` | Auto routing; caller authorized for no model |
| 404 | `model_not_found` | Explicit model unknown **or** not authorized (indistinguishable) |
| 413 | `payload_too_large` | Body over limit ✅ implemented today |
| 422 | `unsupported_capability` | No authorized model has a required capability |
| 502 | `provider_error` | Permanent provider error, malformed response, or exhausted retries |
| 503 | `no_eligible_model` / `no_available_models` | Steps 3–5 / step 0 |
| 504 | `provider_timeout` | Final attempt timed out |
| 500 | `internal_error` | Unexpected failure (no stack trace leaked) |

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
