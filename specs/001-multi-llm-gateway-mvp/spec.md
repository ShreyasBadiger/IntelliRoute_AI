# Feature Specification: Intelligent Multi-LLM Gateway MVP

**Feature Branch**: `001-multi-llm-gateway-mvp`

**Created**: 2026-12-31

**Status**: Draft

**Input**: User description: "Feature: Intelligent Multi-LLM Gateway MVP — Build the first functional
version of IntelliRoute AI, an intelligent multi-LLM gateway that automatically selects the most
appropriate language model for each incoming request (unified OpenAI-compatible chat API, API-key
authentication, configurable model registry, rule-based request classification, eligibility
filtering, deterministic explainable model selection, multi-provider execution, routing metadata,
structured errors, unit and integration tests)."

## Feature Overview

IntelliRoute AI gives client applications a single chat-completion endpoint in place of many
separate LLM provider integrations. For each request, the gateway authenticates the caller,
classifies the request, filters the registered models down to those that are eligible, picks one
deterministically, runs the request against that model's provider, and returns the provider's
answer in the widely adopted OpenAI-compatible format, along with an explanation of why that model
was chosen.

### Business Objectives

- **BO-1**: Let application teams use multiple LLM providers through one interface without
  managing provider credentials, SDKs, or model selection themselves.
- **BO-2**: Route each request to a model that fits its complexity and required capabilities,
  avoiding over-use of expensive models for simple requests.
- **BO-3**: Give platform owners central, configuration-driven control over which models exist,
  their priority, and which callers may use them.
- **BO-4**: Make every routing decision explainable and auditable, as a foundation for future
  cost-, latency-, and quality-aware routing.

## Clarifications

### Session 2026-12-31

- Q: How is routing priority defined in the model registry? → A: Each model has a priority for
  each classification it is suitable for. A model with no priority for a classification is not
  eligible for that classification.
- Q: How should routing metadata be returned to clients on successful responses? → A: Both. Key
  values go in response headers, and the full routing decision goes in an extra `intelliroute`
  field in the response body.
- Q: How should client API keys be stored in configuration? → A: Only a SHA-256 hash of each key
  is configured. Incoming keys are hashed and compared in constant time.
- Q: Should the gateway retry the same model after a temporary provider failure? → A: At most 1
  retry on the same model, only for temporary errors (timeout, rate limit, provider 5xx). The
  retry count is configurable from 0 to 2. The gateway never switches to another model or
  provider. *(Superseded by the "analysis remediation decisions" session below: connection
  errors are now also retryable, with a default of 2 retries, exponential backoff, and a total
  request deadline.)*
- Q: Which special request features does the MVP support end to end? → A: Text and structured
  output are fully supported. Tool definitions and images are detected for routing (only models
  with `tool_calling` / `vision` are eligible) and passed through to the provider unchanged.
  Tool-call responses are returned without processing; the gateway never runs tools itself.
  *(Amended by the "analysis remediation decisions" session below: image inputs are limited by a
  configurable maximum whose default is 0, so image requests are rejected unless an
  administrator enables them.)*

### Session 2026-12-31 (checklist conflict resolution)

- Q: What is returned when the registry is empty or no model is available? → A: HTTP 503 with
  code `no_available_models`. HTTP 422 `unsupported_capability` is reserved for authenticated
  requests whose required capabilities can't be satisfied by the configured models the caller is
  authorized to use.
- Q: What happens when a client explicitly requests a model that doesn't exist? → A: HTTP 404
  `model_not_found`. A model the caller isn't authorized to use gets the identical response, and no
  client-facing response reveals that restricted models exist or how many there are.
- Q: What observability does the MVP require, given constitution Principle V? → A: Mandatory:
  structured logging, request identifiers, routing-decision metadata, execution latency, and
  provider execution status. Prometheus and Langfuse are deferred to a later development phase
  under the phased-adoption clause of constitution v1.1.0 Principle V (amendment approved
  2026-12-31; see [constitution-amendment-proposal.md](./constitution-amendment-proposal.md)).
  Production observability remains a long-term requirement: metrics and tracing must be
  delivered before any production deployment.
- Q: How are missing provider credentials handled? → A: Invalid configuration fails validation.
  Each provider's credentials are declared `required` or `optional` (default `optional`). A
  missing *required* credential fails startup. A missing *optional* credential makes the affected
  models unavailable. Mock providers never need credentials.

### Session 2026-12-31 (owner confirmation of HTTP error semantics)

- Q: What does each routing-failure status mean? → A: Confirmed by the project owner:
  - **503 `no_available_models`**: no models are configured, or none is available.
  - **422 `unsupported_capability`**: no configured model the caller is authorized to use
    supports the required capability.
  - **503 `no_eligible_model`**: authorized models support the required capability, but none is
    currently eligible to serve the request. Within the approved FR-005.2 pipeline, "not
    currently eligible" means unavailable, not configured for the request's classification, or
    too small a context window.
  - **403 `no_eligible_model`**: during automatic routing, the caller is not authorized to use
    any model.
  - **404 `model_not_found`**: an explicitly requested model doesn't exist, or its existence
    must not be disclosed to this caller.

### Session 2026-12-31 (analysis remediation decisions)

Decisions approved by the project owner after `/speckit-analyze`:

- Q: Which provider failures are retried, and how? → A: Retryable: connection errors, timeouts,
  rate-limit errors, and retryable provider 5xx errors. Not retryable: authentication and
  authorization failures, invalid requests, unsupported capabilities, and permanent provider
  errors. At most 2 retries after the initial attempt, with exponential backoff, honoring
  `Retry-After` when available, all within a configurable total request deadline. Only one retry
  mechanism exists: LiteLLM's own retries stay disabled (FR-006.3, FR-009.4).
- Q: How is gateway overhead measured for SC-009? → A: The request middleware measures the whole
  request, from arrival until the response is prepared: authentication, validation,
  classification, model selection, response assembly, and normal logging. It excludes external
  provider time and the final routing-record write itself. The application layer may assemble
  routing metadata, but the middleware finalizes the latency after the response is prepared
  (SC-009, FR-007.5).
- Q: What request-size limits apply? → A: Configurable, with these defaults: request body
  1 MB, 256 messages, 0 image attachments. Oversized bodies get HTTP 413; too many messages or
  images get the structured 400 validation error (FR-001.8).
- Q: How is the client-supplied `user` field handled? → A: It may be forwarded to the selected
  provider, but it never appears in application logs, routing metadata, or error responses
  (FR-001.9).
- Q: How strong must API keys be, and is key rotation in scope? → A: At least 128 bits of
  cryptographic randomness (FR-002.5). Key rotation stays out of MVP scope.
- Q: What identifies the tenant in logs? → A: `client_id` serves as the tenant identifier for
  the single-organization MVP (constitution Principle V; plan Complexity Tracking).

### Session 2026-12-31 (final analysis remediation)

Decisions approved by the project owner after the third `/speckit-analyze`:

- Q: In what order are size, authentication, and JSON parsing checked? → A: Body-size limit
  (413), then authentication (401), then JSON parsing and schema validation (400). A missing or
  invalid key with malformed JSON gets 401. A valid key with malformed JSON gets 400 and a
  routing record (FR-002.2, FR-009.2). (Refined in the Phase 7 session: a body streamed without
  an honest `Content-Length` is counted while it is read, after authentication.)
- Q: Where is the "no usable example credential" rule applied? → A: To shipped configuration and
  user-facing documentation (`config/`, `docs/`, `README.md`, `quickstart.md`). Isolated
  test-only keys are allowed in `tests/conftest.py` and `tests/fixtures/clients.test.yaml`
  (FR-002.5).
- Q: What does "transient error" mean? → A: The same category as "retryable error" (FR-009.4).
  This spec uses "retryable"; "transient" remains in enum and mock-behavior names.

### Session 2026-12-31 (Amendment A1: free-tier providers)

Controlled amendment approved by the project owner: free-tier LLM APIs for portfolio development.

- Q: Which providers are added? → A: GroqCloud (`groq`) and OpenRouter (`openrouter`), alongside
  OpenAI, Anthropic, Google Gemini, self-hosted vLLM, and mock. All are executed through LiteLLM
  (FR-003.3, FR-006.1).
- Q: How are model capabilities and identifiers set for these providers? → A: Per model, in
  configuration, using the provider's actual model identifier. No capability is inferred from the
  provider; a model supports only the capabilities its entry declares (FR-003.4).
- Q: How is automatic use of paid models prevented? → A: Each model is labeled `billing: free` or
  `billing: paid` (default `paid`, except `mock`, which is always free). Usage policies listed in
  `free_only_policies` may only be attached to free models; startup fails otherwise. A client
  whose policies are all free-only can therefore never be routed to a paid model, even when every
  free model is unavailable; it gets the usual 503/422 instead. Granting a client a policy that
  covers paid models is the explicit authorization. The gateway never falls back from one model
  to another (FR-005.2, FR-009.4, Out of Scope), so no runtime path can switch a free request to
  a paid model (FR-010.5).
- Q: Can a model's configured provider and its provider model string disagree? → A: No
  (owner-approved 2026-12-31). The provider model string must start with that provider's LiteLLM
  prefix, so a credential is never sent to a different vendor. The rule is checked when the
  configuration is loaded at startup, and a violation stops startup (FR-006.4, FR-009.3).
- Q: Are prices, availability, and rate limits built in? → A: No. Prices come only from model
  configuration, availability only from configuration and credentials, and provider rate limits
  are handled only reactively through 429 and `Retry-After` (FR-009.4, FR-010.6).
- Q: Are live provider tests part of the automated suite? → A: No. No automated test ever calls a
  real provider (constitution Principle VI; NFR-010). Real free-tier checks are done only with the
  standalone manual script `scripts/live_smoke.py`. It is not a test: pytest never collects it,
  CI never runs it, and it runs only when a developer invokes it explicitly with
  `--confirm-live`. It calls only `billing: free` models through a client limited to free-only
  policies, sends a few synthetic requests one at a time, never prints credentials, and fails
  safely when credentials are missing (owner-approved 2026-12-31, analysis finding C1, Option A).

### Session 2026-12-31 (Phase 6 readiness decisions)

Owner-approved answers to the Phase 6 readiness analysis (findings H1, M1, L3, L4).

- Q: What happens when an unexpected internal error occurs while a request is being handled? →
  A: The request middleware handles it inside the request lifecycle (H1, option A). If no
  response has started, the client gets a sanitized HTTP 500 `internal_error` envelope with the
  request id header, and an authenticated request produces exactly one routing record with
  status `internal_error`. Only safe metadata (exception class name, whether the response had
  started) is logged; never the exception message, credentials, or request content. If the
  response has already started, nothing more is sent, the already-finalized record is emitted
  once, and the failure is logged with the same safe metadata. The 413 body limit is unaffected
  (FR-009.2, FR-009.5).
- Q: How is the cost in response metadata and routing records calculated? → A: From reported
  usage, with exact decimal arithmetic: (prompt tokens × input price + completion tokens × output
  price) ÷ 1,000,000, shown with exactly six decimal places. It is distinct from the pre-routing
  estimate in the routing reason (FR-005.7). Models with `billing: free`, including mock models
  that carry synthetic prices for ranking tests, always report `0.000000`, because they never
  incur charges (FR-007.1, FR-010.5).
- Q: Which `Authorization` header formats are accepted? → A: The `Bearer` scheme in any letter
  case, exactly one space, then a non-empty key with no whitespace. Anything else is a 401
  (FR-002.1).
- Q: Where do a chat response's `id` and `created` come from? → A: `id` is the provider's
  response id when it supplies a non-empty one, otherwise `chatcmpl-` followed by the 26
  characters of the request id after its `req_` prefix. `created` is the gateway's wall-clock
  time, in Unix seconds, when the response is assembled (FR-008.1).

### Session 2026-12-31 (Phase 7 readiness decisions)

Owner-approved answers to the Phase 7 readiness analysis (findings C1, C2, M1, M2, H3, H4, M5,
L1, L2).

- Q: Does an authenticated request whose body is rejected with 413 get a routing record? → A: Yes
  (C1, option A). A body with an honest oversized `Content-Length` is still rejected before
  authentication, with no record. A body without one is counted as it is read; when it passes
  the limit after authentication succeeded, the middleware emits exactly one minimal routing
  record with status `invalid_request`. Authentication still runs before the body is read, the
  body is still never read past the limit, and nothing is buffered before authentication
  (FR-001.8, FR-007.1).
- Q: How does the server's own logging stay structured and non-blocking? → A: Uvicorn's access
  log is disabled, and Uvicorn's own loggers are routed into the gateway's asynchronous JSON
  pipeline. Request-scoped events come only from the gateway, with `request_id` and, after
  authentication, `client_id` (C2; FR-007.5).
- Q: How is the gateway started? → A: With `python -m intelliroute` (M1, option A), which reads
  `Settings` (including `INTELLIROUTE_HOST` and `INTELLIROUTE_PORT`) and starts Uvicorn with
  access logging disabled. The same command is used in development and in the container
  (NFR-013).
- Q: What do unknown paths and unsupported HTTP methods return? → A: The gateway error envelope
  with the framework's status kept: 404 or 405, `code` `invalid_request`, `type`
  `invalid_request_error`, `param` null, and the `request_id` (M2; FR-009.2).
- Q: What counts as SC-004 acceptance evidence? → A: An executed holdout measurement on the
  human-labeled, frozen dataset that meets both thresholds. A skipped accuracy test is not a
  pass. If it fails, tuning uses only the development half, the failure is recorded, and the
  holdout is measured again only in a new evaluation cycle approved by the product owner (H3).
- Q: How is the SC-009 benchmark run and judged? → A: The gateway runs in its own Uvicorn
  subprocess with mock models only; the load generator runs separately; every routing record is
  captured from the JSON log and counted, and dropped log records fail the run. The p95 gate
  applies only on the reference hardware; elsewhere results are diagnostic (H4).
- Q: How is Python 3.11 support verified when developers use newer Pythons? → A: By running the
  full automated suite once under Python 3.11 in an isolated container or CI environment, never
  by changing the developer's environment (M5; NFR-001).
- Q: Should the generated API documentation pages be served in production? → A: They are served
  by default and switched off with `INTELLIROUTE_DOCS_ENABLED=false`, which production
  deployments should set. `contracts/openapi.yaml` stays the authoritative contract; the
  generated pages are informational (L1, option B; FR-001.7).
- Q: Does each `GET /v1/models` entry include OpenAI's `created` field? → A: Yes: the gateway's
  startup time in Unix seconds, the same for every model and stable until restart (L2, option B;
  FR-001.5).

## User Scenarios & Testing *(mandatory)*

**Actors**

- **Client Application Developer**: integrates an application with the gateway and sends chat
  requests using an issued API key.
- **Platform Administrator**: registers and maintains models, routing priorities, usage policies,
  and API keys through configuration.
- **Platform Operator**: monitors gateway behavior and investigates routing decisions and failures.

### User Story 1 - Send a chat request through the unified gateway (Priority: P1)

A client application developer sends a standard OpenAI-compatible chat-completion request to the
gateway with a valid API key and asks for automatic routing. The gateway picks a suitable model,
runs the request, and returns the model's reply in the same response format the developer would
get from an OpenAI-compatible service, plus routing details.

**Why this priority**: This is the core value of the product. Without a working end-to-end path,
no other capability matters.

**Independent Test**: Configure one model that uses a mocked provider, send a valid authenticated
request, and confirm that a well-formed OpenAI-compatible response comes back with routing details.

**Acceptance Scenarios**:

1. **Given** a valid API key and at least one available, eligible model, **When** the client sends
   a well-formed chat request asking for automatic routing, **Then** the gateway returns a success
   response in OpenAI-compatible chat-completion format containing the model's reply.
2. **Given** a successful request, **When** the response is returned, **Then** the `intelliroute`
   body field includes a unique request identifier, the selected model, the provider, the request
   classification, and a human-readable routing reason, and the matching `X-IntelliRoute-*`
   headers are present.
3. **Given** a successful request where the provider reports token usage, **When** the response is
   returned, **Then** the prompt, completion, and total token counts are included.
4. **Given** a client that names a specific registered model instead of asking for automatic
   routing, **When** that model is available and the caller is allowed to use it, **Then** the
   gateway runs the request on that exact model and states in the routing reason that the client
   requested it.
5. **Given** a running gateway, **When** the unauthenticated health endpoint is called, **Then**
   it reports `ok` (or `degraded` when no model is available) with the configured and available
   model counts and no model identifiers (FR-001.4).
6. **Given** an authenticated client, **When** it lists models, **Then** only the models it is
   authorized to use are returned, with no credential references, provider endpoints, or provider
   model strings, and restricted models are neither listed nor counted (FR-001.5).

---

### User Story 2 - Protect the gateway with API key authentication (Priority: P1)

The platform administrator issues API keys to client applications. The gateway accepts only
requests with a valid key and rejects all others before any classification, routing, or provider
call happens.

**Why this priority**: The constitution makes security non-negotiable (Principle II). The gateway
must not expose provider access to unauthenticated callers, even in an MVP.

**Independent Test**: Send requests with no key, a malformed key, a revoked or unknown key, and a
valid key. Confirm that only the valid key reaches routing and that no provider is called for the
others.

**Acceptance Scenarios**:

1. **Given** a request without an API key, **When** it reaches the gateway, **Then** the gateway
   rejects it with an authentication error and calls no provider.
2. **Given** a request with an unknown or disabled API key, **When** it reaches the gateway,
   **Then** the gateway rejects it with an authentication error and calls no provider.
3. **Given** any rejected request, **When** the rejection is logged, **Then** the log contains no
   part of the submitted key or its hash and contains no prompt content.
4. **Given** a configured key hash, **When** a request presents the matching plaintext key,
   **Then** the request is authenticated as the associated client.
5. **Given** a presented key shorter than 22 characters, **When** it reaches the gateway,
   **Then** it is rejected with the same authentication error as an unknown key, without a hash
   lookup (FR-002.5).
6. **Given** a request with a missing or invalid API key and a malformed JSON body, **When** it
   reaches the gateway, **Then** the gateway returns 401, because authentication runs before the
   body is parsed.

---

### User Story 3 - Route each request to the most appropriate eligible model (Priority: P1)

When a client asks for automatic routing, the gateway classifies the request as simple, moderate,
complex reasoning, or structured extraction. It works out which capabilities the request needs,
keeps only the models that are available, have those capabilities, have a large enough context
window, and are allowed for this caller's usage policies, and then picks one model using a fixed,
deterministic ordering. The decision is explained in plain language.

**Why this priority**: Intelligent selection is what sets IntelliRoute apart from a simple proxy.

**Independent Test**: Load a registry of several mocked models with different capabilities,
priorities, availability, and policies. Send representative requests of each classification and
confirm that the selected model and routing reason match the expected outcome every time.

**Acceptance Scenarios**:

1. **Given** a single user message with no reasoning or extraction keywords, no structured-output
   setting, no tools or images, and an estimated input below the moderate threshold (default 300
   tokens), **When** it is classified, **Then** it is labeled *simple*.
2. **Given** a request that explicitly asks for structured output (for example, a JSON response
   format or a schema/extraction instruction), **When** it is classified, **Then** it is labeled
   *structured extraction* and only models with the structured-output capability are considered.
3. **Given** a request without a structured-output signal whose user messages contain a configured
   reasoning keyword (for example "analyze", "compare", "step by step", or "prove"), **or** whose
   estimated input is at least the complex threshold (default 2,000 tokens), **or** which has at
   least the complex turn threshold (default 8 user messages), **When** it is classified, **Then**
   it is labeled *complex reasoning*.
4. **Given** a request that matches no complex or structured rule but has an estimated input of at
   least 300 tokens, at least 3 user messages, tool definitions, or image content, **When** it is
   classified, **Then** it is labeled *moderate*.
5. **Given** a system or developer message containing a reasoning keyword and a user message
   without one, **When** the request is classified, **Then** the keyword in the system or
   developer message does not affect the classification.
6. **Given** several eligible models, **When** the gateway selects one, **Then** it picks the
   model with the highest configured routing priority for the request's classification. Ties are
   broken first by lower estimated cost and then by model identifier in alphabetical order.
7. **Given** the same request, the same caller, and the same configuration, **When** the request
   is routed repeatedly, or the models are listed in a different order in the configuration file,
   **Then** the same model is selected every time.
8. **Given** a model that is marked unavailable, **When** routing runs, **Then** that model is
   never selected.
9. **Given** a model whose allowed usage policies do not include any policy granted to the
   caller's API key, **When** routing runs, **Then** that model is never selected and is not
   mentioned or counted in any client-facing response.
10. **Given** a request whose estimated input plus reserved output exceeds a model's context
    window, **When** routing runs, **Then** that model is excluded.
11. **Given** any routing decision, **When** the routing reason is inspected, **Then** it states
    the classification, the capabilities required, how many authorized candidates were considered
    and excluded (with the reason category for each exclusion), and why the selected model won.
12. **Given** a model that has no routing priority for the request's classification, **When**
    routing runs, **Then** that model is excluded with the reason "not configured for
    classification".

---

### User Story 4 - Manage models through configuration (Priority: P2)

The platform administrator adds, changes, disables, or reprioritizes models by editing
configuration, without changing the gateway's routing logic. Invalid configuration is caught
before the gateway starts serving traffic.

**Why this priority**: Configuration-driven control is required by the constitution
(Principle I), but the end-to-end path (P1 stories) has to exist before it is useful.

**Independent Test**: Start the gateway with configuration A and observe its routing. Change only
the configuration (for example, add a model or swap priorities), restart, and observe the changed
routing without any code change. Separately, start with a deliberately invalid configuration and
confirm the gateway refuses to start and reports the problem.

**Acceptance Scenarios**:

1. **Given** a new model entry added to configuration, **When** the gateway restarts, **Then**
   the model can be selected by routing with no code change.
2. **Given** a model entry marked unavailable in configuration, **When** the gateway restarts,
   **Then** routing no longer selects it.
3. **Given** a configuration with a missing required field, a duplicate model identifier, a
   negative price, a non-positive context window, an unknown capability or provider, or a routing
   priority for an unknown classification,
   **When** the gateway starts, **Then** startup fails with an error that names the offending
   model entry and field.
4. **Given** model configuration that references provider credentials, **When** the configuration
   is loaded, **Then** the credentials are read from the environment or a secret store and never
   from literal values in the model configuration.
5. **Given** a provider whose credentials are declared `required` and an enabled model of that
   provider whose credential environment variable is unset or empty, **When** the gateway starts,
   **Then** startup fails with an error naming the provider, the model, and the variable name
   (never a value).
6. **Given** a provider whose credentials are declared `optional` (or not declared) and a missing
   credential, **When** the gateway starts, **Then** startup succeeds and the affected models are
   unavailable with reason `credentials_missing`.
7. **Given** a configuration containing only mock-provider models and no provider credentials in
   the environment, **When** the gateway starts, **Then** startup succeeds and every enabled mock
   model is available.
8. **Given** Groq and OpenRouter models declared in configuration with optional credentials and
   no `GROQ_API_KEY` or `OPENROUTER_API_KEY` set, **When** the gateway starts, **Then** startup
   succeeds and those models are unavailable with reason `credentials_missing`; when the
   variables are set, they become available with no code change (FR-003.3, FR-010.4).
9. **Given** a client whose usage policies are all listed in `free_only_policies`, **When** every
   free model it may use is unavailable, **Then** the request is never routed to a paid model and
   fails with the existing routing errors (FR-005.2, FR-010.5):
   - 503 `no_eligible_model` when the client's authorized models exist but none is available,
     even though other models (paid ones included) are available in the registry;
   - 503 `no_available_models` when no model in the entire registry is available (step 0).
10. **Given** a paid model that lists a free-only policy, or a model whose provider model string
    doesn't start with its provider's prefix, **When** the gateway starts, **Then** startup fails
    naming the model entry and field (FR-006.4, FR-010.5).

---

### User Story 5 - Receive structured, meaningful errors (Priority: P2)

When something goes wrong, the client developer gets a consistent, machine-readable error that
says what happened and whether retrying might help. Internal details and secrets are never exposed.

**Why this priority**: Predictable errors make integration easier and are required for
resilience (constitution Principle IV).

**Independent Test**: Trigger each error scenario in FR-009.2 (invalid key, invalid request,
oversized body, too many messages or images, unknown model, unsupported capability, no
authorized model, no eligible model, no available models, provider timeout, provider failure)
using mocked providers, and confirm the HTTP status, error code, and message for each.

**Acceptance Scenarios**:

1. **Given** a malformed request (for example, missing messages, an empty message list, or an
   invalid role), **When** it is submitted, **Then** the gateway returns an invalid-request error
   that identifies the offending field.
2. **Given** a request that needs a capability (or combination of capabilities) that no configured
   model the caller is authorized to use supports, **When** it is routed, **Then** the gateway
   returns HTTP 422 `unsupported_capability` naming the required capabilities that can't be
   satisfied.
3. **Given** authorized models that support the required capabilities but are all excluded
   (unavailable, not configured for the classification, or too small a context window), **When**
   the request is routed, **Then** the gateway returns HTTP 503 `no_eligible_model`, summarizing
   the exclusion reasons and counting only models the caller is authorized to use.
4. **Given** a registry with no models, or with no available models, **When** an authenticated,
   valid request is routed, **Then** the gateway returns HTTP 503 `no_available_models`.
5. **Given** a request that explicitly names a model that doesn't exist, or one the caller isn't
   authorized to use, **When** it is routed, **Then** the gateway returns HTTP 404
   `model_not_found`, and the two responses are identical apart from the request identifier.
6. **Given** a provider that times out on every attempt, **When** the request is executed,
   **Then** the gateway retries the same model up to the configured retry count (default 2, so
   up to 3 attempts) with exponential backoff, stops no later than the total request deadline,
   returns a provider-timeout error, and never tries another model or provider.
7. **Given** a provider that returns a non-retryable error (for example, an authentication,
   authorization, or invalid-request error), **When** the request is executed, **Then** the
   gateway does not retry and returns a provider-execution error without passing on the
   provider's raw internal details or credentials.
8. **Given** a provider that fails once with a retryable error (connection error, timeout, rate
   limit, or retryable 5xx) and then succeeds, **When** the request is executed with retries
   enabled, **Then** the client receives a successful response and the routing metadata records
   2 attempts.
9. **Given** any error response, **When** it is returned, **Then** it follows an OpenAI-compatible
   error structure with an error type, a human-readable message, and the request identifier.
10. **Given** a rate-limited provider response with a `Retry-After` value longer than the time
    left before the total request deadline, **When** the request is executed, **Then** the
    gateway doesn't wait or retry, and returns the provider error immediately.
11. **Given** a request body larger than the configured maximum (default 1 MB), **When** it is
    submitted, **Then** the gateway returns HTTP 413 `payload_too_large` without parsing the body.
12. **Given** a request with more messages than the configured maximum (default 256), or more
    image attachments than the configured maximum (default 0), **When** it is submitted by an
    authenticated client, **Then** the gateway returns HTTP 400 `invalid_request` with `param`
    identifying the offending field.
13. **Given** an authenticated client that sends a malformed JSON body, **When** it is submitted,
    **Then** the gateway returns HTTP 400 `invalid_request` (with `param` null and no submitted
    content echoed), and a routing record with status `invalid_request` is emitted.

---

### User Story 6 - Inspect routing metadata for every request (Priority: P3)

The platform operator can see, for every request (successful or failed), the request identifier,
selected model, provider, classification, routing reason, execution latency, token usage when
available, and final execution status, so they can troubleshoot and audit routing.

**Why this priority**: Operational visibility is essential (constitution Principle V), but it
builds on the routing and error flows above.

**Independent Test**: Send a mix of successful and failing requests through mocked providers and
confirm that each produces exactly one structured routing record with all required fields.

**Acceptance Scenarios**:

1. **Given** any request that passes authentication, **When** processing completes, **Then**
   exactly one structured routing record is emitted with all required metadata fields.
2. **Given** a request that fails before a model is selected, **When** the routing record is
   emitted, **Then** the selected model and provider are recorded as empty and the status reflects
   the failure category.
3. **Given** any routing record, **When** it is inspected, **Then** it contains no API key, no
   provider credential, and no prompt or response content.
4. **Given** requests carrying a unique client-supplied `user` value, on both success and failure
   paths, **When** the provider request, logs, routing metadata, response headers, and error
   responses are inspected, **Then** the value appears only in the request forwarded to the
   provider (FR-001.9).
5. **Given** any authenticated request, **When** its routing record is emitted, **Then** the
   record includes the client identifier, the total gateway latency, the provider latency, and the
   gateway overhead, as finalized by the middleware after the response was prepared (FR-007.5).

---

### Edge Cases

- **Empty or whitespace-only user content**: rejected as an invalid request.
- **Request exceeding every authorized model's context window**: HTTP 503 `no_eligible_model`,
  naming the context-window exclusion.
- **Client asks for a specific model that is unknown or not authorized for the caller**: HTTP 404
  `model_not_found`, with identical responses for both cases. If the model is authorized but
  unavailable or too small for the request: HTTP 503 `no_eligible_model`. If it lacks a required
  capability: HTTP 422 `unsupported_capability`. The gateway never silently swaps in a different
  model.
- **Request matches rules for more than one classification** (for example, structured output plus
  reasoning keywords): a fixed precedence applies — structured extraction → complex reasoning →
  moderate → simple. The choice is recorded in the routing reason.
- **Empty registry (zero models configured), or every model unavailable**: the gateway starts if
  the configuration is otherwise valid; `/health` reports `degraded`; every authenticated, valid
  chat request gets HTTP 503 `no_available_models`, regardless of the capabilities it needs.
- **Caller authorized for no models at all** (valid configuration, FR-010.7): automatic routing
  gets HTTP 403 `no_eligible_model`, without naming or counting any models. An explicit model
  request gets 404 `model_not_found`, and `GET /v1/models` returns an empty list. The request
  fails closed and is never routed to a model the caller isn't authorized for.
- **Optional provider credentials missing for a configured model**: that model is unavailable
  (reason `credentials_missing`), and the exclusion is reported in routing metadata rather than as
  an unhandled failure at execution time.
- **Required provider credentials missing**: startup fails (see FR-010.4).
- **Provider returns no token usage**: token usage is recorded as unavailable. The request still
  succeeds.
- **Provider returns a malformed or empty response**: treated as a provider-execution error.
- **Client asks for streaming, or for more than one choice (`n` > 1)**: rejected with HTTP 400
  `invalid_request_error` explaining that the parameter isn't supported in this version.
- **Request includes tool definitions or images**: routed only to models with `tool_calling` or
  `vision`. If no authorized model supports the needed capability, HTTP 422
  `unsupported_capability` is returned. If an authorized model supports it but is excluded for
  another reason, HTTP 503 `no_eligible_model` is returned. A tool-call response is returned to
  the client unchanged. Image routing applies only when an administrator raises the image limit
  above its default of 0 (FR-001.8); with the default, any image part is rejected with HTTP 400
  before routing.
- **Request body over the size limit (default 1 MB)**: HTTP 413 `payload_too_large`, and the body
  is never read past the limit. When the declared `Content-Length` is over the limit, the
  rejection happens before authentication: no routing record, and the `request_rejected` log
  event has no client identity. A body sent without an honest `Content-Length` is counted as it
  is read, which happens after authentication: an authenticated request then gets exactly one
  minimal routing record with status `invalid_request`, and its `request_rejected` event carries
  the client identifier. Body content is never logged.
- **Unknown path or unsupported HTTP method**: HTTP 404 or 405 in the gateway error envelope
  (FR-009.2), with no authentication and no routing record.
- **More messages than the limit (default 256)**: HTTP 400 `invalid_request`, `param` = `messages`.
- **Provider asks the gateway to wait (`Retry-After`) longer than the time left before the
  deadline**: no retry; the provider error is returned at once (FR-009.4).
- **Same request sent repeatedly**: the same model is selected each time (determinism).
- **Request includes fields outside the supported parameter set (FR-001.6)**: they are ignored
  and not forwarded to the provider, and they don't cause an error.

## Requirements *(mandatory)*

### Functional Requirements

**FR-001 — Unified LLM Gateway**

- **FR-001.1**: System MUST expose a single chat-completion endpoint that accepts requests in the
  OpenAI-compatible chat-completion format (a model field, a list of role/content messages, and
  optional generation parameters).
- **FR-001.2**: System MUST treat a model value of `auto` as a request for automatic routing.
  `auto` is therefore a reserved identifier: no configured model may use it as its `id`, and a
  configuration that does is rejected at startup (FR-010.2).
- **FR-001.3**: System MUST treat any other model value as an explicit request for that registered
  model. The eligibility rules in FR-005.2 apply, except the classification-priority rule (the
  client chose the model). The model is never substituted.
- **FR-001.4**: System MUST provide an unauthenticated health endpoint that reports whether the
  gateway is ready to serve requests (`ok`, or `degraded` when no model is available) and the
  number of configured and available models, without model identifiers.
- **FR-001.5**: System MUST provide an authenticated model-list endpoint (`GET /v1/models`) that
  returns only the models the caller is authorized to use, with each model's public identifier,
  provider, capabilities, context window, prices, billing tier (FR-010.5), availability, and
  routing priorities. It MUST NOT return or count restricted models, and MUST NOT return
  credential references, provider endpoints, or provider model strings. A caller authorized for
  no model gets an empty list. Each entry includes OpenAI's `created` field, set to the gateway's
  startup time in Unix seconds (the same for every model, stable until restart).
- **FR-001.6**: The supported request parameter set is: `model`, `messages`, `temperature`,
  `top_p`, `max_tokens`, `max_completion_tokens`, `stop`, `n` (only the value 1), `seed`,
  `user`, `presence_penalty`, `frequency_penalty`, `response_format`, `tools`, `tool_choice`, and
  `stream` (only `false`).
  - Supported parameters MUST be validated and forwarded to the provider.
  - `stream: true` and `n` > 1 MUST be rejected with HTTP 400.
  - Any other field MUST be ignored and not forwarded.
  - Accepted message roles are `system`, `developer`, `user`, `assistant`, and `tool`.
- **FR-001.7**: API compatibility scope: the gateway MUST conform to the non-streaming OpenAI Chat
  Completions API (`POST /v1/chat/completions`), the OpenAI model-list format (`GET /v1/models`),
  and the OpenAI error envelope. Conformance is limited to the fields defined in
  [contracts/openapi.yaml](./contracts/openapi.yaml), which is the authoritative compatibility
  contract. OpenAI's public API reference as of 2026-12-31 is the baseline. Compatibility is
  demonstrated by using an unmodified release of the official OpenAI Python SDK as a client
  (pinned in the lockfile). Other OpenAI endpoints are out of scope. The framework-generated
  documentation (`/docs`, `/redoc`, `/openapi.json`) is informational, may differ from the
  contract, and is served only when `INTELLIROUTE_DOCS_ENABLED` is true (the default);
  production deployments SHOULD set it to false.
- **FR-001.8**: Request-size limits. Each limit MUST be configurable through environment-based
  settings, with these defaults:

  | Limit | Default | When exceeded |
  |-------|---------|---------------|
  | HTTP request body | 1 MB (1,048,576 bytes) | HTTP 413 `payload_too_large`. Checked before the body is parsed, and no more than the limit is ever read. An oversized declared `Content-Length` is rejected before authentication; a body without one is counted while it is read, after authentication, and an authenticated request rejected this way gets one minimal routing record (FR-007.1). |
  | Messages per request | 256 | HTTP 400 `invalid_request`, `param` = `messages` |
  | Image attachments (`image_url` parts) per request | 0 | HTTP 400 `invalid_request`, `param` = the first offending content part |

  The default image limit of 0 means image inputs are rejected unless an administrator raises the
  limit. When the limit is above 0, images are routed and passed through as described in FR-005.1
  and FR-008.3.
- **FR-001.9**: The client-supplied `user` field MAY be forwarded unchanged to the selected
  provider. Its value MUST NOT appear in application logs, routing metadata (records, the
  `intelliroute` body field, or `X-IntelliRoute-*` headers), or error responses, including
  validation errors about that field.

**FR-002 — API Authentication**

- **FR-002.1**: System MUST require an API key on every request to every endpoint except the
  health endpoint and, when enabled, the informational documentation pages (FR-001.7), supplied
  as a bearer credential: an `Authorization` header whose value is the
  scheme `Bearer` (any letter case), exactly one space, and a non-empty key containing no
  whitespace. Any other form is treated as a missing key. A request that matches no endpoint gets
  404 or 405 (FR-009.2) without authentication.
- **FR-002.2**: System MUST reject requests with a missing, unknown, or disabled key with an
  authentication error before classification, routing, or any provider call. All three cases MUST
  return an identical response body, apart from the request identifier, so a caller can't tell
  whether a key exists. (The only check that runs earlier is the request-body size limit,
  FR-001.8: a body whose declared length is over the limit gets HTTP 413 whatever its
  credentials. The JSON body is parsed and
  validated only **after** authentication, so a missing or invalid key gets 401 even when the
  body is malformed.)
- **FR-002.3**: Each API key MUST be associated with a client identifier and a set of granted
  usage policies.
- **FR-002.4**: The gateway MUST store only SHA-256 hashes of client API keys, never the keys
  themselves. The hashes are supplied through environment-based configuration or a secret store.
  An incoming key is hashed and compared to the configured hashes in constant time. Plaintext
  keys MUST NOT be stored, configured, or logged by the gateway; logs may include only the client
  identifier.
- **FR-002.5**: API keys MUST contain at least 128 bits of cryptographic randomness, generated
  with a cryptographically secure random generator. The documented key-generation procedure MUST
  meet this requirement.
  - **No usable example key**: shipped application configuration and user-facing documentation
    (`config/`, `docs/`, `README.md`, and `quickstart.md`) MUST NOT contain a usable key.
  - **Test-only keys** are permitted only in `tests/conftest.py` and
    `tests/fixtures/clients.test.yaml`. They MUST be isolated to test configuration, MUST NOT
    authenticate against any live deployment, MUST NOT grant access to real providers, and MUST
    NOT be production credentials.
  - **Runtime safeguard**: the gateway stores only hashes, so it can't measure entropy. It MUST
    reject any presented key shorter than 22 characters (the length of 128 bits in URL-safe
    base64) with the standard authentication error, without a hash lookup.

  API key rotation is out of MVP scope.

**FR-003 — Model Registry**

- **FR-003.1**: System MUST maintain a registry of models, where each entry contains:
  - model identifier (unique);
  - provider name;
  - supported capabilities;
  - context window size (in tokens);
  - input token price;
  - output token price;
  - availability status;
  - routing priorities: one integer per classification the model is suitable for (higher means
    preferred; valid values 0–1000, as defined in data-model §2.1). Leaving out a classification means the model is not eligible for it;
  - allowed usage policies;
  - billing tier: `free` or `paid` (FR-010.5).
- **FR-003.2**: System MUST support at least these capability labels: `chat`, `structured_output`,
  `tool_calling`, `vision`, `advanced_reasoning`, and `long_context`.
- **FR-003.3**: System MUST support at least these provider names: OpenAI, Anthropic, Google
  Gemini, GroqCloud (`groq`), OpenRouter (`openrouter`), and self-hosted vLLM, plus a mock
  provider for local testing. Any of them can be added, removed, or disabled through model
  configuration alone, with no change to routing logic (FR-010.1).
- **FR-003.4**: Each model entry MUST use the provider's actual model identifier and declare its
  own capabilities. The system MUST NOT infer capabilities, prices, or availability from the
  provider: two models from the same provider can support different capabilities.

**FR-004 — Request Classification**

- **FR-004.1**: System MUST classify every automatically routed request into exactly one of:
  *simple*, *moderate*, *complex reasoning*, or *structured extraction*.
- **FR-004.2**: Classification MUST be deterministic and rule-based. It uses only these inputs:

  | Input | Definition |
  |-------|------------|
  | Estimated input tokens | The estimate from FR-005.7, over **all** messages (every role), including images. |
  | Turn count | The number of `user`-role messages. |
  | Structured-output signal | `response_format.type` is `json_object` or `json_schema`. |
  | Extraction keywords / reasoning keywords | Configured phrases found in the text content of **`user`-role messages only**. Matching is case-insensitive, on whole words or phrases (word boundaries), and English only in the MVP. Text in `system`, `developer`, `assistant`, and `tool` messages never matches keywords. |
  | Tools present | `tools` is non-empty. |
  | Images present | Any message contains an `image_url` content part. |

  Nothing else (time, caller identity, previous requests, provider state) may affect
  classification.
- **FR-004.3**: Classification thresholds and keyword lists MUST be configurable. The defaults
  are:
  - moderate threshold: 300 estimated input tokens or 3 turns;
  - complex threshold: 2,000 estimated input tokens or 8 turns;
  - long-context threshold: 32,000 estimated input tokens;
  - keyword lists as shipped in the default routing configuration.
- **FR-004.4**: When more than one classification matches, System MUST apply this precedence:
  structured extraction → complex reasoning → moderate → simple.
- **FR-004.5**: The classification rules MUST be:

  | Classification | Matches when |
  |----------------|--------------|
  | *structured extraction* | structured-output signal **or** any extraction keyword |
  | *complex reasoning* | any reasoning keyword **or** estimated input ≥ complex token threshold **or** turns ≥ complex turn threshold |
  | *moderate* | estimated input ≥ moderate token threshold **or** turns ≥ moderate turn threshold **or** tools present **or** images present |
  | *simple* | none of the above |

  The routing reason MUST list the rules that matched.

**FR-005 — Intelligent Model Selection**

- **FR-005.1**: System MUST determine the capabilities a request requires from its classification
  and content:
  - `chat` is always required.
  - Structured extraction requires `structured_output`.
  - Complex reasoning requires `advanced_reasoning`.
  - Tool definitions require `tool_calling`.
  - Image content requires `vision`.
  - Estimated input tokens at or above the long-context threshold require `long_context`.

  The mapping from classification to required capabilities MUST be configurable.
- **FR-005.2**: System MUST evaluate models in this fixed order. Each excluded model records the
  reason for the first step that rejected it. The step at which no candidates remain determines
  the outcome:

  | Step | Rule | If no candidates remain |
  |------|------|-------------------------|
  | 0 | **Global availability**: the registry has at least one available model. | HTTP 503 `no_available_models` |
  | 1 | **Authorization**: keep models whose allowed usage policies intersect the caller's granted policies. For an explicit request, the named model must exist and be authorized. | Explicit: HTTP 404 `model_not_found`. Automatic: HTTP 403 `no_eligible_model`. |
  | 2 | **Capability**: keep models that have every required capability. | HTTP 422 `unsupported_capability` |
  | 3 | **Availability**: keep available models. | HTTP 503 `no_eligible_model` |
  | 4 | **Classification**: keep models with a routing priority for the request's classification (automatic routing only). | HTTP 503 `no_eligible_model` |
  | 5 | **Context window**: keep models whose context window ≥ estimated input tokens + reserved output tokens (FR-005.7). | HTTP 503 `no_eligible_model` |

  Availability is fixed at startup (FR-010.4) and does not change while the gateway is running.
- **FR-005.3**: From the remaining eligible models, System MUST pick the one with the highest
  routing priority for the classification. Ties MUST be broken by lower estimated request cost,
  then by model identifier in ascending alphabetical order. Explicit requests skip ranking.
- **FR-005.4**: Selection MUST be deterministic. It depends only on the request content, the
  caller's granted policies, and the configuration loaded at startup. For identical inputs it MUST
  produce identical selections and identical routing reasons, regardless of:
  - the order of models in the configuration file;
  - wall-clock time and concurrency;
  - previous requests.

  Model identifiers are unique, so the ranking is a total order and ties can't remain.
- **FR-005.5**: System MUST produce a routing reason that names the classification and matched
  rules, the required capabilities, the number of authorized candidates considered, the number
  excluded per exclusion category (steps 2–5), and the deciding factor (priority, cost tie-break,
  identifier tie-break, single candidate, or explicit client request). Client-facing reasons and
  errors MUST NOT name, count, or otherwise reveal models the caller is not authorized to use.
- **FR-005.6**: Routing logic MUST be independent of the provider-execution mechanism, so it can be
  tested without running any model.
- **FR-005.7**: Context-length estimation MUST be deterministic and provider-independent:
  - **Estimated input tokens** = for each text content part, ⌈characters ÷ 4⌉; plus 4 tokens per
    message; plus 85 tokens per image part.
  - **Reserved output tokens** = `max_completion_tokens` if present, otherwise `max_tokens`,
    otherwise the configurable default output reserve (default 1,024).
  - **Estimated request cost** (USD) = (estimated input tokens × input price + reserved output
    tokens × output price) ÷ 1,000,000. Prices are in USD per 1 million tokens. The calculation
    uses exact decimal arithmetic, with no floating-point conversion; ranking compares the exact
    values, and only displayed costs are rounded (data-model §2.8).

**FR-006 — Multi-Provider Integration**

- **FR-006.1**: System MUST run the selected model's request through a single provider-abstraction
  layer (LiteLLM) that supports OpenAI, Anthropic, Google Gemini, GroqCloud, OpenRouter, and
  self-hosted vLLM-served models. Model selection happens before, and independently of, this
  layer.
- **FR-006.2**: System MUST provide a mock provider that needs no credentials or network access
  and returns deterministic responses, including token usage. Each mock model is configured with
  exactly one behavior:
  - `echo`: success; the content is the text of the **last `user`-role message**, with its text
    parts joined by `"\n"` in their original order. It is an empty string when the request has
    no user message, or when the last user message has no text parts (for example, only
    images);
  - `fixed`: success with configured content (an empty string when none is configured);
  - `timeout`: always times out;
  - `connection_error`: always fails with a connection error (retryable);
  - `transient`: always fails with a retryable provider error, so retries are exhausted;
  - `rate_limited`: always fails with a rate-limit error, with an optional configured
    `Retry-After` value;
  - `error`: always fails with a permanent error;
  - `transient_then_success`: the **first attempt of each request** fails with a retryable
    error, and the next retry of the same request succeeds with `echo` content. Each request has
    its own state, so independent and concurrent requests never affect each other (research
    R11);
  - `no_usage`: success (`echo` content) without usage data;
  - `malformed`: returns a malformed response.

  Successful mock responses report deterministic token usage, computed with the FR-005.7
  heuristic and no tokenizer:
  - `prompt_tokens` = the FR-005.7 estimated input tokens over all request messages;
  - `completion_tokens` = ⌈characters in the response content ÷ 4⌉;
  - `total_tokens` = `prompt_tokens` + `completion_tokens`.

  A configurable artificial latency is also supported, which simulates slow responses. Together
  these let every success and error flow in this spec be tested without real provider
  credentials.
- **FR-006.3**: Provider execution MUST be bounded in time:
  - **Per-attempt timeout**: each attempt is limited by the model's configured timeout (default
    30 s), capped by the time left before the total request deadline.
  - **Total request deadline**: configurable, default 60 s, measured from when the gateway
    received the request. All provider attempts and retry waits MUST finish within it; a retry
    whose wait would end at or after the deadline is not started (FR-009.4).
  - The deadline therefore bounds how long a client waits for a response, apart from the small
    processing time after provider execution ends.
- **FR-006.4**: Provider integration MUST be configuration-driven and provider-neutral above the
  execution layer:
  - A model's provider model string MUST start with its provider's LiteLLM prefix (`openai/`,
    `anthropic/`, `gemini/`, `groq/`, `openrouter/`, `hosted_vllm/` for vLLM, `mock/` for mock),
    so each credential is only ever sent to the vendor it belongs to. The rule is validated when
    the configuration is loaded at startup, for every model entry, enabled or disabled. A
    mismatch fails startup with an error that names the file, entry index, model id, field
    (`provider_model`), and expected prefix, but never the configured value (FR-009.3). The
    prefix is the part before the first `/`, compared exactly (case-sensitive); the rest of the
    string is the provider's own model identifier and is passed to LiteLLM unchanged.
  - Classification, eligibility, ranking, and policy evaluation MUST NOT contain
    provider-specific rules; the provider only selects the executor and the credential variable.
  - The selected model is never replaced by another model during execution: retries stay on the
    same model, and there is no fallback or failover (FR-009.4, Out of Scope).

**FR-007 — Routing Metadata**

- **FR-007.1**: For every authenticated request, System MUST capture:
  - request identifier;
  - client identifier;
  - selected model;
  - provider;
  - request classification;
  - routing reason;
  - execution latency: total gateway latency, provider latency, and gateway overhead (defined in
    FR-007.5);
  - token usage when available;
  - number of provider attempts;
  - provider execution status: the outcome of the final provider attempt (`succeeded`,
    `timeout`, `transient_error`, `permanent_error`, `malformed_response`, or `not_executed`),
    plus the provider's HTTP status code when available;
  - estimated cost when token usage is available: (prompt tokens × input price + completion
    tokens × output price) ÷ 1,000,000 in exact decimal arithmetic, serialized with exactly six
    decimal places. This usage-based cost is distinct from the pre-routing estimate shown in the
    routing reason (FR-005.7). Models with `billing: free` always report `0.000000`; that
    includes mock models, whose synthetic prices only exercise cost ranking (FR-010.5);
  - execution status (`success`, `invalid_request`, `model_not_found`, `unsupported_capability`,
    `no_eligible_model`, `no_available_models`, `provider_timeout`, `provider_error`,
    `internal_error`).

  "Every authenticated request" includes one rejected with 413 after authentication (a body
  without an honest `Content-Length`, FR-001.8): it gets a minimal record with status
  `invalid_request` and the fields not yet known left out.
- **FR-007.2**: Routing metadata MUST be emitted as a structured log record.
- **FR-007.3**: System MUST return routing metadata to the client in two ways:
  - **Headers** on every response that passed authentication, successful or failed:
    `X-IntelliRoute-Request-Id`, `X-IntelliRoute-Model`, `X-IntelliRoute-Provider`, and
    `X-IntelliRoute-Classification`. A header is left out when its value is not known.
  - **Body field** on successful responses: an extra top-level `intelliroute` object holding the
    request identifier, selected model, provider, classification, required capabilities, routing
    reason, latency, and estimated cost. Because the body is built before the response is
    finished, its latency value covers the request only up to response assembly. The
    authoritative total is the value the middleware writes to the routing record (FR-007.5).

  Standard OpenAI-compatible fields MUST NOT be changed or removed, so existing
  OpenAI-compatible clients keep working without changes.

  **Reserved gateway namespace** (collision avoidance): the response body field `intelliroute`
  (on chat completions, and on each model entry of `GET /v1/models`) and every HTTP header named
  `X-IntelliRoute-*` are reserved and owned by the gateway.
  - All gateway additions MUST live only under these names. No other non-standard field or
    header may be added to an OpenAI-compatible response.
  - The gateway MUST NOT copy provider- or client-supplied values into these names; their
    contents are set only by the gateway.
  - A request field named `intelliroute` is treated like any other unsupported field: ignored
    and not forwarded (FR-001.6).
  - The compatibility baseline (FR-001.7, contracts/openapi.yaml) defines no standard field or
    header with these names. If a later OpenAI revision introduced one, adopting it would be a
    compatibility change, made through a spec amendment, not a silent rename.
- **FR-007.4**: Routing metadata MUST NOT contain prompt content, response content, API keys,
  provider credentials, or the client-supplied `user` value (FR-001.9).
- **FR-007.5**: MVP observability scope:
  - **Required**:
    - structured (JSON-lines) application logging;
    - a unique request identifier on every request-scoped log entry and every response;
    - the client identifier on every request-scoped log entry after authentication. `client_id`
      serves as the tenant identifier for the single-organization MVP (constitution Principle V);
    - one routing-decision record per authenticated request (FR-007.1);
    - latency for each request, finalized by the request middleware after the response is
      prepared:
      - `latency_ms`: from the request reaching the application until the response is prepared;
      - `provider_latency_ms`: the provider-execution phase (all attempts and retry waits);
      - `overhead_ms` = `latency_ms` − `provider_latency_ms`.

      The final write of the routing record itself is not included in these measurements;
    - provider execution status for each request;
    - **server logging configuration**, the same in development and production: the application
      server's own per-request access log is disabled, and the server's own log output goes only
      through the gateway's asynchronous JSON pipeline (concrete settings: NFR-013, research
      R14). No component writes request-scoped log entries synchronously or outside that
      pipeline.
  - **Who does what**: the application layer may assemble the routing record. The middleware
    finalizes its latency fields and emits it exactly once.
  - **Operator-only**: the operator log record MAY include the count of policy-restricted models.
    Client-facing output MUST NOT include it (FR-005.5).
  - **Deferred to a later development phase**: Prometheus metrics and Langfuse tracing, as the
    phased-adoption clause of constitution v1.1.0 Principle V allows. The routing record MUST be
    structured so that both can be added later without changing routing logic.
  - **Long-term requirement (preserved)**: production observability with Prometheus metrics and
    Langfuse tracing remains mandatory. The Gateway Metrics and Distributed Tracing feature
    ([specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md)) MUST be
    completed before any production deployment that serves external traffic.

**FR-008 — Response Handling**

- **FR-008.1**: System MUST return the selected model's reply in OpenAI-compatible
  chat-completion response format, including identifier, creation time, model, choices
  (message and finish reason), and usage when available. The identifier is the provider's
  response id when it supplies a non-empty one, otherwise `chatcmpl-` followed by the request
  id's 26 characters after `req_`. The creation time is the gateway's wall-clock time (Unix
  seconds) when the response is assembled. The provider's `finish_reason` is passed
  through unchanged, including `length` and `content_filter`. Such responses are still successful
  (HTTP 200), so clients can tell when output was truncated or filtered.
- **FR-008.2**: The `model` field in the response MUST be the public registry identifier of the
  model that actually served the request (equal to `intelliroute.selected_model`). The
  provider-specific model string MUST NOT be exposed.
- **FR-008.3**: System MUST fully support plain-text and structured-output (JSON mode or response
  schema) requests. Requests with tool definitions or image content MUST be routed only to models
  with the matching capability. (Image content is accepted only when the FR-001.8 image limit is
  above its default of 0.) Their tool and image fields MUST be passed to the provider
  unchanged, and tool-call responses MUST be returned to the client unchanged. The gateway MUST NOT
  run tools itself.

**FR-009 — Error Handling**

- **FR-009.1**: System MUST return structured errors in the OpenAI error envelope
  (`{"error": {...}}`). Each error has a `type`, a machine-readable `code`, a human-readable
  `message`, an optional `param`, and the `request_id`.
- **FR-009.2**: System MUST map each failure scenario to exactly one HTTP status and error code:

  | Scenario | HTTP | `code` |
  |----------|------|--------|
  | Missing, unknown, or disabled API key | 401 | `invalid_api_key` |
  | Request body larger than the configured limit (FR-001.8) | 413 | `payload_too_large` |
  | Invalid request from an authenticated caller (malformed JSON, schema, unsupported parameter value, no user text, too many messages or image attachments) | 400 | `invalid_request` |
  | Explicit model doesn't exist, or its existence must not be disclosed to this caller (identical responses) | 404 | `model_not_found` |
  | Required capabilities not supported by any configured model the caller is authorized to use (FR-005.2 step 2) | 422 | `unsupported_capability` |
  | Automatic routing; caller not authorized to use any model (step 1) | 403 | `no_eligible_model` |
  | Authorized models support the required capabilities, but none is currently eligible: unavailable, not configured for the classification, or context window too small (steps 3–5) | 503 | `no_eligible_model` |
  | No models configured, or none available (step 0) | 503 | `no_available_models` |
  | Final provider attempt timed out | 504 | `provider_timeout` |
  | Provider failure or malformed provider response | 502 | `provider_error` |
  | Unexpected internal failure | 500 | `internal_error` |
  | Unknown path (no route matches; not an authentication or model check) | 404 | `invalid_request` |
  | Known path, unsupported HTTP method (the `Allow` header is kept) | 405 | `invalid_request` |

  The `type` field equals the code, except `authentication_error` (401) and
  `invalid_request_error` (400, 404/405 `invalid_request`, and 413), which keep OpenAI's type
  names. The unknown-path and unsupported-method responses carry `param: null`, never echo the
  path, and produce no routing record (no authentication ran). A provider rate limit
  that persists after retries is reported as 502 `provider_error`, not 429; incoming rate limiting
  is out of scope.
- **FR-009.3**: Invalid model configuration MUST be detected at startup and MUST stop the gateway
  from serving traffic, with an error naming the offending entry and field.
- **FR-009.4**: In this version, System MUST NOT fall back to a different model or provider after
  a provider failure. Retries on the **same** model follow these rules. (*Terminology*:
  "retryable error" is the standard term. "Transient error", used in enum, code, and mock-behavior
  names, means the same category.)
  - **Retryable**: connection errors; timeouts (including HTTP 408); rate-limit errors (HTTP 429);
    retryable provider 5xx errors (HTTP 500, 502, 503, 504, and 529 "overloaded").
  - **Not retryable**:
    - authentication (401) and authorization (403) failures;
    - invalid requests (for example 400, 404, 413, 422, context-window or content-policy
      rejections);
    - unsupported capabilities or parameters;
    - permanent provider errors (any other status, including 501 and 505, and malformed
      responses).
  - **Retry budget**: at most 2 retries after the initial attempt (configurable 0–2, default 2).
  - **Backoff**: exponential, with a configurable base delay (default 0.5 s) doubled for each
    retry (0.5 s, then 1 s). When the provider supplies a `Retry-After` value, the wait is the
    larger of that value and the backoff delay.
  - **Deadline**: a retry whose wait would end at or after the total request deadline
    (FR-006.3) is not started, and the last error is returned.
  - **Single retry mechanism**: these are the only retries. LiteLLM's retries and the provider
    SDK clients' own retries MUST be disabled for gateway calls, so attempts are never multiplied.
  - The number of attempts MUST be recorded in routing metadata.
- **FR-009.5**: Error responses MUST NOT expose stack traces, provider credentials, raw provider
  internals, or submitted values, including the `user` field. Validation errors name the
  offending field in `param` but never echo its value. An unexpected internal error is handled
  inside the request lifecycle by the request middleware: if no response has started, it
  returns a sanitized 500 `internal_error` with the request id header and, for an authenticated
  request, exactly one `internal_error` routing record. If the response has already started,
  nothing more is sent and the existing record is emitted once. Either way only the exception
  class name is logged, never its message, credentials, or request content.

**FR-010 — Model Configuration**

- **FR-010.1**: Models, routing priorities, classification rules, capability mappings, usage
  policies, timeouts, and API keys MUST be defined in configuration (files and/or environment
  variables). Adding or changing models MUST NOT require changes to routing logic.
- **FR-010.2**: Configuration MUST be validated in full at startup. Partial or best-effort loading
  is not allowed.
- **FR-010.3**: Secrets (API keys, provider credentials) MUST be supplied only through environment
  variables or a secret store. Values that look like secrets placed directly in model configuration
  MUST be rejected.
- **FR-010.4**: Configuration problems MUST be handled in three distinct ways:

  | Condition | Examples | Result |
  |-----------|----------|--------|
  | **Invalid model configuration** | Schema violation, unknown provider or capability, malformed credential variable name, a credential variable missing for a provider that needs one (OpenAI, Anthropic, Gemini, Groq, OpenRouter), a provider model string without its provider's prefix (FR-006.4), a `paid` model attached to a free-only policy or a non-mock `free` model with a non-zero price (FR-010.5), a literal secret, a mock model declaring credentials | Startup fails (FR-009.3) |
  | **Missing required credentials** | A provider declared `credentials: required` has an enabled model whose credential variable is unset or empty | Startup fails; the error names the provider, the model, and the variable name, never a value |
  | **Missing optional credentials** | A provider declared `credentials: optional`, or not declared (the default), has an enabled model whose credential variable is unset or empty | Startup succeeds; the model is unavailable with reason `credentials_missing`, logged once by model id |

  - Disabled models are never checked for credentials.
  - Mock-provider models never require credentials and MUST always be usable without any
    external API keys.
- **FR-010.5**: Paid-model authorization MUST be explicit:
  - Each model is labeled `billing: free` or `billing: paid` in configuration. The default is
    `paid` for every provider except `mock`, which is always `free`. A `free` model of a real
    provider (any provider other than `mock`) MUST have zero input and output prices. Mock models
    never bill anything, so they MAY carry synthetic non-zero prices, used only to exercise cost
    ranking and cost estimation (FR-005.7); they remain `free` (owner-approved clarification
    2026-12-31, option A).
  - The models file MAY list `free_only_policies` (a subset of its policies). A `paid` model
    MUST NOT list any free-only policy in its allowed policies; startup fails otherwise.
  - A client is authorized for paid models only through a policy that a paid model allows.
    Because routing considers only authorized models (FR-005.2 step 1) and never falls back to
    another model (FR-006.4), a client whose policies are all free-only can never be routed to
    a paid model, whatever the availability of free models.
  - The billing label is never a routing input (FR-005.4); it is exposed in `/v1/models` so
    clients can see which models are free.
- **FR-010.6**: The system MUST NOT hardcode provider pricing, availability, or rate limits.
  Prices come only from model configuration, availability only from configuration and
  credentials (FR-010.4), and provider rate limits are handled only reactively, as retryable
  429 responses honoring `Retry-After` (FR-009.4). Free-tier quotas change over time and are the
  operator's responsibility to configure around.
- **FR-010.7**: Policies that no model allows, and clients whose policies match no configured
  model, are **valid configuration**: startup succeeds, and no warning is required. Only a policy
  that a model or client references without it being declared under `policies` is invalid
  (contracts/configuration.md §1, §3). At request time such clients fail closed under the
  existing rules (FR-005.2 step 1, FR-009.2): 403 `no_eligible_model` for automatic routing,
  404 `model_not_found` for an explicitly requested model, and an empty `GET /v1/models` list.
  They are never routed to a model their policies don't allow (constitution Principle II).

### Non-Functional Requirements

These platform constraints are set by the stakeholders and by the project constitution. They are
listed here for traceability and refined in the implementation plan.

- **NFR-001**: The application MUST run on Python 3.11 or later. Support for 3.11, the minimum,
  is verified by running the full automated suite under Python 3.11 in an isolated container or
  CI environment; developers' own environments are not changed for this.
- **NFR-002**: The API layer MUST use FastAPI.
- **NFR-003**: Request and response validation MUST use Pydantic models.
- **NFR-004**: Request handling MUST be asynchronous end to end on the request path.
- **NFR-005**: The codebase MUST separate API, routing, domain, and infrastructure concerns into
  distinct modules. Domain and routing modules MUST NOT depend on web-framework or
  provider-execution modules.
- **NFR-006**: Routing and classification logic MUST be independent of LiteLLM. LiteLLM is used
  only in the provider-execution layer.
- **NFR-007**: All runtime settings MUST be configurable through environment-based configuration.
- **NFR-008**: No API credentials or secrets may be hardcoded or committed.
- **NFR-009**: Classification and routing MUST have unit tests that cover every classification,
  every exclusion rule, and every tie-break rule.
- **NFR-010**: All automated tests MUST run with mock LLM providers, with every provider credential
  environment variable unset and all non-loopback network access blocked. No paid or external
  provider may be called, and no test, marker, or fixture may bypass these safeguards
  (constitution Principle VI). Groq and OpenRouter integration is verified with LiteLLM's mocked
  responses, without network access. Checking real free-tier providers is a **manual** activity
  outside the test suite: the standalone script `scripts/live_smoke.py`, run only by explicit
  developer invocation (`--confirm-live`), never collected by pytest, and never run in CI/CD. It
  uses only `billing: free` models through a client limited to free-only policies, reads keys
  only from environment variables and never prints them, sends a few synthetic requests one at a
  time, fails safely when credentials are missing, and reports the selected model, status, and
  latency.
- **NFR-011**: The application MUST emit structured, machine-parseable logs that include the
  request identifier on every request-scoped entry, and the client identifier on every entry
  after authentication. Writing logs to files or the console MUST NOT block the asynchronous
  request path.
- **NFR-012**: Python dependencies MUST be managed with `uv`, with a committed lockfile.
- **NFR-013**: The MVP MUST be deployable as a single application process or container. No
  external database, cache, or tracing service is required to run it. The supported start
  command, in development and in the container, is `python -m intelliroute`: it reads
  `Settings` (including the bind host and port) and starts Uvicorn with access logging disabled
  (FR-007.5).
- **NFR-014**: The MVP MUST be ready for later integration of persistent storage (PostgreSQL),
  caching (Redis), tracing (Langfuse), and orchestration (Kubernetes) without changing routing
  logic. None of these is implemented in the MVP. Readiness is verified by four automated checks:
  1. **Serializable routing records**: every routing record serializes to JSON and back without
     loss.
  2. **Provider-independent routing logic**: the domain layer imports no LiteLLM, provider SDK,
     web-framework, API, or infrastructure module, and routing decisions depend only on the
     inputs listed in FR-005.4.
  3. **Passing architecture dependency tests**: the layer dependency test passes on every build.
  4. **Configuration-driven provider integration**: adding a model for any supported provider
     needs only configuration; execution is dispatched by the model's configured provider.

### Key Entities

- **API Client**: a calling application. Attributes: client identifier, SHA-256 hash of its API
  key, enabled flag, granted usage policies.
- **Model Definition**: a routable model. Attributes: model identifier, provider, capabilities,
  context window, input and output token prices, availability, routing priorities (a map from
  classification to integer; classifications left out are not eligible), allowed usage policies,
  and billing tier (`free` or `paid`).
  Provider credentials are referenced by environment-variable name, never stored inline.
- **Provider Credential Policy**: whether a provider's credentials are `required` (missing
  credentials fail startup) or `optional` (missing credentials make its models unavailable).
- **Usage Policy**: a named label (for example, `general`, `internal-only`, `sensitive-data`) that
  links which clients may use which models. A policy listed as free-only may be attached only to
  free models.
- **Classification Rule Set**: configurable thresholds, keyword lists, precedence, and the mapping
  from classification to required capabilities.
- **Chat Request**: an incoming OpenAI-compatible request: requested model (or `auto`), messages,
  and optional parameters (maximum output tokens, response format, tools, and so on).
- **Routing Decision**: the result of routing a request: classification, required capabilities,
  candidates considered, exclusions with reasons, selected model, and routing reason.
- **Routing Record**: the per-request audit and metadata record described in FR-007.
- **Gateway Error**: a structured error with type, message, status category, and request
  identifier.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: API compatibility and onboarding:
  - **(a)** An unmodified official OpenAI Python SDK client (the release pinned in the lockfile),
    configured only with the gateway base URL and an issued API key, completes a non-streaming
    chat request with `model="auto"`, lists models, and receives each documented error as the
    SDK's standard error type for that HTTP status. It does this with 0 parsing errors, verified
    by an automated test against the mock provider.
  - **(b)** Starting from a clean checkout and following only [quickstart.md](./quickstart.md), a
    reviewer reaches a successful mock-routed response with 0 undocumented steps and no provider
    credentials, verified in a dry run before release.
- **SC-002**: 100% of requests with a missing or invalid API key are rejected, and 0 of them reach
  a model provider.
- **SC-003**: Routing each evaluation-dataset request (SC-004) 1,000 times with the same caller and
  configuration, and once more with the configuration's model order reversed, gives the same
  selected model and the same routing reason in 100% of runs.
- **SC-004**: Classification accuracy is measured against a labeled evaluation dataset:
  - **Dataset**: a versioned file of 80 chat requests, 20 per classification, split into a
    *development* half and a *holdout* half (10 per classification in each half). It MUST include
    mixed-signal cases (for example, structured output plus reasoning keywords), multi-turn
    conversations, system prompts containing keywords, tools, images, and requests within ±10% of
    each threshold.
  - **Labeling**: two reviewers label each request independently, using these definitions:
    - *simple*: answerable briefly, with no multi-step reasoning;
    - *moderate*: multi-part or longer, but no deep reasoning;
    - *complex reasoning*: needs multi-step analysis, comparison, proof, or planning;
    - *structured extraction*: the output must follow a machine-readable structure.

    Disagreements are settled by the product owner, and the agreement rate is recorded. The
    holdout half is frozen before classification thresholds or keywords are tuned. Tuning may use
    the development half only.
  - **Measurement**: run the classifier once (it is deterministic) on the holdout half with the
    default routing configuration.
  - **Pass**: overall accuracy ≥ 90% (at least 36 of 40), and recall ≥ 80% for each
    classification (at least 8 of 10).
  - **Acceptance evidence**: an executed holdout measurement on the human-labeled, frozen dataset
    (T036 part (b)), recorded with the dataset version, holdout hash, accuracy, per-class recall,
    and agreement rate. A skipped or unlabeled run is **not** a pass, so final acceptance waits
    for the labeling.
  - **If it fails**: record the failing result. Tune thresholds and keywords against the
    development half only; never tune against holdout results. The holdout may be measured again
    only in a new evaluation cycle approved by the product owner, and each cycle's result is
    recorded.
- **SC-005**: Across all 80 evaluation-dataset requests, routed for at least 3 caller policy
  profiles against the reference test registry, 0 requests are routed to a model that is
  unavailable, lacks a required capability, has too small a context window, or is not authorized
  for the caller.
- **SC-006**: Every routed request (100%) has a routing reason that a reviewer can use to confirm,
  without reading code, why the selected model was chosen.
- **SC-007**: Each scenario in FR-009.2 produces its documented HTTP status and error code
  (100% of scenarios covered by automated tests), and 0 error responses contain credentials, stack
  traces, prompt content, or any information about models the caller is not authorized to use.
- **SC-008**: An administrator can add a new model, or change routing priorities, and see the
  change take effect after a restart, with 0 code changes. In the single-process MVP the gateway
  is briefly unavailable during the restart; this is acceptable, because hot reload is out of
  scope.
- **SC-009**: Gateway routing overhead is measured with this benchmark:
  - **Measurement boundary**: the request middleware measures `latency_ms` from the moment the
    request reaches the application until the response is prepared (status, headers, and body
    ready to send). This covers authentication, request validation, classification, model
    selection, response assembly, and normal logging. `provider_latency_ms` is the
    provider-execution phase. Overhead per request is
    `overhead_ms` = `latency_ms` − `provider_latency_ms`, read from the request's routing record.
    The final write of the routing record itself is excluded. End-to-end client latency is
    reported for information only.
  - **Setup**:
    - one gateway process with one worker, logging at INFO, started as its own process with the
      supported start command (NFR-013); the load generator runs separately, so its CPU time
      never counts as gateway overhead;
    - a reference registry of 20 mock models across 4 usage policies, using `echo` behavior with
      0 ms latency, with a matching benchmark clients file; no real provider and no credentials;
    - the default routing configuration;
    - request mix: an equal share of each classification, taken from the evaluation dataset.
      Entries with images are sent as `image_url` content parts, with the image limit raised to
      cover them, so no request fails because of the default limit of 0.
  - **Load**: 50 concurrent closed-loop clients over loopback HTTP; 500 warm-up requests
    discarded, then 10,000 measured requests. The run is repeated 3 times, each against a fresh
    gateway process.
  - **Record integrity**: every request is authenticated, and every routing record is captured
    from the gateway's JSON log. A run is invalid, and fails, if the captured record count differs
    from the number of requests sent or any `log_records_dropped` event appears.
  - **Reference hardware**: 4 vCPU x86-64, 8 GB RAM, Linux, Python 3.11, no other significant
    load. Results on other hardware are diagnostic only: reported, never gated.
  - **Pass**: on the reference hardware, in the median run, p95 overhead ≤ 50 ms with 0 failed
    requests. p50 and p99 are also reported.
  - **Concurrency expectation**: this benchmark's load (50 concurrent closed-loop clients on one
    worker, with 0 failed requests) is the MVP's only concurrency target. No other concurrency
    or throughput target applies to the MVP. Correct behavior under concurrency is otherwise
    covered by the per-request guarantees: async request handling (NFR-004), request-scoped
    context and records (NFR-011, FR-007.1), and immutable configuration after startup.
- **SC-010**: The full automated test suite passes with every provider credential environment
  variable unset and all non-loopback network connections blocked. 0 requests are sent to any paid
  or external provider.

## Assumptions

- Clients use the OpenAI-compatible chat-completion request format. Other endpoints (embeddings,
  legacy completions, images, audio) are out of scope.
- Streaming responses are not supported in this version. Streaming requests receive a clear
  invalid-request error.
- `model: "auto"` triggers automatic routing. A specific model identifier is honored only if that
  model is eligible for the caller, and the gateway never silently substitutes another model.
- API keys are issued outside the gateway. The administrator generates a key with at least 128
  bits of cryptographic randomness (FR-002.5), gives it to the client, and configures only its
  SHA-256 hash and granted usage policies through environment variables or a secret store.
  Self-service key management and key rotation are out of scope. A key is replaced by changing
  its configured hash and restarting.
- Request size is estimated with the deterministic approximation in FR-005.7, not with
  provider-specific tokenizers. **Context-length assumption**: the estimate may differ from a
  provider's actual token count by up to about ±30%. Administrators SHOULD set each model's
  configured context window at or below the provider's real limit to leave headroom. If a request
  passes the gateway's check but exceeds the provider's real limit, it fails as a permanent
  provider error (HTTP 502) and is not retried.
- Estimated cost uses the registry's per-token prices and is used only for tie-breaking and
  metadata, not for budget enforcement.
- Configuration changes take effect on restart. Hot reload is a future enhancement.
- Routing metadata is written to structured logs and returned to clients through
  `X-IntelliRoute-*` headers and the `intelliroute` response body field.
  Persistent storage of routing records is deferred until a database is introduced.
- Provider timing defaults: 30 seconds per attempt (configurable globally and per model); a
  total request deadline of 60 seconds; up to 2 retries for retryable errors, with exponential
  backoff starting at 0.5 seconds (FR-006.3, FR-009.4). Backoff has no random jitter in the MVP,
  so timing is reproducible in tests.
- Image inputs are disabled by default (image limit 0, FR-001.8). The vision-routing behavior
  applies only in deployments that raise the limit.
- Provider credentials default to `optional`, so the gateway can run locally with only the mock
  provider. Production deployments declare the providers they depend on as `required`, so a
  missing credential fails startup instead of silently reducing capacity.
- The MVP serves a single organization. `client_id` serves as the tenant identifier in logs and
  routing records (constitution Principle V). Usage policies control which models each client
  may use, but they give no multi-tenant isolation guarantees (data separation, quotas, or
  billing). Multi-tenant governance and billing are deferred.

## Dependencies

- **Constitution**: the IntelliRoute AI constitution v1.1.0 (Principles I–VII), especially
  security and tenant isolation, the requirement to build on LiteLLM, testing with mocked
  providers, and the phased-adoption clause of Principle V.
- **Provider-abstraction library**: LiteLLM, for executing requests against OpenAI, Anthropic,
  Google Gemini, GroqCloud, OpenRouter, and vLLM-served models. The version is pinned by the
  committed lockfile, with an upper bound on LiteLLM's minor version (plan §Dependency
  management).
- **Behavior when a dependency is unavailable**: an unreachable provider or vLLM endpoint
  produces retryable connection or timeout errors, handled per FR-009.4 (same-model retries
  within the deadline, then 502 or 504). Missing provider credentials are handled at startup per
  FR-010.4. The MVP has no other runtime service dependencies (NFR-013).
- **Provider accounts** (optional, needed only for live use): credentials for whichever real
  providers are enabled. None are needed for development or automated testing. Paid providers are
  never called by the test suite. For development without a paid subscription, the free tiers of
  Google Gemini (AI Studio), GroqCloud, and OpenRouter (`:free` models) can be used; their
  quotas, model catalogs, and data-use terms (some free tiers may use prompts for training)
  change over time and must be checked by the operator. Free tiers are for non-confidential
  development data only.
- **OpenAI Python SDK** (development and test only): used as the reference client for
  compatibility verification (SC-001). It is never used to call OpenAI from the test suite.
- **Self-hosted model endpoint** (optional): a reachable vLLM-compatible server, needed only when
  a self-hosted model is enabled.
- **Runtime environment**: a Python 3.11+ runtime and container tooling for single-application
  deployment.

## Out of Scope

- Semantic caching.
- Machine-learning-based or embedding-based routing.
- Online or continuous routing optimization.
- Advanced cost optimization and budget enforcement.
- Latency-based adaptive routing.
- Provider fallback and automatic failover.
- Streaming responses, and multiple choices per request (`n` > 1).
- Tools run by the gateway itself, and image processing beyond passing images to the provider
  unchanged.
- Rate limiting, quotas, and throttling of incoming requests, per client or globally. These are
  deferred until shared state (Redis) is introduced. Provider-side rate-limit responses are still
  handled (FR-009.4).
- API key rotation (more than one active key per client at a time) and self-service key
  management.
- OpenAI endpoints other than chat completions and model listing (embeddings, legacy
  completions, images, audio, assistants, batch).
- Kubernetes deployment.
- Multi-tenant billing and multi-tenant governance.
- Prometheus metrics, Langfuse tracing, and observability dashboards. These are deferred to a later
  development phase under constitution v1.1.0 Principle V (phased adoption), and are required
  before production; see FR-007.5.
- Persistent storage of routing records, models, or API keys (PostgreSQL) and Redis-backed
  features.
- Hot reload or administrative APIs for model configuration.
- Fine-tuning.
- Complex distributed or multi-service architecture.

### Future Extensibility (informative)

The design should leave room for the following without changing the core routing contract:
intelligent semantic routing, cost-aware selection, latency-aware routing, semantic caching,
provider fallback and failover, model quality benchmarking, evaluation-driven routing
improvements, multi-tenant governance, enterprise observability, and dynamic model configuration.
