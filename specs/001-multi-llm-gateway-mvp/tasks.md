---

description: "Dependency-ordered implementation tasks for the Intelligent Multi-LLM Gateway MVP"
---

# Tasks: Intelligent Multi-LLM Gateway MVP

**Input**: [Design documents](./): [plan.md](./plan.md), [spec.md](./spec.md),
[research.md](./research.md), [data-model.md](./data-model.md),
[contracts/openapi.yaml](./contracts/openapi.yaml),
[contracts/configuration.md](./contracts/configuration.md), [quickstart.md](./quickstart.md)

**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md, data-model.md, contracts/

**Governance**: constitution v1.1.0. Principle V is satisfied by the phased-adoption clause
(spec FR-007.5). Prometheus and Langfuse are **not** part of these tasks.

**Tests**: Required. The spec requires them (NFR-009, NFR-010, SC-003 to SC-010) and so does
constitution Principle VI. Within each milestone, write the test tasks first and confirm they
**fail** before starting the implementation tasks. No test may call a real or paid provider. The
autouse network guard (T006) enforces this.

**Organization**: Phases follow the seven requested milestones. Milestones 1–2 are shared
foundations, so they have no story label. Tasks in Milestones 3–6 carry the label of the spec
user story they deliver:

| Label | User story (spec.md) | Priority |
|-------|----------------------|----------|
| US1 | Send a chat request through the unified gateway | P1 |
| US2 | Protect the gateway with API key authentication | P1 |
| US3 | Route each request to the most appropriate eligible model | P1 |
| US4 | Manage models through configuration | P2 |
| US5 | Receive structured, meaningful errors | P2 |
| US6 | Inspect routing metadata for every request | P3 |

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on an incomplete task)
- **[Story]**: The user story this task belongs to (US1–US6)
- **Depends on** lists the tasks that must be finished first. A task without it depends only on
  its phase prerequisites.
- `data-model.md Entity.field` citations point to the canonical field constraints. Implement those
  constraints exactly; they are not repeated here.

## Path Conventions

Single project, `src/` layout, one package `intelliroute` (plan.md §Project Structure). Paths are
relative to the repository root.

---

## Phase 1: Setup — Milestone 1 (Project Foundation, part 1)

**Purpose**: Turn the `uv init` scaffold into the planned project, with tooling and test
safeguards.

- [ ] T001 Replace the `uv init` scaffold. In `pyproject.toml`, set `name = "intelliroute"`, `requires-python = ">=3.11"`, the description, and the `uv_build` module name `intelliroute`, and remove the `proj` script entry. Set `.python-version` to `3.11`. Delete `src/proj/__init__.py`. Outcome: `uv sync` succeeds on Python 3.11 (NFR-001, NFR-012).
- [ ] T002 Add dependencies with uv (research R17): runtime `uv add fastapi "uvicorn[standard]" "pydantic>=2" pydantic-settings litellm pyyaml`, with an upper bound on LiteLLM's minor version; dev `uv add --dev pytest pytest-asyncio httpx ruff mypy types-PyYAML openai`. Commit the generated `uv.lock`. Outcome: `uv sync --frozen` reproduces the environment. Files: `pyproject.toml`, `uv.lock`. Depends on T001.
- [ ] T003 Configure tooling in `pyproject.toml`:
  - ruff: lint and format, line length 100, target py311.
  - mypy: strict for `src/intelliroute`, with the PyYAML stubs.
  - pytest: `testpaths = ["tests"]`, `asyncio_mode = "auto"`, a registered `perf` marker, and default `addopts = "-m 'not perf'"`.

  Outcome: `uv run ruff check .`, `uv run mypy src`, and `uv run pytest` all run (with no tests yet). Depends on T002.
- [ ] T004 Create the package and test skeleton from plan.md §Project Structure, with empty `__init__.py` files:
  - `src/intelliroute/__init__.py` (with `__version__`);
  - `src/intelliroute/{api,api/routes,api/schemas,application,domain,infrastructure,infrastructure/config,infrastructure/security,infrastructure/llm}/__init__.py`;
  - test directories `tests/{unit/domain,unit/application,unit/infrastructure,unit/api,integration,contract,eval,perf,fixtures}`.

  Depends on T001.
- [ ] T005 [P] Update `.gitignore` to ignore `.env`, `config/clients*.yaml` except `!config/clients.example.yaml`, `.venv`, `.mypy_cache`, `.ruff_cache`, and `.pytest_cache`. Create `.env.example` with every variable from contracts/configuration.md §4: the `INTELLIROUTE_*` defaults, plus `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, and `GEMINI_API_KEY` left empty. Outcome: `git status` never shows `.env` or a real clients file (NFR-008).
- [ ] T006 [P] Create `tests/conftest.py` with an autouse fixture (research R18). It patches `socket.socket.connect` to raise for any non-loopback address, and it unsets `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, and every `INTELLIROUTE_*` variable. Add `tests/unit/test_network_guard.py`, which proves that a connection to a public IP raises and loopback is allowed. Outcome: SC-010 and NFR-010 are enforced for the whole suite. Depends on T004.
- [ ] T007 [P] Create `tests/unit/test_layering.py`. It walks the modules under `src/intelliroute/` with `ast` and asserts the plan.md §Architecture dependency rule:
  - `domain` imports only the standard library and `intelliroute.domain`;
  - `application` doesn't import `fastapi`, `litellm`, `pydantic`, or `intelliroute.infrastructure`;
  - only `infrastructure/llm` imports `litellm`.

  Depends on T004.

**Checkpoint**: The project installs, the tooling runs, and the safety tests pass.

---

## Phase 2: Foundational — Milestone 1 (part 2) and Milestone 2 (Model Registry)

**Purpose**: The domain types, settings, logging, model registry, configuration loading, and app
factory with the health endpoint. Every later milestone needs these.

**⚠️ CRITICAL**: No user-story work can begin until this phase is complete.

### Domain foundations

- [ ] T008 [P] Define the domain enums in `src/intelliroute/domain/types.py` as `enum.StrEnum`, using exactly the values in data-model.md §1: `Classification`, `Capability`, `Provider`, `AvailabilityReason`, `ExclusionReason`, `DecidingFactor`, `ExecutionStatus`, `ProviderErrorCategory`, `ProviderExecutionStatus`, `CredentialPolicy`. Keep the `ExclusionReason` members in evaluation order.
- [ ] T009 [P] Define frozen dataclasses for the configured entities in `src/intelliroute/domain/models.py`:
  - `ModelDefinition`, citing data-model.md `ModelDefinition.model_id`, `.provider`, `.provider_model`, `.capabilities`, `.context_window`, `.input_price_per_mtok`, `.output_price_per_mtok`, `.available`, `.availability_reason`, `.priorities`, `.allowed_policies`, `.timeout_s`, `.execution`;
  - `ExecutionTarget` and `MockBehavior` (the `ModelDefinition.execution` sub-fields);
  - `ApiClient`, citing `ApiClient.client_id`, `.key_sha256`, `.enabled`, `.policies`;
  - `ClientContext(client_id, policies)` (data-model §2.3);
  - `RoutingRules`, citing `RoutingRules.moderate_min_tokens`, `.moderate_min_turns`, `.complex_min_tokens`, `.complex_min_turns`, `.long_context_min_tokens`, `.default_output_reserve_tokens`, `.reasoning_keywords`, `.extraction_keywords`, `.classification_capabilities`.

  Use `Decimal` for prices. Mapping fields are frozen (for example with `types.MappingProxyType`). Depends on T008.
- [ ] T010 [P] Define frozen dataclasses for the per-request entities in `src/intelliroute/domain/routing_types.py`:
  - `RoutingRequest`, citing data-model.md `RoutingRequest.requested_model`, `.user_texts`, `.all_text_chars`, `.message_count`, `.turn_count`, `.image_count`, `.has_tools`, `.structured_output_requested`, `.max_output_tokens`;
  - `ClassificationResult` (`.classification`, `.matched_rules`, `.estimated_input_tokens`);
  - `CandidateEvaluation` (`.model_id`, `.eligible`, `.exclusion`, `.priority`, `.estimated_cost_usd`);
  - `RoutingDecision` (`.classification`, `.required_capabilities`, `.mode`, `.selected`, `.deciding_factor`, `.candidates`, `.considered_count`, `.excluded_counts`, `.policy_restricted_count`, `.reason`);
  - `ExecutionResult` (`.message`, `.finish_reason`, `.usage`, `.provider_latency_ms`, `.provider_response_id`);
  - `TokenUsage` and `AssistantMessage`.

  Depends on T008, T009.
- [ ] T011 [P] Define the domain errors in `src/intelliroute/domain/errors.py`: `NoAvailableModelsError`, `ModelNotFoundError`, `NoAuthorizedModelsError`, `UnsupportedCapabilityError(unsatisfied)`, `NoEligibleModelError(excluded_counts)` (data-model §2.8 error table), and `ProviderError`, citing data-model.md `ProviderError.category`, `.status_code`, `.error_class`. Error messages must never carry provider text or model ids other than the one requested. Depends on T008.
- [ ] T012 Implement `ModelRegistry` in `src/intelliroute/domain/registry.py`, citing data-model.md `ModelRegistry.models` and `ModelRegistry.policies`. Methods: `get(model_id)`, `available_count()`, `authorized_for(policies)`. Sort the models by `model_id` when the registry is built, and allow an empty registry. Depends on T009.
- [ ] T013 [P] Define the `ModelExecutor` protocol (`async execute(model: ModelDefinition, request: ProviderRequest) -> ExecutionResult`, raises `ProviderError`) and a `Clock` protocol in `src/intelliroute/domain/ports.py`. `ProviderRequest` holds the messages plus the forwarded parameters from spec FR-001.6. Depends on T010, T011.
- [ ] T014 [P] Write `tests/unit/domain/test_registry.py`:
  - the registry is sorted regardless of input order;
  - an empty registry works (`available_count() == 0`);
  - `authorized_for` returns only models whose policies intersect the caller's, preserving the sorted order;
  - `get` on an unknown id returns `None`.

  Depends on T012.

### Settings and logging (Milestone 1)

- [ ] T015 [P] Implement `Settings` in `src/intelliroute/infrastructure/config/settings.py` using pydantic-settings with prefix `INTELLIROUTE_` and `.env` support, citing data-model.md `Settings.models_file`, `.routing_file`, `.clients_file`, `.default_timeout_s`, `.retry_count`, `.log_level`, `.host`, `.port`. Depends on T004.
- [ ] T016 [P] Implement structured logging in `src/intelliroute/infrastructure/logging.py` (research R14):
  - a JSON-lines formatter (`timestamp`, `level`, `logger`, `event`, extra fields);
  - a `request_id` context variable plus a filter that stamps it on every record;
  - `configure_logging(level)`, which installs a single root handler.

  Depends on T004.
- [ ] T017 [P] Write `tests/unit/infrastructure/test_settings.py`: defaults; `retry_count` outside 0–2 is rejected; `default_timeout_s <= 0` is rejected; a missing `clients_file` raises. Depends on T015.
- [ ] T018 [P] Write `tests/unit/infrastructure/test_logging.py`: each record is exactly one parseable JSON object; `request_id` is present inside a context and absent outside it; extra fields are serialized; after configuration there is exactly one handler. Depends on T016.

### Model registry configuration (Milestone 2)

- [ ] T019 [P] Create the test fixtures listed in plan.md §Project Structure:
  - `tests/fixtures/models.test.yaml`: at least 8 mock models across all classifications, capabilities, availability states, and 3 policies, including tie cases on priority and cost;
  - `tests/fixtures/models.empty.yaml` (`models: []`);
  - `tests/fixtures/routing.test.yaml` (defaults);
  - `tests/fixtures/clients.test.yaml`: one client per policy profile, one disabled client, and one client authorized for no model.

  Document the plaintext test keys in a comment in `tests/conftest.py`. Depends on T004.
- [ ] T020 Write `tests/unit/infrastructure/test_config_schemas.py`, with **one failing test for each rejection rule** in contracts/configuration.md §1, §2, and §3:
  - duplicate id, missing `chat`, unknown capability, provider, or classification, negative price, `context_window <= 0`, empty priorities or allowed_policies, undeclared policy;
  - `api_key_env` missing for openai, anthropic, or gemini; `api_base` missing for vllm, or containing userinfo or a query string; a `mock` block on a non-mock provider; `mock` under `providers`; a bad `credentials` value; a required vllm model without `api_key_env`;
  - a literal `api_key` field; secret-looking values;
  - routing threshold ordering and keyword rules;
  - clients: duplicate id or hash, bad hash format, unknown policy.

  Also assert that an empty `models: []` is valid and that error text names the file, entry index, id, and field path but never the offending value. Depends on T019.
- [ ] T021 Implement the configuration schemas in `src/intelliroute/infrastructure/config/schemas.py` (Pydantic v2, `extra="forbid"`, `frozen=True`):
  - `ModelsFile`, citing data-model.md `ModelsFile.version`, `.policies`, `.providers`, `.models`;
  - `ProviderConfig` (`credentials: CredentialPolicy`);
  - `ModelConfig` and its sub-models, citing data-model.md `ModelConfig.id`, `.provider`, `.provider_model`, `.capabilities`, `.context_window`, `.pricing`, `.enabled`, `.priorities`, `.allowed_policies`, `.timeout_s`, `.api_key_env`, `.api_base`, `.mock`;
  - `RoutingFile`, mirroring the `RoutingRules` fields;
  - `ClientsFile` and `ClientConfig`, citing `ClientConfig.client_id`, `.key_sha256`, `.enabled`, `.policies`.

  Implement the multi-field checks and the secret-pattern scan from data-model §3.2 and research R10. Makes T020 pass. Depends on T008, T020.
- [ ] T022 Write `tests/unit/infrastructure/test_config_loader.py`:
  - the credential matrix from spec FR-010.4 and data-model §3.2: provider `required`/`optional`/undeclared/`mock` × variable set/unset/empty × model enabled/disabled, asserting either a startup failure that names the provider, model, and variable (never a value) or `availability_reason`;
  - client policies are checked against `ModelsFile.policies`;
  - registry order doesn't depend on YAML order;
  - one `config_loaded` event and one `model_unavailable` event per unavailable model, each without secret values.

  Depends on T019, T021.
- [ ] T023 Implement `load_configuration(settings) -> LoadedConfig(registry, rules, clients)` in `src/intelliroute/infrastructure/config/loader.py`:
  - reads all three files with `yaml.safe_load` and validates them together; partial loading isn't allowed (FR-010.2);
  - checks cross-file policies;
  - maps to the domain objects (T009, T012), applying `Settings.default_timeout_s` when `ModelConfig.timeout_s` is null;
  - resolves credentials per FR-010.4;
  - raises `ConfigurationError` with a message that contains no values (FR-009.3).

  Makes T022 pass. Depends on T012, T015, T016, T021, T022.
- [ ] T024 [P] Create the shipped configuration (contracts/configuration.md §1–3):
  - `config/models.yaml`: the real-provider example; OpenAI declared `credentials: required`, as quickstart S15 expects;
  - `config/models.mock.yaml`: mock models covering every classification, capability, policy, and mock behavior, including `mock-general`, `mock-timeout` (`timeout`), and `mock-flaky` (`transient_then_success`), which quickstart S7, S10, and S11 use;
  - `config/routing.yaml` (defaults);
  - `config/clients.example.yaml`: the hash of `ir_dev_local_only_key` only.

  Add `tests/unit/infrastructure/test_shipped_config.py`, which loads `models.mock.yaml` + `routing.yaml` + `clients.example.yaml` successfully with no credentials set. Depends on T023.

### App factory and health endpoint (Milestone 1)

- [ ] T025 [P] Define the API schemas `HealthResponse` (data-model.md `HealthResponse.status`, `.models_total`, `.models_available`, `.version`) in `src/intelliroute/api/schemas/health.py`, and `ErrorResponse` (data-model.md `ErrorResponse`; `type`/`code` values from spec FR-009.2 and the contracts/openapi.yaml `ErrorResponse` enums) in `src/intelliroute/api/schemas/errors.py`. Depends on T004.
- [ ] T026 [P] Implement the request middleware in `src/intelliroute/api/middleware.py`:
  - generates the request id per data-model.md `RoutingRecord.request_id` and stores it in the logging context variable;
  - measures total latency;
  - sets `X-IntelliRoute-Request-Id` on **every** response, including 401, 4xx, and 500 (spec FR-007.5).

  Depends on T016.
- [ ] T027 Implement `create_app(settings: Settings | None = None)` in `src/intelliroute/api/app.py` as the composition root:
  - a lifespan that calls `configure_logging`, then `load_configuration`, and lets `ConfigurationError` stop startup;
  - stores the registry, rules, and clients on `app.state`;
  - registers the middleware.

  Also create `src/intelliroute/main.py` (`app = create_app()`). Depends on T023, T026.
- [ ] T028 Implement `GET /health` (unauthenticated, spec FR-001.4) in `src/intelliroute/api/routes/health.py`: `ok`, or `degraded` when `available_count() == 0`; counts only, never model ids. Register it in `api/app.py`. Depends on T025, T027.
- [ ] T029 Add an `app_factory` fixture to `tests/conftest.py`. It builds the app from fixture paths and enters `app.router.lifespan_context(app)`, and an `httpx.AsyncClient(transport=ASGITransport(app))` client fixture uses it. Write `tests/integration/test_health.py`:
  - `ok` with `models.test.yaml`;
  - `degraded` with `models.empty.yaml`;
  - no model ids in the body;
  - the `X-IntelliRoute-Request-Id` header is present;
  - an invalid config makes lifespan startup raise.

  Depends on T028.

**Checkpoint**: The app starts from YAML and environment variables, `/health` works, and the
registry is loaded, validated, and has availability resolved. Routing work can begin.

---

## Phase 3: Milestone 3 — Request Classification (User Story 3, part 1) 🎯

**Goal**: Deterministic, rule-based classification and required-capability resolution (spec
FR-004, FR-005.1, FR-005.7).

**Independent Test**: `uv run pytest tests/unit/domain/test_tokens.py tests/unit/domain/test_classification.py tests/unit/domain/test_capabilities.py tests/eval/test_classification_accuracy.py` passes without any API or provider.

### Tests for Milestone 3 (write first, confirm they fail)

- [ ] T030 [P] [US3] Write `tests/unit/domain/test_tokens.py`: ⌈chars/4⌉ per text part, plus 4 per message, plus 85 per image (spec FR-005.7); reserved output precedence `max_completion_tokens` → `max_tokens` → `RoutingRules.default_output_reserve_tokens`; results are deterministic.
- [ ] T031 [P] [US3] Write `tests/unit/domain/test_classification.py`:
  - each rule in spec FR-004.5 individually;
  - thresholds at exactly, one below, and one above each default (300 and 2,000 tokens; 3 and 8 turns);
  - **ambiguous requests**: every pair of mixed signals resolves by the FR-004.4 precedence, and `matched_rules` lists every rule that fired;
  - keywords in `system`, `developer`, `assistant`, and `tool` messages are ignored (US3 scenario 5);
  - case-insensitive, whole-word matching ("Analyze" matches; "psychoanalyzed" doesn't);
  - tools or images alone give *moderate*; no signals give *simple*.
- [ ] T032 [P] [US3] Write `tests/unit/domain/test_capabilities.py`: `chat` is always required; the classification mapping comes from `RoutingRules.classification_capabilities`; tools → `tool_calling`; images → `vision`; ≥ `RoutingRules.long_context_min_tokens` → `long_context`; combinations; the result is a frozenset.

### Implementation for Milestone 3

- [ ] T033 [P] [US3] Implement the `TokenEstimator` protocol, `HeuristicTokenEstimator`, and `reserved_output_tokens(request, rules)` in `src/intelliroute/domain/tokens.py` (research R4, spec FR-005.7). Makes T030 pass.
- [ ] T034 [US3] Implement `RuleBasedClassifier.classify(request: RoutingRequest, rules: RoutingRules) -> ClassificationResult` in `src/intelliroute/domain/classification.py`:
  - uses only the inputs in spec FR-004.2;
  - applies the rules from FR-004.5 and the precedence from FR-004.4;
  - matches keywords from `RoutingRules.reasoning_keywords` and `RoutingRules.extraction_keywords` against `RoutingRequest.user_texts` only, with precompiled regexes using `\b` boundaries;
  - returns `ClassificationResult.matched_rules` strings such as `keyword:step by step`, `response_format:json_object`, `tokens>=2000`, `turns>=8`, `tools`, `images`, `default`.

  Makes T031 pass. Depends on T033.
- [ ] T035 [P] [US3] Implement `resolve_required_capabilities(classification, request, estimated_tokens, rules) -> frozenset[Capability]` in `src/intelliroute/domain/capabilities.py` (spec FR-005.1). Makes T032 pass.
- [ ] T036 [US3] Create the evaluation-dataset harness (research R19):
  - `tests/fixtures/classification_eval.yaml`: version 1; 80 entries, 20 per classification, split 10 dev and 10 holdout per class; each entry has `id`, `split`, `messages`, the optional `response_format`/`tools`/images, `label`, `labeler_a`, `labeler_b`, and `notes`; it covers the cases listed in spec SC-004;
  - `tests/fixtures/classification_eval.holdout.sha256`;
  - `tests/eval/test_classification_accuracy.py`: verifies the manifest, prints a confusion matrix, and asserts holdout accuracy ≥ 90% and per-class recall ≥ 80%.

  **Human gate**: two reviewers must label the entries independently, and the holdout must be frozen, **before** anyone tunes `config/routing.yaml`. The task is complete only after the labels are signed off. Depends on T034.

**Checkpoint**: Classification is deterministic, fully unit-tested, and measured against the
labeled holdout set.

---

## Phase 4: Milestone 4 — Routing Engine (User Story 3, part 2) 🎯

**Goal**: The fixed eligibility steps 0–5, authorization enforcement, a deterministic ranking with
total-order tie-breaks, explanations, and a typed error for each failure step (spec FR-005.2 to
FR-005.5).

**Independent Test**: `uv run pytest tests/unit/domain tests/eval` passes. That covers every
US3 acceptance scenario (1–12), with no HTTP layer and no provider.

### Tests for Milestone 4 (write first, confirm they fail)

- [ ] T037 [P] [US3] Write `tests/unit/domain/test_eligibility.py`, with one test per step in spec FR-005.2:
  - step 0: an empty registry and an all-unavailable registry both raise `NoAvailableModelsError`, even when the request needs an unsupported capability;
  - step 1: automatic routing with no authorized models → `NoAuthorizedModelsError`; an explicit unknown model and an explicit unauthorized model both raise `ModelNotFoundError` with identical messages;
  - step 2: → `UnsupportedCapabilityError` when only a *restricted* model has the capability; when authorized models together have every capability but no single one has all of them, `unsatisfied` lists the whole combination;
  - steps 3–5: an authorized, capable model that is unavailable, not configured for the classification, or whose context window is too small → `NoEligibleModelError`;
  - each excluded model records exactly the first rejecting step's `ExclusionReason`;
  - step 4 is skipped for explicit requests.
- [ ] T038 [P] [US3] Write `tests/unit/domain/test_ranking.py`:
  - the highest priority wins;
  - equal priority → lower `CandidateEvaluation.estimated_cost_usd` wins (Decimal formula from spec FR-005.7);
  - equal cost → ascending `model_id`;
  - `DecidingFactor` detection for `priority`, `cost_tiebreak`, `identifier_tiebreak`, `single_candidate`, and `explicit_request`.
- [ ] T039 [P] [US3] Write `tests/unit/domain/test_explanation.py`:
  - the reason follows the data-model §2.8 template;
  - it includes the classification, matched rules, sorted required capabilities, authorized considered count, per-reason counts for steps 2–5, and the deciding factor (spec FR-005.5);
  - the text contains **no** restricted model ids and no `policy_restricted` count;
  - identical inputs produce identical strings.
- [ ] T040 [US3] Write `tests/unit/domain/test_router.py`:
  - `RoutingEngine.route` covers US3 scenarios 6–12 using the `models.test.yaml` registry;
  - **determinism (SC-003)**: 1,000 repetitions per request, plus a registry built from the reversed YAML order, give an identical `RoutingDecision.selected` and `RoutingDecision.reason`;
  - `RoutingDecision.policy_restricted_count` is populated but excluded from `reason`;
  - explicit requests produce `deciding_factor == explicit_request`.

### Implementation for Milestone 4

- [ ] T041 [P] [US3] Implement `evaluate_candidates(...)` in `src/intelliroute/domain/eligibility.py`. It runs steps 0–5 in order, returns `CandidateEvaluation` items, and raises the step-specific errors from T011. Makes T037 pass. Depends on T012, T033, T035.
- [ ] T042 [P] [US3] Implement `estimate_cost(model, input_tokens, reserved_output)` and `rank(candidates, classification) -> (selected, DecidingFactor)` in `src/intelliroute/domain/ranking.py`. The sort key is `(-priority, estimated_cost, model_id)` (research R7). Makes T038 pass.
- [ ] T043 [P] [US3] Implement `build_reason(...)` in `src/intelliroute/domain/explanation.py` using the deterministic template from data-model §2.8. It counts authorized models only. Makes T039 pass.
- [ ] T044 [US3] Implement `RoutingEngine.route(request: RoutingRequest, client: ClientContext, rules: RoutingRules) -> RoutingDecision` in `src/intelliroute/domain/router.py`: steps a–h of the plan.md §Routing workflow, combining T034, T035, T041, T042, and T043. Makes T040 pass. Depends on T034, T035, T041, T042, T043.
- [ ] T045 [US3] Write `tests/eval/test_routing_eligibility.py` (SC-005): route all 80 evaluation-dataset requests for 3 caller policy profiles against `tests/fixtures/models.test.yaml`, and assert 0 selections that are unavailable, lack a required capability, exceed the context window, or are unauthorized. Depends on T036, T044.

**Checkpoint**: User Story 3's routing logic is complete and fully verified in the domain layer
(spec SC-003 and SC-005).

---

## Phase 5: Milestone 5 — LiteLLM Integration (User Story 1, execution path)

**Goal**: Provider execution behind the `ModelExecutor` port: a deterministic mock executor, a
LiteLLM adapter, error mapping, and same-model retries (spec FR-006, FR-009.4).

**Independent Test**: `uv run pytest tests/unit/infrastructure/test_mock_executor.py tests/unit/infrastructure/test_litellm_error_mapping.py tests/integration/test_litellm_adapter.py tests/unit/application/test_retry.py` passes with the network blocked and no credentials.

### Tests for Milestone 5 (write first, confirm they fail)

- [ ] T046 [P] [US1] Write `tests/unit/infrastructure/test_mock_executor.py`. Cover each behavior in spec FR-006.2:
  - `echo` and `fixed` return content plus deterministic `TokenUsage`;
  - `timeout` raises a `transient_timeout` `ProviderError`;
  - `error` raises a `permanent` one;
  - `transient_then_success` fails once *per request*, then succeeds;
  - `no_usage` returns `ExecutionResult.usage is None`;
  - `malformed` raises `permanent`.

  Also check that `latency_ms` is respected and that no credentials or network are used.
- [ ] T047 [P] [US1] Write `tests/unit/infrastructure/test_litellm_error_mapping.py`. Cover every row of the research R12 table and malformed responses (no choices, no message). Check that the `ProviderError` only carries `error_class` and `status_code`, never provider message text.
- [ ] T048 [P] [US1] Write `tests/integration/test_litellm_adapter.py`, exercising the real `LiteLLMExecutor` through LiteLLM `mock_response=` with no network access:
  - the forwarded FR-001.6 parameters reach `acompletion`;
  - `num_retries=0` and the per-model `ModelDefinition.timeout_s` are passed;
  - `api_key` is read at call time from the environment variable named in `ModelDefinition.execution`;
  - the response is normalized to `ExecutionResult`, with `tool_calls` passed through unchanged;
  - after `harden_litellm()`, `suppress_debug_info` is True and `success_callback`/`failure_callback` are empty (research R13).
- [ ] T049 [P] [US1] Write `tests/unit/application/test_retry.py`:
  - with `Settings.retry_count` 0, 1, or 2, a transient error gives exactly `retry_count + 1` attempts;
  - a permanent error gives 1 attempt;
  - transient-then-success gives a result with `attempts == 2`;
  - a final-attempt timeout produces the `provider_timeout` outcome;
  - the attempt count and final `ProviderExecutionStatus` are always reported;
  - the model is never changed.

### Implementation for Milestone 5

- [ ] T050 [P] [US1] Implement `MockModelExecutor` in `src/intelliroute/infrastructure/llm/mock_executor.py`. Behavior comes from `ModelDefinition.execution` (`MockBehavior`), and usage from the token estimator (research R11). Makes T046 pass. Depends on T013, T033.
- [ ] T051 [P] [US1] Implement `LiteLLMExecutor` and `harden_litellm()` in `src/intelliroute/infrastructure/llm/litellm_executor.py`:
  - async `litellm.acompletion(model=provider_model, messages, api_key, api_base, timeout, num_retries=0, **forwarded)`;
  - normalizes the response, measures `provider_latency_ms`, and maps exceptions per research R12;
  - never logs content.

  **Open item CHK017**: research R12 classifies `APIConnectionError` as transient, but spec FR-009.4 lists only timeout, rate limit, and 5xx. Implement R12, keep it isolated in one mapping table, and get owner confirmation before closing this task. Makes T047 and T048 pass. Depends on T013.
- [ ] T052 [US1] Implement `CompositeExecutor` in `src/intelliroute/infrastructure/llm/composite_executor.py`. It dispatches by `ModelDefinition.provider` (`mock` → mock executor, anything else → LiteLLM executor). Add the dispatch test to `tests/unit/infrastructure/test_mock_executor.py`. Depends on T050, T051.
- [ ] T053 [P] [US1] Implement `RetryPolicy.run(call) -> ExecutionOutcome(result | error, attempts, provider_execution_status, provider_status_code)` in `src/intelliroute/application/retry.py` (research R2): transient-only retries on the same model, up to `Settings.retry_count`. Makes T049 pass. Depends on T011, T013.

**Checkpoint**: Execution works end to end against mock models, and the LiteLLM adapter is
verified without network access.

---

## Phase 6: Milestone 6 — API Integration (User Stories 1, 2, 4, 5, 6)

**Goal**: Authenticated, OpenAI-compatible endpoints that connect classification, routing,
execution, errors, and routing metadata.

**Independent Test**: `uv run pytest tests/integration tests/contract` passes. Quickstart S1–S16
behave as documented against `config/models.mock.yaml`.

### User Story 2 — API key authentication

- [ ] T054 [P] [US2] Write `tests/unit/infrastructure/test_key_store.py`: a matching key → `ClientContext`; an unknown key → `None`; a disabled client → `None`; `hmac.compare_digest` is evaluated against **all** configured hashes (verified with a spy); the plaintext key is never stored.
- [ ] T055 [P] [US2] Write `tests/integration/test_auth.py`:
  - US2 scenarios 1–4;
  - missing, unknown, and disabled keys return **identical** 401 bodies apart from `request_id` (spec FR-002.2), with `code` `invalid_api_key`;
  - a malformed `Authorization` header (not Bearer) → 401;
  - `/v1/chat/completions` and `/v1/models` need authentication, `/health` doesn't;
  - a spy executor is never called on a 401;
  - the `auth_rejected` log event contains no key, hash, or prompt text;
  - no `routing_decision` event is emitted.
- [ ] T056 [US2] Implement `ApiKeyStore.authenticate(raw_key) -> ClientContext | None` in `src/intelliroute/infrastructure/security/key_store.py` (research R9), using `ApiClient.key_sha256`, `ApiClient.enabled`, and `ApiClient.policies`. Makes T054 pass. Depends on T009, T023.
- [ ] T057 [US2] Implement the `require_client` dependency in `src/intelliroute/api/dependencies.py` (strict `Bearer <key>` parsing; on failure, log `auth_rejected` and raise the 401 handled in T063). Wire `ApiKeyStore` into the `api/app.py` lifespan. Depends on T027, T056.

### User Story 1 — Chat completion and model list

- [ ] T058 [P] [US1] Define the chat API schemas in `src/intelliroute/api/schemas/chat.py` (data-model §4):
  - `ChatCompletionRequest`: the supported parameter set and validation rules from spec FR-001.6 and data-model §4. Unknown fields are ignored and never forwarded; `stream=true` and `n>1` are rejected; at least one `user` message must have non-blank text;
  - `ChatMessage`, citing data-model.md `ChatMessage.role` and `ChatMessage.content`;
  - `ContentPart`;
  - `ChatCompletionResponse`, with `model` set to the public id (spec FR-008.2) and nullable `usage`;
  - `RoutingMetadata`, citing data-model.md `RoutingMetadata` fields.

  Depends on T008.
- [ ] T059 [P] [US1] Write `tests/unit/api/test_chat_schemas.py`. Cover each validation rule in data-model §4, with `param` reported as the field path; check that unknown fields are dropped and that the content-part and tool-call shapes are accepted. Depends on T058.
- [ ] T060 [US1] Implement `RoutingRecord` in `src/intelliroute/application/records.py`, citing data-model.md `RoutingRecord.request_id`, `.client_id`, `.requested_model`, `.classification`, `.matched_rules`, `.required_capabilities`, `.selected_model`, `.provider`, `.deciding_factor`, `.routing_reason`, `.excluded_counts`, `.policy_restricted_count`, `.attempts`, `.provider_execution_status`, `.provider_status_code`, `.latency_ms`, `.provider_latency_ms`, `.usage`, `.estimated_cost_usd`, `.status`. It provides:
  - `to_log_dict()` (operator view, allowlisted fields);
  - `to_client_metadata()` (the `RoutingMetadata` fields only; no `policy_restricted_count`, `matched_rules`, or `excluded_counts`);
  - `headers()` (the `X-IntelliRoute-*` headers, leaving out unknown values).

  Add `tests/unit/application/test_records.py`, covering field presence per data-model §2.11, cost from usage × prices, and redaction. Depends on T010.
- [ ] T061 [US1] Implement `ChatCompletionService.complete(request, client) -> ChatOutcome` in `src/intelliroute/application/chat_service.py`:
  - build `RoutingRequest` from the API request (data-model §2.5 fields; only `user_texts` carries content into the domain);
  - call `RoutingEngine.route`;
  - run `RetryPolicy.run(executor.execute(...))`;
  - compute the cost and build the `RoutingRecord`;
  - emit **exactly one** `routing_decision` log event in a `finally` block on every path;
  - raise typed errors carrying the record on failure.

  Add `tests/unit/application/test_chat_service.py`, using a fake executor and a log capture. Depends on T044, T052, T053, T060.
- [ ] T062 [P] [US5] Write `tests/integration/test_errors.py`. Cover every row of spec FR-009.2, through HTTP:
  - an app built from `models.empty.yaml` → 503 `no_available_models`;
  - an all-unavailable registry (optional credentials unset) → 503 `no_available_models`;
  - an unknown model and a restricted model → byte-identical 404 `model_not_found` bodies apart from `request_id`;
  - a capability found only on a restricted model → 422 that doesn't reveal the model;
  - an authorized, capable, unavailable model → 503 `no_eligible_model`;
  - a context window exceeded on every model → 503 `no_eligible_model`;
  - a client with no authorized models → 403;
  - `mock-timeout` → 504 after `retry_count + 1` attempts;
  - `transient_then_success` → 200 with `intelliroute.attempts == 2`;
  - `error` → 502, without retry;
  - `malformed` → 502; `no_usage` → 200 with `usage: null`;
  - `stream=true`, `n=2`, empty messages, an invalid role, or blank user text → 400 with `param`;
  - an injected unexpected exception → 500 `internal_error` with no traceback.

  In every case, assert the OpenAI error envelope and `request_id`, and that a unique prompt marker string never appears in any body (SC-007). Depends on T029.
- [ ] T063 [US5] Implement the exception handlers in `src/intelliroute/api/errors.py`:
  - map each domain or application error to `ErrorResponse` with the HTTP status, `type`, and `code` from spec FR-009.2;
  - Pydantic `RequestValidationError` → 400 `invalid_request` with `param` set to the dotted field path (replacing FastAPI's default 422);
  - authentication → 401;
  - anything unexpected → 500 `internal_error`, logging only the exception class;
  - attach `X-IntelliRoute-*` headers from the record when present.

  Register the handlers in `api/app.py`. Depends on T011, T025, T027.
- [ ] T064 [US1] Implement `POST /v1/chat/completions` in `src/intelliroute/api/routes/chat.py`:
  - `require_client` → `ChatCompletionService.complete` → `ChatCompletionResponse`, including `intelliroute` from `to_client_metadata()` and the `X-IntelliRoute-*` headers;
  - `model` is the selected public id;
  - `choices[].message.tool_calls` and null content are passed through (spec FR-008.3).

  Wire `CompositeExecutor`, `RoutingEngine`, `RetryPolicy`, and the service into the `api/app.py` lifespan; call `harden_litellm()` at startup. Depends on T057, T058, T061, T063.
- [ ] T065 [P] [US1] Write `tests/integration/test_chat_completions.py`:
  - US1 scenarios 1–4;
  - quickstart S3–S7 (simple, structured, complex, determinism over 20 calls, explicit model);
  - US3 scenarios end to end through HTTP (classification and selection visible in `intelliroute`);
  - tool definitions and image parts route only to `tool_calling`/`vision` models, and tool-call responses are returned unchanged;
  - an unknown extra request field is ignored and not forwarded (spy executor).

  Depends on T064.
- [ ] T066 [P] [US1] Write `tests/contract/test_openapi_contract.py`. Load `specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml` with PyYAML and assert that real responses from the chat, error, model-list, and health endpoints contain every `required` field with the declared enum values and nullability. No new dependency. Depends on T064.
- [ ] T067 [P] [US1] Write `tests/contract/test_openai_sdk_compat.py` (SC-001a). Create an `openai.AsyncOpenAI(base_url="http://testserver/v1", api_key=<test key>, http_client=httpx.AsyncClient(transport=ASGITransport(app)))` and run `chat.completions.create(model="auto", ...)` and `models.list()`. Each documented error status must raise the SDK's standard exception class: `AuthenticationError` 401, `BadRequestError` 400, `NotFoundError` 404, `UnprocessableEntityError` 422, `PermissionDeniedError` 403, `InternalServerError` for 5xx. The traffic stays in-process. Depends on T064.
- [ ] T068 [P] [US1] Define `ModelList` and `ModelInfo` in `src/intelliroute/api/schemas/models.py`, citing data-model.md `ModelInfo` fields; never `provider_model`, `api_key_env`, or `api_base`. Depends on T008.
- [ ] T069 [US1] Implement `GET /v1/models` (authenticated, spec FR-001.5) in `src/intelliroute/api/routes/models.py`, using `registry.authorized_for(client.policies)`. Register it in `api/app.py`. Depends on T057, T068.
- [ ] T070 [P] [US1] Write `tests/integration/test_models_endpoint.py`:
  - only authorized models are listed, and the restricted count isn't exposed;
  - entries include availability and priorities;
  - no credential references or provider strings appear;
  - 401 without a key.

  This also closes checklist gap CHK001 for FR-001.5. Depends on T069.

### User Story 6 — Routing metadata

- [ ] T071 [P] [US6] Write `tests/integration/test_routing_metadata.py`:
  - **exactly one** `routing_decision` event per authenticated request, for success and for every FR-009.2 failure path;
  - the fields present match the data-model §2.11 presence column;
  - `provider_execution_status` is `not_executed` for pre-execution failures;
  - `latency_ms ≥ provider_latency_ms`;
  - `policy_restricted_count` appears in the log but never in responses;
  - no prompt or response text, key, hash, `api_key_env`, or `api_base` in any record;
  - `X-IntelliRoute-*` headers are present on failures where values are known (US6 scenarios 1–3).

  Depends on T064.

### User Story 4 — Configuration lifecycle

- [ ] T072 [P] [US4] Write `tests/integration/test_configuration_lifecycle.py`. Cover US4 scenarios 1–7 by building the app from temporary YAML files:
  - adding a model or swapping priorities changes routing after the app is rebuilt, with no code change (SC-008);
  - `enabled: false` removes the model from selection;
  - each invalid-config class makes lifespan startup fail with a message that names the entry and field;
  - a missing required credential makes startup fail, naming the provider, model, and variable, and no value appears in the output;
  - a missing optional credential leaves the model unavailable (`credentials_missing`), and the app still serves other models;
  - a mock-only config starts with no credentials.

  Depends on T064.

**Checkpoint**: All six user stories work end to end against mock providers. The automated suite
passes with no credentials and no network access.

---

## Phase 7: Milestone 7 — Quality and Documentation (Polish & Cross-Cutting)

**Purpose**: Complete the test coverage, run the quality gates, write the documentation, and
package the app.

- [ ] T073 Audit test coverage against the spec. Every acceptance scenario (US1–US6), every Edge Cases bullet, every FR-009.2 row, and SC-002, SC-003, SC-005, SC-006, SC-007, SC-008, and SC-010 must map to at least one test. Add a `# covers: US3-7, FR-009.2/404, …` comment to each test, and write the missing tests in the existing files under `tests/unit/`, `tests/integration/`, and `tests/contract/`. Outcome: no uncovered acceptance criterion. Depends on T045, T062, T065–T067, T070–T072.
- [ ] T074 Validate error handling and authentication. Run `uv run pytest tests/integration/test_errors.py tests/integration/test_auth.py -v` and the manual quickstart scenarios S2, S8, S9, S13, S14, S15, and S16 against `uv run uvicorn intelliroute.main:app`. Fix any deviation from spec FR-002 and FR-009. Depends on T073.
- [ ] T075 Run the formatting and lint gates over `src/intelliroute/` and `tests/`: `uv run ruff format .`, `uv run ruff check .`, and `uv run mypy src` (strict). Fix every finding. Outcome: all three exit 0. Depends on T073.
- [ ] T076 [P] Create the performance benchmark (research R20, SC-009):
  - `tests/fixtures/models.bench.yaml`: 20 `echo` mock models with 0 ms latency, across 4 policies;
  - `tests/perf/bench_overhead.py` (marker `perf`): 1 Uvicorn worker on loopback, 50 closed-loop clients, 500 warm-up and 10,000 measured requests, 3 runs, overhead = `latency_ms − provider_latency_ms` from the captured `routing_decision` records; reports p50, p95, and p99 plus the hardware; asserts the median-run p95 ≤ 50 ms with 0 errors.

  Depends on T064.
- [ ] T077 [P] Create a multi-stage `Dockerfile` (builder: `uv sync --frozen --no-dev`; runtime: `python:3.11-slim`, non-root user, `uvicorn intelliroute.main:app`, `config/` mounted read-only) and a `.dockerignore` that excludes `.env`, `.venv`, `tests`, `specs`, and `config/clients*.yaml` except the example (NFR-013, plan.md §Dependency management). Depends on T064.
- [ ] T078 [P] Rewrite `README.md`:
  - what IntelliRoute does;
  - prerequisites;
  - install (`uv sync`), configure (`.env.example`, `config/`), run, test (`uv run pytest`, eval, perf), and Docker;
  - an API usage summary with PowerShell/curl and OpenAI SDK (`base_url`) examples;
  - the error-code table from spec FR-009.2;
  - links to `docs/` and the spec folder.

  Depends on T064.
- [ ] T079 [P] Write `docs/api.md`. Document the endpoints, the request parameter set (FR-001.6), the response with the `intelliroute` extension and `X-IntelliRoute-*` headers, the error envelope and codes, and examples for auto routing, explicit models, structured output, and tools. Link `specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml` as the authoritative contract. Depends on T064.
- [ ] T080 [P] Write `docs/configuration.md`. Document every environment variable, the `models.yaml`/`routing.yaml`/`clients.yaml` structure (linking contracts/configuration.md), the `required`/`optional` credential policy, how to generate an API key and its SHA-256 hash, which files must never be committed, and how to run in mock-only mode. Make sure `.env.example` and `config/*.yaml` match it. Depends on T024.
- [ ] T081 [P] Write `docs/architecture.md`. Cover the layers and the dependency rule (and how `tests/unit/test_layering.py` enforces it), the routing workflow and eligibility steps 0–5, the error mapping, security design, observability scope (constitution v1.1.0 phased adoption), and the key decisions and trade-offs (summarized from plan.md, linking research.md). Depends on T064.
- [ ] T082 Run the full quickstart validation (`specs/001-multi-llm-gateway-mvp/quickstart.md` §1–6): install, the automated gates, local run with S1–S16, the Docker check, `uv run pytest tests/eval -s`, and `uv run pytest -m perf -s` on reference hardware. Record the results (SC-001b, SC-004, SC-009) in the pull request description. Depends on T074–T081.
- [ ] T083 Do the pre-merge constitution compliance review of the branch diff against `main`, and record the outcome in `specs/001-multi-llm-gateway-mvp/checklists/gateway.md`:
  - no secrets, `.env`, or real clients file in the diff;
  - the layering test passes;
  - LiteLLM hardening is applied;
  - Principle V phased-adoption conditions 1–3 are met;
  - a follow-up issue exists for the "Gateway metrics & tracing" feature (condition 4);
  - the open item CHK017 is resolved with the owner.

  Depends on T082.

---

## Dependencies & Execution Order

### Phase (milestone) dependencies

```text
Phase 1 Setup (M1a)
   └─► Phase 2 Foundational (M1b + M2)            ── BLOCKS everything below
          ├─► Phase 3 Classification (M3, US3)
          │      └─► Phase 4 Routing Engine (M4, US3)
          │                 └───────────────┐
          ├─► Phase 5 LiteLLM Integration (M5, US1) ── can run in parallel with Phases 3–4
          │                 └───────────────┤
          └────────────────────────────────►Phase 6 API Integration (M6: US2, US1, US5, US6, US4)
                                                   └─► Phase 7 Quality & Docs (M7)
```

### User story dependencies

| Story | Delivered in | Depends on |
|-------|--------------|------------|
| US3 Routing (P1) | Phases 3–4 | Foundational only. Fully testable in the domain layer. |
| US2 Authentication (P1) | Phase 6 (T054–T057) | Foundational only. Testable through `/health` and the 401 paths, without US1. |
| US1 Unified gateway (P1) | Phases 5–6 | US3 (routing), US2 (authentication dependency), M5 execution |
| US5 Errors (P2) | Phase 6 (T062–T063) | T063 depends on Foundational only; T062 runs once US1's endpoint exists |
| US6 Metadata (P3) | Phase 6 (T071), with records in T060 | US1 |
| US4 Configuration (P2) | Loader in Phase 2; lifecycle tests in T072 | US1 (to observe routing changes over HTTP) |

### Within each milestone

- Write the tests first and confirm they fail, then implement until they pass.
- Order: domain types → domain services → application → infrastructure adapters → API.
- A milestone is complete only when its **Independent Test** command passes.

---

## Parallel Opportunities

- **Phase 1**: T005, T006, and T007 run in parallel once T004 is done.
- **Phase 2**: T008 first; then T009, T011, T015, T016, T019, and T025 in parallel; then T010, T012, T013, and T026 in parallel; then T014, T017, and T018 in parallel.
- **Phases 3–4 and Phase 5 are independent tracks** after Phase 2. One developer can build classification and routing while another builds the executors and retry.
- **Phase 3**: tests T030, T031, and T032 together; then T033 and T035 together.
- **Phase 4**: tests T037, T038, and T039 together; then T041, T042, and T043 together.
- **Phase 5**: tests T046–T049 together; then T050, T051, and T053 together.
- **Phase 6**: T054, T055, T058, T059, T062, and T068 can all start once their dependencies are done; after T064, the test tasks T065, T066, T067, T071, and T072 run together.
- **Phase 7**: T076–T081 run in parallel.

## Parallel Example: Milestone 4 (US3 Routing Engine)

```text
# Tests first, together:
Task: "T037 Eligibility step tests in tests/unit/domain/test_eligibility.py"
Task: "T038 Ranking and tie-break tests in tests/unit/domain/test_ranking.py"
Task: "T039 Explanation tests in tests/unit/domain/test_explanation.py"

# Then implementations, together:
Task: "T041 evaluate_candidates in src/intelliroute/domain/eligibility.py"
Task: "T042 rank/estimate_cost in src/intelliroute/domain/ranking.py"
Task: "T043 build_reason in src/intelliroute/domain/explanation.py"

# Then combine them:
Task: "T044 RoutingEngine in src/intelliroute/domain/router.py"
```

## Parallel Example: Milestone 6 after T064

```text
Task: "T065 Chat completion integration tests"
Task: "T066 OpenAPI contract tests"
Task: "T067 OpenAI SDK compatibility test"
Task: "T071 Routing metadata tests"
Task: "T072 Configuration lifecycle tests"
```

---

## Implementation Strategy

### MVP first

1. Phases 1–2: the foundation and registry, with `/health` serving.
2. Phases 3–4: routing is proven in the domain layer (US3); **stop and validate** with SC-003 and SC-005.
3. Phase 5: execution against mock models.
4. Phase 6, up to T064: an authenticated end-to-end chat request (US2 + US1). This is the
   **minimum demonstrable MVP** (quickstart S1–S7).
5. The rest of Phase 6: complete errors (US5), metadata (US6), and configuration lifecycle (US4).
6. Phase 7: quality gates, documentation, Docker, and the quickstart validation.

### Incremental delivery

Commit after each task or logical group. Open the pull request into `main` at the end of each
milestone, with the milestone's Independent Test output in the description.

---

## Notes

- **Out of scope; do not implement**: streaming, `n > 1`, provider fallback or failover, incoming
  rate limiting, semantic caching, ML-based routing, Redis, PostgreSQL, Prometheus, Langfuse, hot
  reload, admin APIs, gateway-executed tools, Kubernetes (spec §Out of Scope).
- **Open items carried into implementation**:
  - CHK017 (whether a connection error counts as transient), which affects T051;
  - the human labeling of the evaluation dataset, which gates T036;
  - the other unresolved `checklists/gateway.md` items don't block any task.
- The `[P]` tasks touch different files and have no unfinished dependencies.
- No test may call a real provider. Any test that needs network access is a defect.
