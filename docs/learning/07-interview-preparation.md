# 07 — Interview Preparation

Practice explaining IntelliRoute AI the way a senior AI engineer would: precise, grounded in your
actual implementation, honest about what is built versus planned, and fluent in trade-offs.
Answers cite code and spec IDs so you can back every claim.

> **Rule of honesty**: in interviews, say "implemented" only for ✅ items (see
> [01](01-project-overview.md) §3). For 📋 items say "designed and specified, implementation in
> progress" and explain the design.

---

## 1. Your pitches

**30 seconds**
> "IntelliRoute AI is an OpenAI-compatible LLM gateway. Clients keep using the OpenAI SDK, and the
> gateway picks the most appropriate configured model per request: it classifies the request with
> deterministic rules, filters models by authorization, capability, availability and context size,
> then ranks by priority and cost. It executes through LiteLLM with one bounded retry policy and
> logs an explainable routing record. I built it spec-first with GitHub Spec Kit, and the full
> request path is implemented and tested: API key authentication, an OpenAI-compatible chat
> endpoint verified with the official SDK, the routing engine (determinism checked over 80,000
> routing decisions), mock and LiteLLM execution with a deadline-bounded retry policy, and a
> sanitized error contract. What's left is production polish: Docker, operator docs, and a
> latency benchmark."

**2 minutes** — add: the four-layer architecture with an AST-enforced dependency rule; config
validated in full at startup with secret detection and provider-prefix binding; free-tier support
(Groq, OpenRouter, Gemini) where free-only policies structurally prevent paid-model usage;
non-blocking queue logging; a test suite of 767 tests that physically blocks network access, so
no test can call a real provider.

## 2. Architecture and design

**Q1. Why put a gateway between applications and LLM providers at all?**
Centralizes concerns every team would otherwise reimplement: provider credentials (apps never hold
provider keys), model selection and cost control, authorization by policy, retries/timeouts, and an
audit trail. It also gives one OpenAI-compatible contract, so switching providers needs no client
change (FR-001, FR-006).

**Q2. Walk me through your layering. How do you enforce it?**
`domain` (stdlib only) ← `application` ← `api`, with `infrastructure` depending on `domain`.
`api/app.py::create_app` is the composition root, the only place that reads `Settings`.
`tests/unit/test_layering.py` parses every module with `ast`, resolves relative imports, and fails
the build on violations (e.g. `domain` importing `pydantic`, anything outside `infrastructure.llm`
importing `litellm`). Rules enforced by a test don't erode over time.

**Q3. Why frozen dataclasses in the domain instead of Pydantic models everywhere?**
No framework dependency in the core (so it can be tested and reused anywhere), immutability (the
registry is shared across concurrent requests — `MappingProxyType` prevents mutation), and lower
construction cost on the hot path. Pydantic is used where untrusted input enters (YAML, HTTP)
because its error locations are excellent. The cost is explicit mapping code (`loader._to_definition`).

**Q4. How does your system stay deterministic?**
FR-005.4: routing depends only on request content, caller policies and startup config.
`ModelRegistry` sorts by `model_id`, so YAML order is irrelevant; ranking uses the total-order key
(−priority, estimated cost, model_id); availability is fixed at startup; classification uses no
time, randomness or history; the reason string has an exact format (sorted capabilities, enum-order
exclusions, six-decimal cost). `tests/unit/domain/test_router.py` (✅ T040) routes all 80
evaluation requests 1,000 times each, plus once against a registry loaded from a reversed YAML
file, and asserts an identical model and reason every time.

**Q5. What is a port, and give a concrete example from your code.**
A `Protocol` in `domain/ports.py` that outer layers implement. `Clock` (`monotonic`, `sleep`) lets
retry/deadline logic run on virtual time in tests; `ModelExecutor` lets the router/service run
against a mock executor or LiteLLM without code changes.

## 3. Routing algorithms (✅ implemented and reachable over HTTP)

**Q6. Explain the eligibility pipeline and why the order matters.**
Steps 0–5 (FR-005.2): global availability → authorization → capability → availability →
classification priority → context window. Authorization is first so unauthorized models never
influence counts, explanations or errors (information disclosure). Capability (422) precedes
availability (503) to separate "no authorized model can ever do this" (client error) from "capable
models exist but are down" (server condition). Each excluded model records the first failing step.

**Q7. How is the winning model chosen among eligible ones?**
Highest priority for the classification; ties → lower estimated cost,
`(input_tokens × input_price + reserved_output × output_price) / 1,000,000` in exact `Decimal`
(prices are per million tokens); ties → model_id ascending. The `DecidingFactor` records which
component decided, and feeds the reason. Rounding to six decimals happens only for display, so a
real cost difference can never become a false tie.

**Q8. Why rule-based classification? Isn't an LLM classifier better?**
An LLM classifier adds a provider call (latency + cost) to every request, is non-deterministic, and
is hard to explain. Rules are free, instant, testable, and configurable in `routing.yaml`. Accuracy
is measured (SC-004: ≥ 90% holdout). Learned routing is a documented future enhancement.

**Q9. How do you estimate context length without a tokenizer?**
⌈chars/4⌉ per text part + 4 per message + 85 per image, plus a reserved output (max_completion_tokens
→ max_tokens → 1024). Provider-neutral and deterministic; the reserve absorbs estimation error.
Rounding is per part, which is why `RoutingRequest` carries `text_part_chars` rather than a total.

**Q9a. What happens when a client names a model explicitly?**
Step 0, then authorization: unknown and unauthorized ids get the same 404. Then only that model is
checked for capability, availability and context window. There's no classification priority, no
ranking, and no fallback, so a missing capability is a 422 naming what *that* model lacks, even if
another model has it (research R8). The decision says `explicit_request` and `priority n/a`.

**Q9b. Why can't a model be called `auto`?**
`"model": "auto"` means automatic routing, so a model named `auto` could never be requested
explicitly. Config loading rejects it, the domain entity refuses it too (defense in depth), and
both use one shared constant so the rule and the router can't drift apart.

**Q9c. Your SC-003 test was slow. How did you speed up the classifier without risking behavior?**
I profiled first: 55% of the time was case-insensitive regex search over long prompts. I added a
substring prefilter on case-folded text that skips the regex only when a match is impossible. I
proved that with an exhaustive check over every Unicode code point, which found two Turkish
`i` variants that needed explicit folding. I also added a parity test against plain regex. The
test time went from 28 s to 11 s, with identical results.

**Q9d. How do you measure classification accuracy without fooling yourself?**
There are 80 synthetic requests with a dev/holdout split. Two independent human labelers and a
product-owner tie-break provide the labels, and the holdout is frozen by hash *before* tuning.
Until then, the accuracy test is skipped with an explicit reason, rather than run against
labels I wrote myself. The dataset deliberately includes hard cases (multi-step requests with no
keywords) to show the rule-based ceiling honestly.

## 4. Reliability

**Q10. Describe your retry strategy.**
One owner: the application `RetryPolicy` (`application/retry.py`). Retries only retryable categories (timeouts,
connection errors, 429, 500/502/503/504/529), on the same model, up to 2 retries, exponential backoff
(0.5 s, 1 s) or `Retry-After` if larger, all bounded by an absolute deadline computed once at the API
boundary; each attempt gets `min(model timeout, deadline − now)`. It won't start a wait that would
reach the deadline, so a `Retry-After` longer than the time left ends the request immediately with
502 and one attempt. LiteLLM and SDK retries are disabled to avoid multiplicative retry storms.

**Q11. Why no automatic fallback to another model?**
Determinism and policy safety. Fallback is where systems accidentally send data to an unapproved or
paid model. The constitution requires that fallback never route to an unauthorized model, so the MVP
excludes it and returns 502/504 with attempts recorded. A policy-compliant fallback is a future
feature.

**Q12. What happens if a provider key is missing at startup?**
Depends on the provider's credential policy (`loader._resolve_availability`): `required` → startup
fails with an error naming provider, model and variable name (never a value); `optional` (default)
→ model becomes `credentials_missing`, logged once; `/health` reports `degraded` only if *no* model
is available.

**Q13. How do you keep logging from hurting latency?**
`NonBlockingQueueHandler` uses `put_nowait` into a bounded queue; a `QueueListener` thread does the
I/O. On overflow records are dropped and counted, and `log_records_dropped` is reported. Context
(`request_id`, `client_id`) is stamped in the caller thread from `contextvars` before enqueueing.

**Q13a. What happens when your own code throws an unexpected exception mid-request?**
The request middleware catches it (there's deliberately no FastAPI catch-all handler, because
Starlette runs that *outside* user middleware, after the request context is gone). It logs
`request_failed` with only the exception class, sends a sanitized 500 `internal_error` with the
request id, and, for an authenticated caller, writes exactly one `internal_error` routing record.
If the response had already started, it sends nothing more. It never re-raises, so no traceback
with prompt text reaches the server log.

**Q13b. How does a mock provider simulate "fail once, then succeed" safely under concurrency?**
Each HTTP request creates one `ProviderRequest` object, and every retry reuses it. The mock
remembers `id(request)` with a weak reference to the object: the first attempt records it and
fails, the retry finds the *same* object and succeeds. There's no global counter, nothing is kept
alive, and an identity check guards against address reuse.

## 5. Security

**Q14. How are API keys stored and verified?**
Only SHA-256 hashes in the clients file; keys must have ≥ 128 bits of entropy (fast hashing is safe
for high-entropy tokens, unlike passwords). `ApiKeyStore` compares against every hash with
`hmac.compare_digest` (constant time, and it doesn't stop at the first match); keys under 22 chars
are rejected before hashing; all failures return the same 401. The FastAPI dependency is
`async def`, because a sync dependency runs in a thread with a copy of the context variables and the
`client_id` it set would be lost.

**Q15. How do you prevent secrets in configuration and logs?**
`extra="forbid"` rejects fields like `api_key`; `looks_like_secret()` rejects key-shaped strings
anywhere in `models.yaml`; validation errors are built with `include_input=False`; YAML syntax errors
show only line/column; `ProviderRequest` hides prompts and `user` from `repr`; tests assert no keys
or hashes appear in logs/responses (`assert_no_sensitive_output`).

**Q16. What is the provider-prefix rule and what attack/mistake does it prevent?**
`provider_model` must start with the configured provider's LiteLLM prefix. LiteLLM routes by the
model string while the gateway picks the credential by `provider`; a mismatch would send, say, a Groq
key to OpenAI. Validated at startup for every entry, case-sensitive, error shows the expected prefix
but not the configured value.

**Q17. How do you guarantee a free-tier client never incurs paid usage?**
Structurally: models carry `billing`; `free_only_policies` may only be allowed by free models
(startup rejects violations — `ModelsFile._cross_entry_rules`); authorization is eligibility step 1;
there is no fallback. So no code path can select a paid model for that client.

**Q18. Why reject oversized bodies before authentication but authenticate before parsing JSON?**
Size: only middleware can stop a large body before it's read, and the limit isn't sensitive.
Auth-before-parse: otherwise unauthenticated callers could probe the parser and get 400 instead of
401, and authenticated malformed requests wouldn't get a routing record.

**Q18a. How do you make sure error responses never leak data?**
Validation messages are built from the field path and error type only, never the submitted value
(Pydantic's `input` and `ctx` are never read). Provider errors carry only a category, class name and
status. Unknown and unauthorized explicit models get byte-identical 404s. Tests put unique marker
strings in the prompt and the `user` field and assert they appear in no error body, header or log
line.

## 6. Testing

**Q19. How do you make sure tests never call real LLM APIs?**
An autouse fixture patches `socket.connect`, `connect_ex`, and asyncio's selector/proactor
`sock_connect` to raise for non-loopback addresses, and clears all provider keys. That guard missed
one thing: LiteLLM fetched a remote cost map at import time from native code. I found it and forced
LiteLLM offline with environment flags set before import. LiteLLM calls are tested through its
`mock_response` option or a stubbed `litellm.acompletion`. Real free-tier checks are a separate
manual script (📋 T087) that refuses to run under `CI`.

**Q20. How would you test retry timing without slow tests?**
Inject a fake `Clock` whose `sleep` advances virtual time and records waits; assert waits
`[0.5, 1.0]`, attempt counts, and that the phase ends before the absolute deadline — instant and
deterministic (`tests/unit/application/test_retry.py`).

**Q21. How do you test logging that happens on another thread?**
`LogCapture` handler injected via `create_app(log_handler=…)`; reading `.lines` calls
`queue.join()` on the listener's queue, so all records are written before assertions.

**Q21a. How do you prove OpenAI compatibility?**
Two ways. A contract test checks real responses against the OpenAPI document field by field. And
an SDK test runs the official `openai.AsyncOpenAI` client against the app in-process
(`httpx.ASGITransport`, `max_retries=0`): completions and model lists parse, and each documented
error status raises the SDK's standard exception class (`AuthenticationError`, `NotFoundError`,
…), which is what client code actually catches.

## 7. Scaling, cost and production

**Q22. How would you scale this to 5,000 requests/second?**
The request path is stateless with immutable config, so scale horizontally behind a load balancer
with multiple uvicorn workers/containers. CPU per request is tiny (O(n) over tens of models). The
bottleneck is providers: add per-provider concurrency limits and circuit breakers, and global
quotas — which need shared state (Redis, 🔭). Benchmark first (SC-009 methodology, 📋 T076).

**Q23. How would you add per-tenant budgets?**
Every routing record already carries usage and a usage-based cost; aggregate them in
PostgreSQL/Redis (🔭), and add an eligibility or pre-routing check that excludes paid models when
the budget is exhausted — as a new spec requirement with tests, preserving determinism by making
"budget state" an explicit routing input.

**Q23a. Your response shows a cost. Is it what the provider charged?**
It's the usage-based cost: the provider's reported token usage × the configured prices, ÷ 1,000,000,
in exact `Decimal` with six decimals. It's not an invoice (providers may round or discount), and
it's distinct from the *estimate* in the routing reason, which was computed before execution to
rank models. Free models always report `0.000000`, even mock models that carry synthetic prices for
tie-break tests.

**Q24. What observability would you add before production?**
Feature 002: Prometheus metrics (request rate, latency histograms, error rate by code, selections per
model/classification, token and cost counters) with bounded label sets, Langfuse traces per request
keyed by request id, and dashboards. The constitution requires it before external production traffic.

## 8. Process (Spec Kit)

**Q25. How did you use AI assistance responsibly?**
Spec-first: constitution → spec → clarify → plan → tasks → repeated `/speckit-analyze` passes that
found real issues (e.g. live tests conflicting with "tests never call real APIs"; a free-model
zero-price rule contradicting priced mock models; a planned 500 handler that would have run
outside the request context). Every change is traced to a requirement and task, gated by tests,
ruff and mypy strict, and I verified behavior myself. When implementation exposed a contradiction
(per-part token rounding vs a stored total), I stopped and had the decision made explicitly instead
of quietly picking one in code.

## 9. System design drills (practice aloud)

1. Add **semantic caching**: where in the lifecycle, cache key (normalized messages + model +
   params), privacy concerns (per-tenant isolation), invalidation, and how it interacts with
   routing records.
2. Add **policy-compliant fallback**: define an ordered fallback list per policy, re-run eligibility
   for the fallback, record both attempts, and prove with tests that a free-only client never falls
   back to paid.
3. Add **streaming**: what changes in middleware latency finalization (`http.response.start` comes
   before the body completes) and how you'd measure time-to-first-token.

## 10. Self-assessment checklist

- [ ] I can draw the layer diagram and explain the dependency rule from memory.
- [ ] I can explain every step of startup and which failures stop it.
- [ ] I can walk through eligibility steps 0–5 with the HTTP outcome of each.
- [ ] I can compute a ranking by hand for `mock-alpha`/`mock-beta`/`mock-gamma`, and verify it
      with `RoutingEngine` ([06](06-testing-and-debugging.md) §6.5).
- [ ] I can write the routing reason for a decision, character for character.
- [ ] I can explain why each of D1–D30 ([05](05-technical-decisions.md)) was chosen and its cost.
- [ ] I can debug a startup `ConfigurationError` and a 413 in VS Code.
- [ ] I can trace a chat request from the `Authorization` header to the `routing_decision` log
      line, naming each function on the way.
- [ ] I can map every error status (400–504, 500) to its cause and explain who produces it.
- [ ] I can explain the two costs (pre-routing estimate vs usage-based) and why free models are 0.
- [ ] I can state precisely what is implemented vs planned.
