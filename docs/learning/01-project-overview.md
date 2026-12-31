# 01 — Project Overview

> **Audience**: you, the developer of IntelliRoute AI. You already know Python, HTTP APIs, and
> basic agentic-AI ideas. This guide series teaches the *actual* project — its code, tests,
> configuration and design — so you can extend and defend it without an AI assistant.
>
> **Snapshot**: written against commit `a733a4f` (Phase 6, API integration). Tasks T001–T072
> and T084–T086 are complete, except T036 part (b) (human labeling), which is pending. Phase 7
> (polish: T073–T083, T087) is next. The suite has 767 passing tests and 1 skipped test (the
> SC-004 labeling gate). Every statement below is tagged with its implementation status.

## Status legend (used in every guide)

| Tag | Meaning |
|-----|---------|
| ✅ **Implemented** | Code exists in `src/`, is covered by tests in `tests/`, and the tests pass. |
| 🟡 **Partial** | Some building blocks exist (types, schemas, hooks) but the end-to-end behavior is not wired yet. |
| 📋 **Planned (MVP)** | Specified in `specs/001-multi-llm-gateway-mvp/` and assigned to a pending task (Txxx). |
| 🔭 **Future** | Explicitly out of MVP scope (spec §Out of Scope, or deferred feature `specs/002-…`). |

---

## 1. What problem does IntelliRoute AI solve?

Teams that use several LLM providers face the same questions on every request:

1. **Which model should answer this?** A one-line greeting does not need the most expensive
   reasoning model; a 40-page contract analysis cannot go to an 8k-context model.
2. **Is the caller allowed to use that model?** Sensitive data may only go to approved models.
3. **What happens when a provider fails?** Timeouts, rate limits and 5xx errors are routine.
4. **Can we explain and audit the decision?** "Why did this request cost $0.40?" must be
   answerable from logs.

IntelliRoute AI is an **LLM gateway**: a single OpenAI-compatible HTTP endpoint that sits between
client applications and many model providers. Clients keep using the OpenAI SDK; the gateway
decides *which* configured model serves each request, enforces *who* may use *what*, executes the
call through one abstraction layer (LiteLLM), and records *why* it chose that model.

```mermaid
flowchart LR
    C1[Client app<br/>OpenAI SDK] --> GW
    C2[Internal tool] --> GW
    subgraph GW[IntelliRoute AI gateway]
        A[Auth + limits] --> R[Classify + route] --> X[Execute via LiteLLM] --> M[Routing record]
    end
    GW --> P1[OpenAI]
    GW --> P2[Anthropic]
    GW --> P3[Gemini]
    GW --> P4[Groq]
    GW --> P5[OpenRouter]
    GW --> P6[Self-hosted vLLM]
    GW --> P7[Mock provider<br/>tests & dev]
```

The key differentiator is **deterministic, explainable, policy-aware routing** (constitution
Principle I). Two identical requests from the same caller always pick the same model, and the
response says why.

## 2. The four core ideas you must be able to explain

| Idea | One-sentence explanation | Where it lives |
|------|--------------------------|----------------|
| **Classification** | Put each request into one of four buckets (simple, moderate, complex reasoning, structured extraction) using cheap, deterministic rules. | ✅ `domain/classification.py` (T031, T034); rules config ✅ `config/routing.yaml` |
| **Eligibility filtering** | Remove models the caller may not use, that lack a needed capability, that are unavailable, not configured for the bucket, or too small. | ✅ `domain/eligibility.py` (T037, T041) |
| **Ranking** | Among survivors, pick the highest priority; break ties by lower estimated cost, then by model id. | ✅ `domain/ranking.py` (T038, T042) |
| **Routing record** | One structured log event per authenticated request explaining the decision, latency and cost. | ✅ `application/records.py` (T060), emitted by `api/middleware.py`; reason text from `domain/explanation.py` |

## 3. Current implementation status (what you can run today)

| Area | Status | Evidence |
|------|--------|----------|
| Project tooling: uv, ruff, mypy strict, pytest | ✅ | `pyproject.toml`, `uv.lock` (T001–T003) |
| Package skeleton + layering rules enforced by tests | ✅ | `src/intelliroute/*/__init__.py`, `tests/unit/test_layering.py` (T004, T007) |
| Test safety net: network guard + credential clearing | ✅ | `tests/conftest.py::_network_guard`, `_isolated_environment` (T006) |
| Domain enums, entities, errors, registry, ports | ✅ | `domain/types.py`, `models.py`, `routing_types.py`, `errors.py`, `registry.py`, `ports.py` (T008–T014) |
| Environment settings | ✅ | `infrastructure/config/settings.py::Settings` (T015, T017) |
| Non-blocking JSON logging | ✅ | `infrastructure/logging.py` (T016, T018) |
| YAML configuration schemas, validation, loading, credential resolution | ✅ | `infrastructure/config/schemas.py`, `loader.py` (T019–T024); the reserved model id `auto` is rejected (spec FR-001.2) |
| Groq/OpenRouter providers, billing tiers, provider-prefix rule, free-only policies | ✅ | Amendment A1 (T084, T085); `config/models.free.yaml` |
| Request middleware: request id, 413 body limit, latency finalization, sanitized 500 for unexpected errors | ✅ | `api/middleware.py` (T026, extended by T063) |
| App factory, lifespan, `/health` endpoint | ✅ | `api/app.py`, `api/routes/health.py`, `main.py` (T027–T029) |
| API error envelope and exception handlers | ✅ | `api/schemas/errors.py` (T025), `api/errors.py` (T063) |
| Token estimation, classification, required capabilities | ✅ | `domain/tokens.py`, `classification.py`, `capabilities.py` (T030–T035) |
| Classification evaluation dataset (80 requests) and SC-004 harness | 🟡 | `tests/fixtures/classification_eval.yaml`, `tests/eval/test_classification_accuracy.py` (T036 part (a) ✅; human labeling, part (b), pending, so the accuracy gate is skipped) |
| Eligibility, ranking, routing reasons, `RoutingEngine` | ✅ | `domain/eligibility.py`, `ranking.py`, `explanation.py`, `router.py` (T037–T045; SC-003 and SC-005 tests pass) |
| Mock executor, LiteLLM executor, composite executor, retry policy | ✅ | `infrastructure/llm/*`, `application/retry.py` (T046–T053) |
| API key authentication | ✅ | `infrastructure/security/key_store.py`, `api/dependencies.py` (T054–T057) |
| `POST /v1/chat/completions`, `GET /v1/models` | ✅ | `api/routes/chat.py`, `api/routes/models.py`, `api/mappers.py`, `application/chat_service.py` (T058–T070) |
| Routing record, response metadata, usage-based cost | ✅ | `application/records.py` (T060, T071) |
| OpenAI SDK compatibility, OpenAPI contract conformance | ✅ | `tests/contract/` (T066, T067) |
| Groq / OpenRouter over HTTP with a stubbed LiteLLM | ✅ | `tests/integration/test_free_tier_providers.py` (T086) |
| Coverage audit, manual validation, docs (`README`, `docs/*.md`), Dockerfile, perf benchmark, manual smoke script | 📋 | Phase 7: T073–T083, T087 |
| Prometheus metrics, Langfuse tracing, dashboards | 🔭 | `specs/002-gateway-observability/spec.md` |
| Redis, PostgreSQL, semantic caching, ML routing, fallback/failover, streaming | 🔭 | spec §Out of Scope |

> **Practical meaning**: the MVP request path works end to end. Start the gateway with the mock
> registry, point the OpenAI SDK at it, and send `model: "auto"`: the gateway authenticates the
> key, validates the body, classifies and routes the request, executes it (mock or LiteLLM) with
> bounded retries, and returns an OpenAI-format response with an `intelliroute` metadata object,
> `X-IntelliRoute-*` headers, and one `routing_decision` log event. What remains is Phase 7:
> coverage audit, manual validation, operator docs, Docker, and the performance benchmark.

## 4. Repository map

```text
IntelliRoute_AI/
├── .specify/memory/constitution.md   # 7 non-negotiable principles (v1.1.0)
├── specs/
│   ├── 001-multi-llm-gateway-mvp/    # the active feature: spec, plan, research, data model, tasks…
│   └── 002-gateway-observability/    # deferred metrics/tracing feature (stub)
├── config/                           # shipped YAML configuration (no secrets)
│   ├── models.yaml                   # real-provider example (OpenAI declared "required")
│   ├── models.mock.yaml              # mock-only registry for local dev
│   ├── models.free.yaml              # free-tier registry (Groq/OpenRouter/Gemini + mock)
│   ├── routing.yaml                  # classification thresholds and keywords
│   └── clients.example.yaml          # placeholder hash only — no usable key is shipped
├── src/intelliroute/
│   ├── domain/                       # pure Python: types, entities, registry, ports, errors,
│   │                                 #   tokens, classification, eligibility, ranking, router
│   ├── application/                  # chat service, retry policy, routing records, outcomes
│   ├── infrastructure/               # settings, logging, YAML config, LiteLLM/mock executors,
│   │                                 #   API key store
│   └── api/                          # app factory, middleware, auth, mappers, errors, routes,
│                                     #   schemas
├── tests/                            # unit / integration / contract / eval / perf
├── docs/learning/                    # ← these guides
├── pyproject.toml, uv.lock           # uv-managed dependencies and tool config
└── .env.example                      # every INTELLIROUTE_* setting + provider key names
```

The full planned tree is in `specs/001-multi-llm-gateway-mvp/plan.md` §Project Structure.

## 5. How Spec Kit artifacts relate to the code

```mermaid
flowchart TD
    CON[constitution.md<br/>principles I–VII] --> SPEC
    SPEC[spec.md<br/>FR/NFR/SC + user stories] --> PLAN[plan.md<br/>architecture, layers]
    SPEC --> DM[data-model.md<br/>entities + constraints]
    PLAN --> RES[research.md<br/>decisions R1–R24]
    SPEC --> CONTR[contracts/<br/>openapi.yaml, configuration.md]
    PLAN --> TASKS[tasks.md<br/>T001–T087]
    DM --> TASKS
    TASKS --> CODE[src/ + tests/]
    CHK[checklists/gateway.md<br/>requirement quality] -.reviews.-> SPEC
```

Read them in this order when you need the *why* behind a line of code:

1. **The code** tells you *what* happens.
2. **`tasks.md`** tells you which task produced it and what it had to prove (search for the file
   name).
3. **`data-model.md`** gives the exact field constraints (e.g. `ModelDefinition.priorities` must be
   0–1000).
4. **`research.md`** (R1–R24) gives the decision, the rationale, and rejected alternatives.
5. **`spec.md`** gives the requirement ID (FR-005.2, NFR-010, …) you cite in reviews.
6. **`constitution.md`** gives the non-negotiable rule behind it.

## 6. Run it yourself (5 minutes)

```powershell
cd C:\Development\IntelliRoute_AI
$env:UV_PROJECT_ENVIRONMENT = "proj_venv"     # never let uv create .venv
uv sync --frozen                               # reproduce the locked environment
uv run pytest -q                               # 767 passed + 1 skipped, no network, no keys
uv run ruff check . ; uv run mypy src          # quality gates
```

Start the gateway with the mock registry (see `specs/.../quickstart.md` §2 for creating your own
`config/clients.local.yaml` with a generated key hash):

```powershell
# .env contains INTELLIROUTE_MODELS_FILE=config/models.mock.yaml
#               INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml
uv run uvicorn intelliroute.main:app --port 8000
curl.exe -i http://127.0.0.1:8000/health
```

Expected: `200 {"status":"ok","models_total":15,"models_available":15,"version":"0.1.0"}` plus an
`x-intelliroute-request-id` header, and a JSON `config_loaded` log line on startup.

Now a real chat completion (replace `<your key>` with the plaintext key whose hash you put in
`clients.local.yaml`; never paste a real key into these guides):

```powershell
curl.exe -s http://127.0.0.1:8000/v1/chat/completions `
  -H "Authorization: Bearer <your key>" -H "Content-Type: application/json" `
  -d '{\"model\":\"auto\",\"messages\":[{\"role\":\"user\",\"content\":\"Capital of France?\"}]}'
```

The mock model echoes the prompt. Look at `intelliroute.routing_reason` in the body, the
`x-intelliroute-model` header, and the `routing_decision` line in the gateway log. Or use the
OpenAI SDK:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="<your key>")
reply = client.chat.completions.create(model="auto", messages=[{"role": "user", "content": "hi"}])
print(reply.model, reply.choices[0].message.content, reply.model_extra["intelliroute"])
```

## 7. Glossary (project-specific meanings)

| Term | Meaning in this project |
|------|-------------------------|
| **Policy** | A string label (e.g. `general`, `free-dev`) linking clients to models. A client may use a model if their policy sets intersect. |
| **Free-only policy** | A policy listed in `free_only_policies`; only `billing: free` models may allow it (FR-010.5). |
| **Availability** | Fixed at startup: `enabled`, `disabled_in_config`, or `credentials_missing` (`AvailabilityReason`). |
| **Provider model** | The LiteLLM model string, e.g. `groq/llama-3.1-8b-instant`. Must start with the provider's prefix (FR-006.4). Never exposed to clients. |
| **Public model id** | `ModelDefinition.model_id`, e.g. `groq-llama-fast`. What clients send in `"model"`. The value `auto` is reserved for automatic routing, so no model may use it. |
| **Routing reason** | The one-line, deterministic explanation built by `domain/explanation.py::build_reason` (data-model §2.8). |
| **Evaluation dataset** | `tests/fixtures/classification_eval.yaml`: 80 synthetic requests used to measure classification (SC-004) and routing safety (SC-005). |
| **Routing record** | The per-request audit event `routing_decision` (FR-007). |
| **Composition root** | `api/app.py::create_app` — the only place that reads `Settings` and wires objects. |
| **Execution lifecycle** | One `ProviderRequest` object per HTTP request, reused by every retry attempt of that request (research R11). |
| **Usage-based cost** | `estimated_cost_usd` in the response and record: actual token usage × prices, `0.000000` for free models. Different from the *pre-routing* estimate in the routing reason. |
| **Port** | A `Protocol` in `domain/ports.py` (`ModelExecutor`, `Clock`) that infrastructure implements. |
| **Mock behavior** | Deterministic simulated provider outcome (`echo`, `timeout`, `rate_limited`, …) used by tests. |

## 8. Suggested learning path through these guides

1. This overview → 2. [System architecture](02-system-architecture.md) → 3.
[Codebase walkthrough](03-codebase-walkthrough.md) with the code open side by side → 4.
[Request lifecycle](04-request-lifecycle.md) (debug it live) → 5.
[Technical decisions](05-technical-decisions.md) → 6. [Testing and debugging](06-testing-and-debugging.md)
→ 7. [Interview preparation](07-interview-preparation.md).

## 9. Exercises

1. **Trace a requirement**: pick `FR-010.5` in `spec.md`. Find (a) the data-model constraint,
   (b) the task that implemented it, (c) the function that enforces it, (d) the test that proves
   it. *(Answer: data-model §3.2; T084; `ModelsFile._cross_entry_rules` in `schemas.py`;
   `test_paid_model_on_free_only_policy_is_rejected` in `test_config_schemas.py`.)*
2. **Status audit**: for each ✅ row in §3 added by Phases 5–6, find the test file that proves
   it (hint: [06](06-testing-and-debugging.md) §2). For each 📋 row, open `tasks.md` and write
   down what Phase 7 must deliver. This is your roadmap.
3. **Change a number, predict the effect**: set `INTELLIROUTE_MAX_REQUEST_BYTES=10` in `.env`,
   restart, and send `curl.exe -X POST -d "0123456789AB" http://127.0.0.1:8000/health`.
   Predict the status code before running it, then explain why authentication never ran.
