# 05 — Technical Decisions and Trade-offs

Each decision below is written as a short ADR (architecture decision record): context → decision
→ alternatives rejected → consequences. The authoritative sources are
`specs/001-multi-llm-gateway-mvp/research.md` (R1–R24), `plan.md` §Key architectural decisions and
§Complexity Tracking, and the constitution. This guide adds *why* in plain language and what you
should say when someone challenges the choice.

---

## D1. Use LiteLLM's SDK call only — not its Router or Proxy (R1)

* **Context**: Principle III says to build on LiteLLM. LiteLLM also ships a Router (load balancing,
  fallbacks, cooldowns) and a Proxy server.
* **Decision**: call `litellm.acompletion(...)` per request; never use Router or Proxy. (✅ T051,
  `infrastructure/llm/litellm_executor.py`)
* **Rejected**: *Router with a custom strategy* — its fallback and cooldown behaviour would
  override our deterministic, policy-aware choice (FR-005.4) and tie routing to LiteLLM (NFR-006).
  *Proxy sidecar* — a second service breaks the single-process deployment (NFR-013).
* **Consequence**: we keep translation and normalization (the hard, provider-specific part) and own
  the decision logic (our differentiator).

## D2. Deterministic, rule-based classification instead of an LLM/ML classifier (R5)

* **Decision**: four buckets from thresholds and keyword lists in `routing.yaml`.
* **Why**: zero added latency or cost per request; explainable ("matched `keyword:compare`");
  testable with exact assertions; reproducible (FR-005.4); configurable without retraining
  (FR-004.3).
* **Rejected**: a small LLM classifier (adds a model call, non-deterministic); embeddings/ML routing
  (🔭 future enhancement).
* **Trade-off**: lower accuracy on ambiguous requests. Measured by SC-004 (≥ 90% holdout accuracy
  on an 80-request labeled dataset). Status: ✅ classifier (T034); 🟡 dataset and harness
  (T036 part (a)). The accuracy gate waits for human labels (part (b)); see D23.

## D3. One retry mechanism, owned by the application layer (R2, approved deviations D-2/D-3)

* **Decision**: `RetryPolicy` (✅ T053, `application/retry.py`) retries only retryable errors, on the same model, with
  exponential backoff that honors `Retry-After`, bounded by an absolute request deadline that is
  computed once at the API boundary. LiteLLM and SDK retries are disabled (`num_retries=0`,
  `max_retries=0`).
* **Why not LiteLLM's retries?** They don't report attempt counts, don't respect a cross-attempt
  deadline, and stack with SDK retries (2 × 3 = 6 hidden attempts).
* **Constitution note**: this is an *approved deviation* from "don't reimplement LiteLLM", recorded
  in plan.md Complexity Tracking.
* **Interview line**: "Duplicated retry layers multiply load on a struggling provider; one owner
  with a deadline makes worst-case latency provable."

## D4. Frozen dataclasses in the domain, Pydantic at the edges (R3)

* **Decision**: domain = stdlib frozen dataclasses (`domain/models.py`); config/API = Pydantic v2.
* **Why**: the domain has no framework dependency (layering test), objects are immutable and
  hashable-ish, and construction is cheap on the hot path. Pydantic gives operators precise errors
  where untrusted input enters.
* **Cost**: mapping code (`loader.py::_to_definition`, `api/mappers.py::to_domain`). Accepted for
  testability and isolation.

## D5. YAML configuration validated in full at startup; no hot reload (FR-010)

* **Decision**: three YAML files + environment; `load_configuration` validates everything before
  serving; changes need a restart (SC-008).
* **Why**: no partial states, simple reasoning, auditable in Git. Hot reload would need atomic
  swaps and concurrency control.
* **Rejected**: database-backed config (needs PostgreSQL 🔭), admin API (🔭).

## D6. Optional vs required provider credentials (FR-010.4, R10)

* **Decision**: providers default to `optional` — a missing key makes those models
  `credentials_missing`; providers marked `required` fail startup.
* **Why**: local development works with zero keys, while production can declare its critical
  providers. This reconciles the constitution's fail-fast rule with developer ergonomics
  (checklist CHK071).

## D7. SHA-256 key hashes with constant-time comparison (R9)

* **Decision**: clients store `sha256(key)` only; keys need ≥ 128 bits; presented keys under 22
  characters are rejected before hashing; lookup compares against **every** hash with
  `hmac.compare_digest` (✅ T056, `infrastructure/security/key_store.py`).
* **Why not bcrypt/argon2?** Those are for low-entropy *passwords*. API keys are high-entropy
  random tokens, so a fast hash is safe, and slow hashing would hurt the SC-009 latency budget.

## D8. Authentication before JSON parsing; body limit before authentication (R21)

* **Order**: 413 (size) → 401 (auth) → 400 (JSON/schema).
* **Why**: FastAPI parses a declared Pydantic body *before* running dependencies, so malformed JSON
  would return 400 to unauthenticated callers. The chat route therefore takes the raw `Request`
  and calls `model_validate_json` after `require_client` (✅ T064). A test spies on
  `model_validate_json` to prove it's never called for a bad key.
* **Trade-off**: we lose automatic body binding and must supply the OpenAPI schema explicitly
  (`routes/chat.py::request_body_openapi`, merged into the document by `app.py`).

## D9. Pure ASGI middleware instead of `BaseHTTPMiddleware` (R20, R21)

* **Decision**: `RequestContextMiddleware` implements `__call__(scope, receive, send)` directly.
* **Why**: it needs to (a) wrap `receive` to count body bytes without buffering, and (b) intercept
  `http.response.start` to finalize latency *after* the response is prepared but *before* sending.
  `BaseHTTPMiddleware` hides both and has known streaming/contextvar caveats.

## D10. Non-blocking queue-based logging with drop-and-count (R14)

* **Decision**: stdlib `QueueHandler` into a **bounded** queue, a `QueueListener` thread writes;
  `put_nowait` drops on overflow and reports `log_records_dropped`.
* **Why**: console/file I/O on the event loop blocks every concurrent request (Principle IV,
  NFR-011). A bounded queue caps memory; dropping is preferable to stalling the gateway.
* **Rejected**: `structlog` (extra dependency, not needed yet); unbounded queue (memory risk under
  log storms); synchronous `StreamHandler` (blocks the loop).

## D11. Policy-based authorization at eligibility step 1 (Principle II, R8)

* **Decision**: authorization is the first filter; restricted models are never named or counted;
  an explicit request for a forbidden model returns the same 404 as an unknown model.
* **Why**: prevents information disclosure (an attacker can't enumerate which premium models
  exist).

## D12. No fallback or failover between models (Out of Scope, FR-006.4)

* **Decision**: retries stay on the selected model; on final failure the client gets 502/504.
* **Why**: determinism, explainability, and policy safety — automatic failover is a classic way
  to route data to an unapproved or paid model. Constitution Principle II: fallback must never
  route to an unauthorized model.
* **Future** 🔭: policy-compliant fallback is listed under future extensibility.

## D13. Free-tier providers via configuration, paid use gated by policy (Amendment A1, R24)

* **Decision**: add `groq` and `openrouter` providers (✅ T084); label each model
  `billing: free|paid`; `free_only_policies` may only be attached to free models (checked at
  startup); `config/models.free.yaml` ships a zero-cost development registry (✅ T085).
* **Why a startup rule instead of a runtime budget guard?** A runtime guard needs spend tracking
  and shared state (🔭). A config-time invariant + no-fallback rule makes "a free-only client can
  never reach a paid model" a *structural* guarantee.
* **Clarification (option A)**: mock models are always free but may carry synthetic prices so cost
  tie-break tests stay meaningful.

## D14. Provider-prefix validation (FR-006.4)

* **Decision**: `provider_model` must start with `PROVIDER_MODEL_PREFIXES[provider]`
  (`groq/`, `hosted_vllm/`, …), exact and case-sensitive, enforced for every entry.
* **Why**: LiteLLM chooses the vendor from the model string, while the gateway chooses the
  credential from `provider`. A mismatch (`provider: groq`, `openai/gpt-4o`) would send a Groq key
  to OpenAI. Validation closes the gap at startup.

## D15. Tests never call real providers; live checks are a manual script (Principle VI, NFR-010)

* **Decision**: an autouse fixture blocks non-loopback sockets and clears credential variables for
  *every* test. Real free-tier verification will be `scripts/live_smoke.py` (📋 T087), run by hand
  with `--confirm-live`, refusing under `CI`.
* **Why not an opt-in `live` pytest marker?** It would still be a test calling real APIs, which the
  constitution forbids. (This was critical finding C1 during analysis.)

## D16. Tooling: uv, ruff, mypy strict, src layout (R17)

* **uv** — fast, lockfile-based, reproducible (`uv sync --frozen`). The project environment is
  `proj_venv` (set `UV_PROJECT_ENVIRONMENT=proj_venv`); local Python 3.12, `requires-python
  >=3.11`, container target `python:3.11-slim`.
* **ruff** (lint + format) and **mypy strict** (on `src/`) are merge gates.
* **src layout** prevents tests from importing the working tree accidentally instead of the
  installed package.

## D17. Deferred observability with a tracked follow-up (constitution v1.1.0 Principle V)

* **Decision**: the MVP ships structured logs, request ids and routing records; Prometheus/Langfuse
  are deferred to feature 002, which must be complete before production traffic.
* **Why**: deliver the routing core first while keeping a governance guard (Pre-Implementation
  Gate G1 required the 002 spec to be committed).

## D18. Per-part character counts in `RoutingRequest` (Phase 3, owner-approved option A)

* **Context**: FR-005.7 rounds ⌈chars/4⌉ **per text part**, but `RoutingRequest` originally
  stored one total (`all_text_chars`). A total can't reproduce per-part rounding: two 5-character
  parts are 4 tokens, but ⌈10/4⌉ = 3. That off-by-one shifts results exactly at thresholds.
* **Decision**: store `text_part_chars: tuple[int, ...]` and keep `all_text_chars` as a derived
  property.
* **Rejected**: changing the spec to round the total (simpler, but rewrites an approved
  requirement); having the mapper precompute token counts (splits the heuristic across the API
  and domain layers and weakens the `TokenEstimator` port).
* **Lesson**: a spec/data-model contradiction found during implementation should be stopped and
  decided explicitly, not silently resolved in code.

## D19. Exact `Decimal` costs; rounding only for display (analysis finding U2)

* **Decision**: `estimate_cost` returns `(tokens × price) / 1,000,000` as an exact `Decimal`
  (`.scaleb(-6)`); ranking compares exact values; only the routing reason rounds, to six decimals
  with `ROUND_HALF_EVEN`.
* **Why**: floats make tie-breaks unstable (`0.1 + 0.2 != 0.3`), and rounding before comparing
  could turn a real cost difference into a false tie (then an identifier tie-break). The spec
  originally omitted the ÷ 1,000,000; ranking would have been unaffected, but displayed costs
  would have been off by 10⁶.

## D20. Substring prefilter before keyword regexes (Phase 4 performance)

* **Context**: the SC-003 test (80 requests × 1,001 routes) first took 28 s; profiling showed 55%
  of the time in `re.Pattern.search` with `IGNORECASE` over long prompts.
* **Decision**: before running a keyword's regex, check whether its first word occurs in the
  case-folded text (`_fold`, `_prefilter_needle`). If it can't, skip the regex. The test dropped
  to about 11 s.
* **Why it's safe** (the important part): a prefilter may only skip when a match is impossible. A
  script checked every Unicode code point: each character that `IGNORECASE` treats as equal to
  an ASCII letter must fold to exactly that letter. Two exceptions surfaced, `İ` (U+0130) and `ı`
  (U+0131), and `_fold` maps both to `i`. Needles with other characters skip the prefilter. A
  parity test compares results with plain regex on tricky inputs (`DERİVE`, `ſtep by ſtep`).
* **Rejected**: joining all user texts into one string (a phrase could then match across two
  messages, which changes behavior); one combined alternation regex (overlapping keywords could
  hide each other).
* **Interview line**: "An optimization that changes results is a bug. I proved equivalence before
  shipping it."

## D21. Explicit requests evaluate only the named model (research R8, analysis finding U3)

* **Decision**: after step 0 and authorization, only the named model goes through steps 2, 3 and
  5. There's no step 4, ranking, or fallback; `considered_count = 1`; `unsatisfied` lists what
  *that* model lacks.
* **Why**: "never silently substitute" (spec edge cases). The client chose the model, so other
  models are irrelevant, and counting them would leak information.

## D22. `auto` is a reserved model id (spec FR-001.2)

* **Context**: `"model": "auto"` means automatic routing. The id pattern allowed a model named
  `auto`, which could then never be requested explicitly: an ambiguous, silently broken
  configuration.
* **Decision**: reject `id: auto` at configuration load (`ModelConfig._not_reserved`) and in
  `ModelDefinition.__post_init__` (defense in depth). Routing and validation share one constant,
  `AUTO_MODEL_ID`, so they can't drift apart. Only the exact value is reserved.

## D23. Evaluation dataset with a frozen, human-labeled holdout (research R19, SC-004)

* **Decision**: 80 synthetic requests, 20 per intended class, split 10 dev / 10 holdout. Two
  people label independently, the product owner settles disagreements, and the holdout is frozen
  by a SHA-256 manifest **before** any tuning. Until then, the accuracy test is skipped with a
  clear reason.
* **Why**: tuning thresholds against the same data you report on overfits, and the score becomes
  meaningless. An LLM labeler was rejected: not reproducible, and it would need a paid provider.
* **Honest caveat**: the dataset includes deliberate hard cases (multi-step requests with no
  keywords) that the rules classify as *simple*. A rule-based classifier has a ceiling, and the
  dataset is designed to show it.

## D24. Mock retry state keyed by object identity, held weakly (research R11; finding M2)

* **Context**: `transient_then_success` must fail on a request's first attempt and succeed on
  its retry, independently for concurrent requests, with no global counter. `ProviderRequest`
  holds dicts, so it isn't hashable.
* **Decision**: one `ProviderRequest` per HTTP request, reused by every attempt (the lifecycle
  contract). The mock remembers `id(request)` → `weakref.ref(request)`, checks `ref() is request`
  on lookup, deletes the entry on the successful retry, and lets the weakref callback delete it
  if the request is garbage-collected first.
* **Rejected**: a global attempt counter (concurrent requests would interfere); a counter field
  on `ProviderRequest` (the domain object would carry test-only state); keying by message content
  (two identical requests would share state).
* **Consequence**: the contract is load-bearing. `test_chat_service.py` asserts every retry gets
  the *same* object, and the mapper test asserts each HTTP request gets a *new* one.

## D25. The middleware, not an exception handler, owns unexpected errors (finding H1)

* **Context**: in Starlette, an `Exception`/500 handler runs in `ServerErrorMiddleware`,
  **outside** user middleware. By then our request context is gone: no request-id header, no
  routing record, and uvicorn logs a traceback that may contain prompt text.
* **Decision**: register no catch-all handler. `RequestContextMiddleware` catches the exception,
  logs `request_failed` with only the class name, sends a sanitized 500 if the response hasn't
  started (with a minimal `internal_error` record for authenticated callers), and never
  re-raises.
* **After the response started**: nothing more can be sent; the already-finalized record is
  logged once. The unit test drives this case over raw ASGI, because an in-process HTTP client
  can't represent a response that a real server would abort.
* **Interview line**: "Error handling has to live where the context lives."

## D26. `require_client` must be `async def` (finding M3)

* **Context**: FastAPI runs a plain `def` dependency in a thread pool with a **copy** of the
  context variables. A `client_id` set there would vanish before the route runs.
* **Decision**: `async def require_client` runs in the request's own task, so the `client_id`
  it sets is visible to every later log line, and the middleware resets it at the end.
* **Lesson**: `contextvars` follow tasks and copies, not "the request".

## D27. Two different costs: pre-routing estimate vs usage-based cost (finding M1)

* **Decision**: the routing reason shows the **estimate** used for ranking (input estimate +
  reserved output). The response metadata and the record show the **usage-based** cost:
  `(prompt_tokens × input price + completion_tokens × output price) / 1,000,000`, exact
  `Decimal`, six decimals, `null` without usage.
* **Free models always cost `0.000000`**, including mock models that carry synthetic prices for
  ranking tests (they're billed as free; the prices exist only to exercise tie-breaks). A test
  checks both: the routing reason shows a non-zero estimate while the metadata says
  `0.000000`.
* **Why**: one number can't serve both purposes. Ranking happens before any tokens are
  generated; billing needs actual usage.

## D28. LiteLLM is forced offline at import (finding L5; research R13)

* **Context**: importing LiteLLM fetched a remote model-cost map. The fetch ran in native code,
  so the test suite's socket guard never saw it: a silent network call from "offline" tests.
* **Decision**: set `LITELLM_LOCAL_MODEL_COST_MAP=True` and `LITELLM_OFFLINE_MODE=true` with
  `os.environ.setdefault` *before* `import litellm`, both in `litellm_executor.py` and at the top
  of `tests/conftest.py`. Prices come from our configuration anyway.
* **Lesson**: a network guard only proves what it can observe. Know your dependencies' import
  side effects.

## D29. One shared message-counting function (finding L1)

* **Decision**: `domain/tokens.py::count_message_parts` is the only code that walks message
  dicts. The API mapper, the mock executor's usage, and the evaluation test helper all call it.
* **Why**: three copies of a counting loop would drift, and a drift would make the mock's
  `prompt_tokens` disagree with the router's estimate. A test checks the mapper and the
  evaluation helper produce identical `RoutingRequest`s over the dataset.

## D30. One clock instance for timing and retries (finding L6)

* **Decision**: `create_app` builds one `SystemClock` and passes it to the middleware and the
  `RetryPolicy`; the chat route computes `deadline = t0 + total_deadline_s` from the middleware's
  `t0`.
* **Why**: the deadline and the retry checks must share one timebase, and tests can replace a
  single object to control time.

## Exercises

1. Pick D3 and D12 and argue the *opposite* position for five minutes. Then write the strongest
   rebuttal using the spec and constitution.
2. Suppose a stakeholder asks for automatic fallback to a cheaper model on 429. Write a short ADR:
   which principles constrain it, what new configuration would make it policy-safe, and which tests
   would prove "no unauthorized or paid model" under fallback.
3. Measure D10: write a scratch script that calls `configure_logging(..., queue_capacity=10)`,
   logs 1,000 events without starting the listener, then starts and stops it. Confirm the
   `log_records_dropped` count.
4. Reproduce D20: temporarily make `_prefilter_needle` return `None` for every keyword, then time
   `uv run pytest tests/unit/domain/test_router.py -k sc003 --durations=1`. Restore it. Then
   explain why `"\u0131".casefold()` alone wasn't enough.
5. Reproduce D26: change `require_client` to a plain `def` and run
   `uv run pytest tests/integration -q`. **Nothing fails.** Explain why: the `routing_decision`
   event carries `client_id` as a record field, not only from the context variable. Then write a
   test that does fail: log a custom event from inside the route (or check `request_failed` on the
   500 path) and assert that it carries `client_id`. Revert the change. (This is a real gap for the
   T073 coverage audit.)
6. Argue D25 against a colleague who says "just register `app.add_exception_handler(Exception,
   ...)`". Use the Starlette middleware order in your answer.
