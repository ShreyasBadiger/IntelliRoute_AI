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
* **Decision**: call `litellm.acompletion(...)` per request; never use Router or Proxy. (📋 T051)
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
  on an 80-request labeled dataset, T036).

## D3. One retry mechanism, owned by the application layer (R2, approved deviations D-2/D-3)

* **Decision**: `RetryPolicy` (📋 T053) retries only retryable errors, on the same model, with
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
* **Cost**: mapping code (`loader.py::_to_definition`, planned `api/mappers.py`). Accepted for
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
  `hmac.compare_digest` (📋 T056).
* **Why not bcrypt/argon2?** Those are for low-entropy *passwords*. API keys are high-entropy
  random tokens, so a fast hash is safe, and slow hashing would hurt the SC-009 latency budget.

## D8. Authentication before JSON parsing; body limit before authentication (R21)

* **Order**: 413 (size) → 401 (auth) → 400 (JSON/schema).
* **Why**: FastAPI parses a declared Pydantic body *before* running dependencies, so malformed JSON
  would return 400 to unauthenticated callers. The chat route will therefore take the raw
  `Request` and call `model_validate_json` after `require_client` (📋 T064).
* **Trade-off**: we lose automatic body binding and must supply the OpenAPI schema explicitly.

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

## Exercises

1. Pick D3 and D12 and argue the *opposite* position for five minutes. Then write the strongest
   rebuttal using the spec and constitution.
2. Suppose a stakeholder asks for automatic fallback to a cheaper model on 429. Write a short ADR:
   which principles constrain it, what new configuration would make it policy-safe, and which tests
   would prove "no unauthorized or paid model" under fallback.
3. Measure D10: write a scratch script that calls `configure_logging(..., queue_capacity=10)`,
   logs 1,000 events without starting the listener, then starts and stops it. Confirm the
   `log_records_dropped` count.
