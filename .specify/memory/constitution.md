<!--
Sync Impact Report
==================
Version change: 1.0.0 → 1.1.0
Bump rationale: MINOR. A conditional, time-boxed phased-adoption clause was added to Principle V
(materially expanded guidance). No principle was removed, and the production MUST requirements
for Prometheus and Langfuse are unchanged.
Approved by: project owner, 2026-12-31 (proposal:
specs/001-multi-llm-gateway-mvp/constitution-amendment-proposal.md, checklist item CHK026).

Modified principles:
- V. Observability & Cost Transparency → same title; added "Phased adoption" clause and
  extended rationale.

Added sections: none
Removed sections: none

Templates requiring updates: none (dependent templates read the constitution at runtime)

Follow-up TODOs:
- A "Gateway metrics & tracing" feature spec (Prometheus + Langfuse) MUST exist and be completed
  before any production deployment that serves external traffic.
-->

# IntelliRoute AI Constitution

IntelliRoute AI is an enterprise-grade intelligent multi-LLM gateway and model routing platform.
It dynamically routes LLM requests to the most appropriate model based on request complexity,
model capability, expected quality, cost, latency, provider availability, and enterprise policy.

## Core Principles

### I. Policy-Driven, Provider-Agnostic Routing

- Routing decisions MUST be computed from explicit, declared signals: request complexity, model
  capabilities, expected quality, estimated cost, latency, provider availability, and tenant /
  enterprise policy.
- Routing algorithms MUST be independent of any specific provider SDK; providers are reached
  only through the model-execution layer (LiteLLM).
- Routing policies, model catalogs, weights, and thresholds MUST be configuration-driven and
  changeable without code changes.
- Every routing decision MUST be deterministic for a given input + configuration snapshot and
  MUST record the reason (selected model, candidates considered, and the deciding factors).

Rationale: The gateway's core value is trustworthy, explainable model selection; hidden or
hardcoded routing logic destroys auditability and blocks enterprise adoption.

### II. Security & Tenant Isolation (NON-NEGOTIABLE)

- All incoming requests MUST be authenticated.
- Authorization and tenant-level model restrictions MUST be enforced before model selection;
  the router MUST NOT consider a model the tenant is not permitted to use.
- Fallback MUST NOT route to an unauthorized provider or model, even during outages.
- Credentials and API keys MUST come from environment/secret stores; they MUST NOT be
  hardcoded, logged, or committed. `.env` files MUST NOT be committed.
- Secrets and sensitive prompt/response content MUST NOT appear in logs, metrics labels, or
  traces unless explicitly redacted or permitted by tenant policy.

Rationale: A gateway concentrates access to every provider and every tenant's data; a single
leak or policy bypass is an enterprise-wide incident.

### III. Build on LiteLLM, Do Not Reinvent It

- LiteLLM MUST be used for model execution and provider abstraction.
- Features already provided by LiteLLM (provider adapters, request translation, basic retries,
  token/cost accounting) MUST NOT be reimplemented unless a documented gap justifies it.
- IntelliRoute's own code MUST focus on differentiated value: classification, scoring, policy
  enforcement, routing decisions, and governance.

Rationale: Duplicating mature open-source capability adds maintenance cost without adding value.

### IV. Resilience & Graceful Degradation

- Every provider call MUST have an explicit timeout.
- Provider failures, rate limits, and timeouts MUST be handled with bounded retries and
  policy-compliant fallback; unbounded retries are forbidden.
- Request handling MUST be asynchronous end-to-end on the hot path (FastAPI async, async I/O
  for Redis, PostgreSQL, and providers).
- Failure of non-critical dependencies (e.g., tracing, metrics export, cache) MUST NOT fail the
  user request; the gateway degrades and reports the degradation.
- Errors returned to clients MUST be structured, typed, and free of internal secrets.

Rationale: The gateway sits in the critical path of every AI call; its availability must
exceed that of any single provider.

### V. Observability & Cost Transparency

- Logging MUST be structured (machine-parseable, with request/correlation IDs and tenant ID).
- Prometheus metrics MUST be exposed for request rate, latency, error rate, fallback rate,
  per-model/provider usage, and estimated cost.
- LLM interactions MUST be traceable via Langfuse, respecting the redaction rules in
  Principle II.
- Each request MUST be attributable to a tenant, the selected model, the routing reason, and
  its token usage and estimated cost.
- **Phased adoption**: Pre-production releases (MVP and non-production environments) MAY defer
  Prometheus metrics and Langfuse tracing, but only if ALL of the following hold:
  1. Logs are structured, and every request-scoped entry and every response carries a request
     ID.
  2. Exactly one routing-decision record is emitted for each authenticated request. It contains
     the selected model, provider, routing reason, total and provider latency, provider
     execution status, and token usage and estimated cost when available.
  3. The routing record is designed so that metrics and tracing can be added later without
     changing routing logic.
  4. A tracked feature specification for metrics and tracing exists, and it is completed
     BEFORE any production deployment that serves external traffic.

  The Prometheus and Langfuse requirements above remain mandatory for production. This clause
  only delays them; it does not remove them.

Rationale: Cost, quality, and latency trade-offs can only be governed if they are measured. The
phased-adoption clause lets an early, single-application MVP ship with full per-request
measurement in its logs, while still guaranteeing production-grade metrics and tracing before
real traffic arrives.

### VI. Test-Backed Quality with Mocked Providers

- Business logic (classification, scoring, policy evaluation, routing, fallback) MUST have
  unit tests written or updated alongside the change.
- Tests MUST NOT call real LLM provider APIs; external LLM APIs MUST be mocked or stubbed.
- API contracts (request/response schemas) and integrations with Redis and PostgreSQL MUST be
  covered by contract/integration tests where they change.
- Tests MUST map to the feature's acceptance criteria; a feature is not done until its
  acceptance tests pass.

Rationale: Routing correctness is subtle and regressions are silent and costly; deterministic,
offline tests are the only reliable guard.

### VII. Simplicity & Modular Architecture

- Code MUST separate API (FastAPI routers), domain/business logic (routing, policy, scoring),
  and infrastructure (LiteLLM, Redis, PostgreSQL, telemetry) into distinct layers.
- Domain logic MUST NOT import web-framework or infrastructure modules directly; dependencies
  are injected.
- Components MUST be independently testable.
- Start with the simplest working solution (YAGNI). New frameworks, services, or dependencies
  MUST be justified in the plan's Complexity Tracking before adoption.

Rationale: Clear boundaries keep the router replaceable, testable, and easy to evolve as
providers and policies change.

## Technology Stack & Engineering Constraints

- **Language**: Python with full type hints on public functions; code MUST pass the project's
  configured type checker and linter.
- **API**: FastAPI (async). Request and response models MUST be defined and validated with
  Pydantic.
- **Model execution**: LiteLLM.
- **Cache / rate-limit / ephemeral state**: Redis.
- **Persistent state** (policies, tenants, model catalog, usage/audit records): PostgreSQL via
  SQLAlchemy; schema changes MUST be delivered as versioned migrations.
- **Tracing**: Langfuse. **Metrics**: Prometheus.
- **Packaging & runtime**: Docker images for deployable services; dependency management MUST
  use `uv` with a committed lockfile.
- **Testing**: pytest.
- Adding a dependency outside this stack MUST be justified in the feature plan.
- Configuration MUST be supplied via environment variables or configuration files validated by
  Pydantic settings at startup; invalid configuration MUST fail fast.

## Spec-Driven Workflow & Quality Gates

- Work follows GitHub Spec Kit: specify → (clarify) → plan → tasks → implement. Implementation
  MUST NOT begin before the specification and plan are reviewed.
- One feature is implemented at a time; changes outside the approved scope are forbidden and
  MUST be raised as a new or amended specification.
- Each plan MUST include a Constitution Check confirming compliance with Principles I–VII, and
  MUST document any justified deviation in Complexity Tracking.
- Per-feature implementation flow: review spec → review plan → identify affected modules →
  implement the smallest working change → write/update tests → run relevant tests → document
  changes and remaining limitations.
- Merge gates: tests pass, lint and type checks pass, no secrets or `.env` files in the diff,
  and reviewer confirms constitution compliance (especially Principle II).

## Governance

- This constitution supersedes all other development practices and guidance. Runtime coding
  guidance lives in `.github/skills/copilot-instructions.md` and MUST remain consistent with it.
- Amendments require a pull request that updates this file, includes a Sync Impact Report,
  states the version bump rationale, and describes any migration needed for in-flight work.
- Versioning follows semantic versioning:
  - MAJOR: backward-incompatible removal or redefinition of a principle or governance rule.
  - MINOR: a new principle or section, or materially expanded guidance.
  - PATCH: clarifications, wording, or typo fixes with no semantic change.
- Compliance review: every plan's Constitution Check and every pull request review MUST verify
  adherence. Violations MUST be fixed or explicitly justified and approved before merge.
- The constitution SHOULD be reviewed at least once per release cycle for relevance.

**Version**: 1.1.0 | **Ratified**: 2026-12-31 | **Last Amended**: 2026-12-31
