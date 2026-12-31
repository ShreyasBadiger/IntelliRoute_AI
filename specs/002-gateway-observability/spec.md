# Feature Specification: Gateway Metrics and Distributed Tracing

**Feature Branch**: `002-gateway-observability` (not created yet; this feature is deferred)

**Created**: 2026-12-31

**Status**: Stub — Deferred. This is **not** the active Spec Kit feature; `.specify/feature.json`
still points to `specs/001-multi-llm-gateway-mvp`.

**Input**: User description: "Create a tracked future feature specification stub for IntelliRoute
AI observability. Feature: Gateway Metrics and Distributed Tracing. Future implementation scope:
Prometheus metrics, Langfuse LLM tracing, request-level observability, model selection metrics,
token usage monitoring, provider latency monitoring, routing decision traces, failure rate
monitoring, cost tracking, Grafana dashboards. This feature is explicitly deferred from the MVP."

> **This is a specification stub.** It records the agreed scope and the constraints the
> constitution places on it. Requirements marked *provisional* are refined when the feature is
> activated (see [Activation Procedure](#activation-procedure)). Requirements marked
> *constitution-mandated* can't be dropped during refinement.

## Feature Overview

The MVP ([feature 001](../001-multi-llm-gateway-mvp/spec.md)) ships with structured JSON logs and
one routing-decision record per authenticated request. Prometheus metrics and Langfuse tracing are
deferred under the phased-adoption clause of
[constitution v1.1.0 Principle V](../../.specify/memory/constitution.md). This feature delivers
them: production-grade metrics, LLM tracing, and dashboards that let operators monitor and govern
the gateway's cost, quality, and latency trade-offs.

Earlier documents called this feature "Gateway metrics & tracing". The constitution v1.1.0 Sync
Impact Report comment still uses that informal name. "Gateway Metrics and Distributed Tracing" is
the canonical name.

### Why this stub exists (governance)

Constitution v1.1.0 Principle V lets a pre-production release defer Prometheus and Langfuse only if
four conditions hold. Condition 4 is:

> A tracked feature specification for metrics and tracing exists, and it is completed BEFORE any
> production deployment that serves external traffic.

This document is that tracked specification. Its existence is a pre-implementation gate for
feature 001 (see 001 [tasks.md](../001-multi-llm-gateway-mvp/tasks.md), *Pre-Implementation
Gates*, G1).

### Production gate

**This feature MUST be completed before any IntelliRoute AI deployment that serves external
traffic.** Until then, the gateway may run only in pre-production environments.

### Business objectives

- **BO-1**: Give operators real-time visibility into gateway health, failures, and provider
  performance.
- **BO-2**: Make every routing decision traceable end to end, for troubleshooting and audit.
- **BO-3**: Make token usage and estimated cost visible per client, model, and provider, so cost
  can be governed.
- **BO-4**: Provide the measurements that future cost-aware, latency-aware, and evaluation-driven
  routing features will depend on.

## User Scenarios & Testing *(mandatory)*

**Actors**: the **Platform Operator** (monitors and troubleshoots), the **Platform
Administrator** (tunes routing configuration), and the **Cost Owner** (governs spend).

*All scenarios below are provisional and are refined on activation.*

### User Story 1 - Monitor gateway health and failure rates (Priority: P1)

The operator watches request rate, latency, and failure rate, broken down by outcome, model, and
provider, and spots problems as they happen.

**Why this priority**: This is the core production-readiness capability required by constitution
Principle V.

**Independent Test**: Using mock providers, send a scripted mix of requests with known outcomes
(success and each error code), then compare the reported metrics with the known outcomes.

**Acceptance Scenarios**:

1. **Given** a scripted run with known outcomes, **When** the metrics are collected, **Then** the
   request counts per execution status, error code, selected model, and provider exactly match
   the run.
2. **Given** provider failures and same-model retries, **When** the metrics are collected,
   **Then** the failure counts and retry-attempt counts per provider match the run.
3. **Given** any metrics output, **When** it is inspected, **Then** no label contains prompt
   text, API keys, key hashes, request identifiers, or other unbounded values.

---

### User Story 2 - Trace an individual request end to end (Priority: P1)

Starting from a request identifier reported by a client, the operator opens that request's trace
and sees the routing decision, each provider attempt with its latency and outcome, token usage,
and estimated cost.

**Why this priority**: Required by constitution Principle V ("LLM interactions MUST be
traceable"). It is also the main troubleshooting tool.

**Independent Test**: Send successful, retried, and failed requests through mock providers, then
look up each trace by its request identifier.

**Acceptance Scenarios**:

1. **Given** a successful authenticated request, **When** its trace is looked up by request
   identifier, **Then** exactly one trace exists, containing the routing decision and one step
   per provider attempt.
2. **Given** a request that succeeded after a retry, **When** its trace is inspected, **Then** it
   shows 2 provider attempts, each with its outcome and latency.
3. **Given** a request that failed before execution (for example 422 or 503), **When** its trace
   is inspected, **Then** it shows the routing outcome and no provider step.
4. **Given** default settings, **When** any trace is inspected, **Then** it contains no
   credentials and no prompt or response content (see FR-013).
5. **Given** the tracing backend is unreachable, **When** clients send requests, **Then** every
   request is served normally and the gateway reports that tracing is degraded.

---

### User Story 3 - Monitor token usage and cost (Priority: P2)

The cost owner sees token usage and estimated cost over time, per client, model, and provider.

**Why this priority**: Cost transparency is half of constitution Principle V.

**Independent Test**: After a scripted run, compare the reported token and cost totals with the
sum of the run's routing records.

**Acceptance Scenarios**:

1. **Given** a scripted run, **When** the cost totals are compared with the sum of the routing
   records' estimated costs, **Then** they match within the tolerance in SC-002.
2. **Given** responses where the provider reported no token usage, **When** the metrics are
   inspected, **Then** those requests are counted separately rather than silently treated as
   zero tokens or zero cost.

---

### User Story 4 - Analyze model-selection behavior (Priority: P2)

The administrator sees how requests are classified, which models are selected and why (deciding
factor), and which exclusion reasons occur most often, in order to tune routing configuration.

**Why this priority**: Needed to govern and improve routing. Depends on the US1 metrics
foundation.

**Independent Test**: Route the feature 001 evaluation dataset through mock providers and compare
the selection metrics with the routing records.

**Acceptance Scenarios**:

1. **Given** a run over the evaluation dataset, **When** the selection metrics are inspected,
   **Then** the counts per classification, selected model, deciding factor, and exclusion reason
   match the routing records.
2. **Given** routing-failure outcomes (`no_available_models`, `unsupported_capability`,
   `no_eligible_model`, `model_not_found`), **When** the metrics are inspected, **Then** each
   outcome is counted under its own code.

---

### User Story 5 - Use ready-made dashboards (Priority: P3)

The operator provisions dashboards from the repository and immediately sees gateway overview,
model-selection, provider, and cost views.

**Why this priority**: Makes US1–US4 easy to use, but depends on them.

**Independent Test**: Provision the dashboards from their version-controlled definitions into an
empty dashboard environment, run scripted traffic, and confirm that every panel shows data.

**Acceptance Scenarios**:

1. **Given** an empty dashboard environment, **When** the dashboards are provisioned from the
   repository, **Then** they load with no manual edits.
2. **Given** scripted traffic, **When** the dashboards are viewed, **Then** every panel shows
   data for its metric family.

---

### Edge Cases

- **Tracing or metrics backend unavailable or slow**: requests are never failed or noticeably
  delayed (constitution Principle IV). Telemetry is buffered with a bound or dropped, and dropped
  telemetry is counted.
- **Authentication failures (401)**: counted in failure metrics without any client identity
  (none is known). No trace is created, which matches feature 001, where unauthenticated requests
  produce no routing record.
- **No traffic, or traffic right after startup**: metrics are exposed with zero values. No errors.
- **Label cardinality**: per-client and per-model labels are bounded by configuration. Request
  identifiers, the client-supplied `user` field, and free text are never labels.
- **Provider reported no usage**: no tokens or cost are counted for that request; it is counted
  under "usage unavailable".
- **Prices change between restarts**: cost is computed with the prices loaded when the request
  was served, using the same computation as feature 001.
- **Policy-restricted models**: counts of restricted models may appear only in operator-facing
  telemetry, never in any client-facing response (001 FR-005.5).
- **Fallback**: the MVP has no fallback (001 FR-009.4). The fallback-rate metric reports zero
  until a failover feature exists.

## Requirements *(mandatory)*

### Functional Requirements

**Metrics** (Prometheus)

- **FR-001** *(constitution-mandated)*: System MUST expose Prometheus metrics for request rate,
  latency, error rate, fallback rate, per-model and per-provider usage, and estimated cost
  (constitution Principle V).
- **FR-002** *(provisional)*: Failure-rate metrics MUST be broken down by error code, execution
  status, provider, and provider execution status (the values defined in 001 FR-007.1). Retry
  attempts MUST be counted separately from fallbacks.
- **FR-003** *(provisional)*: Model-selection metrics MUST count requests per classification,
  selected model, deciding factor, and exclusion reason.
- **FR-004** *(provisional)*: Token-usage metrics MUST count prompt, completion, and total tokens
  per model, provider, and client, and MUST count responses without usage data separately.
- **FR-005** *(provisional)*: Latency metrics MUST record the distribution of total gateway
  latency, provider latency per provider and model, and gateway overhead. They MUST use exactly
  the definitions from feature 001 (001 FR-007.5, SC-009; data-model §2.11):
  - `latency_ms`: measured by the request middleware, from the request reaching the application
    until the response is prepared, so it covers authentication, validation, classification,
    model selection, response assembly, and normal logging;
  - `provider_latency_ms`: the provider-execution phase, all attempts plus retry waits;
  - `overhead_ms` = `latency_ms` − `provider_latency_ms`.

  The final write of the routing record, and recording these metrics, are excluded from the
  measurement. Metric values come from the finalized routing record, not from separate timers.
- **FR-006** *(provisional)*: Cost metrics MUST accumulate estimated cost in USD per client,
  model, and provider. They MUST use the same cost computation as the routing record
  (001 FR-005.7, FR-007.1) and be labeled as estimates.
- **FR-007** *(provisional)*: Metric labels MUST take values only from bounded, configured sets
  (models, providers, clients, classifications, codes, statuses).
- **FR-008** *(provisional)*: Access to the metrics endpoint MUST be restricted.
  [NEEDS CLARIFICATION: exposure model — a separate internal port, an authenticated endpoint, or a
  network-level restriction only?]

**Tracing** (Langfuse)

- **FR-009** *(constitution-mandated)*: Every authenticated request's LLM interaction MUST be
  traceable via Langfuse, respecting the redaction rules of constitution Principle II.
- **FR-010** *(provisional)*: Each authenticated request MUST produce exactly one trace that can
  be found by the gateway's request identifier.
- **FR-011** *(provisional)*: Each trace MUST record the routing decision:
  - classification and matched rules;
  - required capabilities;
  - candidate and exclusion counts by reason, including the operator-only restricted count;
  - deciding factor, selected model, and routing reason;
  - outcome status.
- **FR-012** *(provisional)*: Each trace MUST record one step per provider attempt, with provider,
  model, latency, provider execution status, provider status code, and token usage when available.
- **FR-013** *(constitution-mandated + clarification)*: Traces MUST NOT contain secrets, API keys,
  or key hashes. Traces and metric labels MUST NOT contain the client-supplied `user` value (001
  FR-001.9). Prompt and response content MUST be excluded by default. [NEEDS CLARIFICATION:
  may prompt and response content be captured when a client's policy explicitly permits it, as
  constitution Principle II allows, and if so, how is that permission configured?]
- **FR-014** *(provisional)*: Where Langfuse runs, and where trace data is stored, MUST be
  defined. [NEEDS CLARIFICATION: Langfuse Cloud or self-hosted Langfuse, and in which region or
  network?]
- **FR-015** *(provisional)*: When a client sends standard trace-context headers, the gateway's
  trace SHOULD be linkable to the client's own trace.

**Request-level observability and correlation**

- **FR-016** *(provisional)*: The request identifier MUST be the shared key across the response
  header, every log entry, the routing record, and the trace, so an operator can go from a
  client-reported identifier to all of that request's telemetry.

**Dashboards** (Grafana)

- **FR-017** *(provisional)*: Dashboards MUST be delivered as version-controlled definitions
  covering at least: Gateway Overview, Model Selection, Providers (latency and failures), and Cost
  & Tokens.

**Cross-cutting constraints**

- **FR-018** *(constitution-mandated)*: A failure of the metrics or tracing systems MUST NOT fail
  a user request. The gateway degrades and reports the degradation (constitution Principle IV).
- **FR-019** *(constitution-mandated)*: Observability MUST NOT change routing decisions or
  determinism. Telemetry is derived from the routing record, and no routing logic changes
  (constitution Principle I; 001 FR-005.4, NFR-014).
- **FR-020** *(provisional)*: Observability MUST be configurable through environment-based
  settings (on or off, endpoints, sampling if any). Langfuse credentials MUST come only from the
  environment or a secret store (constitution Principle II; 001 FR-010.3).

### Key Entities

- **Metric family**: a named measurement (counter or distribution) with a bounded label set.
- **Trace**: the record of one authenticated request, keyed by request identifier.
- **Trace step**: one stage within a trace (the routing decision, or one provider attempt).
- **Dashboard definition**: a version-controlled dashboard and its panels.
- **Routing record** (from feature 001, data-model §2.11): the source of all request-level
  telemetry.

## Success Criteria *(mandatory)*

*Provisional; finalized on activation.*

### Measurable Outcomes

- **SC-001**: 100% of authenticated requests in a scripted run produce exactly one trace that can
  be found by request identifier. 0 traces are produced for unauthenticated requests.
- **SC-002**: For a scripted run with known outcomes, the counts in every metric family match the
  routing records with 0 discrepancies, and cost totals match within 0.1%.
- **SC-003**: Automated tests find 0 occurrences of prompt markers, response content, API keys,
  key hashes, or provider credentials in metrics output or traces under default settings.
- **SC-004**: With the tracing backend unreachable, 0 user requests fail, and the gateway reports
  degraded tracing.
- **SC-005**: With observability enabled, feature 001's overhead benchmark still passes: p95 of
  the middleware-finalized `overhead_ms` ≤ 50 ms, measured with the 001 SC-009 method (research
  R20) and the same boundary.
- **SC-006**: Enabling observability changes 0 routing decisions across the feature 001
  evaluation dataset.
- **SC-007**: Dashboards provision from the repository with 0 manual edits, and every panel shows
  data after a scripted run.
- **SC-008**: A change in traffic is visible to operators within 60 seconds.

## Assumptions

- Feature 001 is merged before this feature starts. Its routing record is the single source of
  request telemetry.
- The MVP serves a single organization. `client_id` serves as the tenant identifier that
  constitution Principle V requires.
- Prometheus collects metrics by scraping the gateway. The Prometheus and Grafana servers are run
  by the platform, not by this feature. A local development stack may be provided for testing.
- Prometheus client and Langfuse libraries are part of the constitution's technology stack, so
  adopting them needs no extra justification.
- Costs are estimates based on registry prices, not invoices.

## Dependencies

- **Constitution v1.1.0**: Principles I (determinism), II (redaction and secrets), IV
  (degradation), and V (observability, phased adoption).
- **Feature 001**: FR-007 (routing metadata), FR-005.7 (cost computation), NFR-014 (designed for
  future integration), and data-model §2.11 (`RoutingRecord`).
- **External services**: a Langfuse instance (see FR-014), a Prometheus server, and Grafana.

## Out of Scope (proposed)

- Alerting rules and on-call integration.
- A log aggregation or search platform.
- Kubernetes deployment (a separate future feature).
- Multi-tenant billing and invoicing.
- Quality and evaluation scoring, and evaluation-driven routing.
- Latency- or cost-adaptive routing that uses these metrics (separate future features).
- Storing routing records in PostgreSQL.

## Activation Procedure

1. Merge feature 001 into `main`.
2. Create the branch `002-gateway-observability` from `main`.
3. Make this the active feature: set `.specify/feature.json` to
   `{"feature_directory": "specs/002-gateway-observability"}`.
4. Run `/speckit-clarify` to resolve the three open questions (FR-008, FR-013, FR-014), and
   confirm or revise the provisional requirements.
5. Run `/speckit-plan`, then `/speckit-tasks`, then `/speckit-implement`.
6. Complete and verify this feature **before** any production deployment that serves external
   traffic (constitution v1.1.0 Principle V, condition 4).
