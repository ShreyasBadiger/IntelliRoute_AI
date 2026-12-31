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
(spec FR-007.5); Pre-Implementation Gate G1 is satisfied. Prometheus and Langfuse are **not** part of
these tasks; they belong to the deferred feature
[specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md). The approved
deviations D-1 to D-4 are recorded in plan.md Complexity Tracking.

**Amendment A1 (2026-12-31, free-tier providers)**: GroqCloud and OpenRouter are added as
providers, with explicit paid-model authorization (spec FR-003.3, FR-003.4, FR-006.4, FR-010.5,
FR-010.6; research R24). Task IDs are never renumbered, so the new tasks **T084–T087** are
appended and placed in the phase where they run. T084 and T085 amend completed Phase 2 work and
must finish before Phase 3. Pending tasks affected by the amendment carry an "(A1)" note.

**Phase 7 readiness remediation (2026-12-31)**: the new tasks **T088–T090** correct Phase 6
behavior that the Phase 7 readiness analysis found inconsistent with the constitution or the
clarified spec (findings C1, C2, M1, M2, L1, L2). They come first in Phase 7. Completed tasks keep
their status; the affected acceptance tests are updated by these new tasks.

**Tests**: Required. The spec requires them (NFR-009, NFR-010, SC-003 to SC-010) and so does
constitution Principle VI. Within each milestone, write the test tasks first and confirm they
**fail** before starting the implementation tasks. No test may call a real or paid provider
(constitution Principle VI). The autouse network guard (T006) enforces this for every test,
without exception. Real-provider checks exist only as the standalone manual script
`scripts/live_smoke.py` (T087), which is not a test, is never collected by pytest, and never runs
in CI.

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

## Pre-Implementation Gates

These conditions MUST hold **before T001 starts** and stay true until this feature is merged.
They are prerequisites, not tasks, so they have no task ID and are not performed during
implementation.

| Gate | Requirement | Source | Status |
|------|-------------|--------|--------|
| G1 | The tracked metrics-and-tracing feature specification `specs/002-gateway-observability/spec.md` ("Gateway Metrics and Distributed Tracing") exists **and is committed to the repository**, so it is tracked. Verify with `git ls-files specs/002-gateway-observability/spec.md`, which must print the path. | Constitution v1.1.0 Principle V, phased-adoption condition 4; plan.md Constitution Check row V | ✅ **Satisfied** (verified 2026-12-31): committed in `343adbe` ("docs: apply analysis remediation decisions and add observability spec stub (002)"); `git ls-files` prints the path. |

- G1 is satisfied, so T001 may start.
- If G1 stops holding (the file is deleted or renamed, or the feature is abandoned without a
  replacement), **stop implementation**. Without it, the constitution no longer allows this MVP
  to defer Prometheus and Langfuse.
- *Completing* feature 002 is **not** a prerequisite for this MVP. It is required before any
  production deployment that serves external traffic.

---

## Phase 1: Setup — Milestone 1 (Project Foundation, part 1)

**Purpose**: Turn the `uv init` scaffold into the planned project, with tooling and test
safeguards.

- [X] T001 Replace the `uv init` scaffold. In `pyproject.toml`, set `name = "intelliroute"`, `requires-python = ">=3.11"`, the description, and the `uv_build` module name `intelliroute`, and remove the `proj` script entry. Set `.python-version` to `3.11`. Delete `src/proj/__init__.py`. Outcome: `uv sync` succeeds on Python 3.11 (NFR-001, NFR-012). *Implementation note (owner decision during Phase 1)*: `.python-version` is `3.12`, because the project environment `proj_venv` was rebuilt on the installed Python 3.12. `requires-python = ">=3.11"` is unchanged, so NFR-001 still holds, and the container target stays `python:3.11-slim` (T077).
- [X] T002 Add dependencies with uv (research R17): runtime `uv add fastapi "uvicorn[standard]" "pydantic>=2" pydantic-settings litellm pyyaml`, with an upper bound on LiteLLM's minor version; dev `uv add --dev pytest pytest-asyncio httpx ruff mypy types-PyYAML openai`. Commit the generated `uv.lock`. Outcome: `uv sync --frozen` reproduces the environment. Files: `pyproject.toml`, `uv.lock`. Depends on T001.
- [X] T003 Configure tooling in `pyproject.toml`:
  - ruff: lint and format, line length 100, target py311.
  - mypy: strict for `src/intelliroute`, with the PyYAML stubs.
  - pytest: `testpaths = ["tests"]`, `asyncio_mode = "auto"`, a registered `perf` marker, and default `addopts = "-m 'not perf'"`.

  Outcome: `uv run ruff check .`, `uv run mypy src`, and `uv run pytest` all run (with no tests yet). Depends on T002.
- [X] T004 Create the package and test skeleton from plan.md §Project Structure, with empty `__init__.py` files:
  - `src/intelliroute/__init__.py` (with `__version__`);
  - `src/intelliroute/{api,api/routes,api/schemas,application,domain,infrastructure,infrastructure/config,infrastructure/security,infrastructure/llm}/__init__.py`;
  - test directories `tests/{support,unit/domain,unit/application,unit/infrastructure,unit/api,integration,contract,eval,perf,fixtures}`;
  - an empty `docs/` directory, for T079–T081.

  Depends on T001.
- [X] T005 [P] Update `.gitignore` to ignore `.env`, `config/clients*.yaml` except `!config/clients.example.yaml`, `.venv`, `.mypy_cache`, `.ruff_cache`, and `.pytest_cache`. Create `.env.example` with every variable from contracts/configuration.md §4: the `INTELLIROUTE_*` defaults (including `INTELLIROUTE_RETRY_COUNT=2`, `INTELLIROUTE_RETRY_BACKOFF_BASE_S=0.5`, `INTELLIROUTE_TOTAL_DEADLINE_S=60`, `INTELLIROUTE_MAX_REQUEST_BYTES=1048576`, `INTELLIROUTE_MAX_MESSAGES=256`, `INTELLIROUTE_MAX_IMAGES=0`, `INTELLIROUTE_LOG_QUEUE_CAPACITY=10000`), plus `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, and `GEMINI_API_KEY` left empty. Outcome: `git status` never shows `.env` or a real clients file (NFR-008). *(A1: T084 adds empty `GROQ_API_KEY` and `OPENROUTER_API_KEY`.)*
- [X] T006 [P] Create `tests/conftest.py` with an autouse fixture (research R18). It patches `socket.socket.connect` to raise for any non-loopback address, and it unsets `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, and every `INTELLIROUTE_*` variable. Add `tests/unit/test_network_guard.py`, which proves that a connection to a public IP raises and loopback is allowed. Outcome: SC-010 and NFR-010 are enforced for the whole suite. Depends on T004.
- [X] T007 [P] Create `tests/unit/test_layering.py`. It walks the modules under `src/intelliroute/` with `ast` and asserts the plan.md §Architecture dependency rule:
  - `domain` imports only the standard library and `intelliroute.domain`, and explicitly not `intelliroute.api`, `intelliroute.application`, or `intelliroute.infrastructure`;
  - `application` imports only the standard library, `intelliroute.domain`, and `intelliroute.application`, and explicitly not `intelliroute.api`, `intelliroute.infrastructure`, `fastapi`, `starlette`, `pydantic`, `pydantic_settings`, or `litellm`;
  - only `infrastructure/llm` imports `litellm`;
  - the direction stays `api → application → domain ← infrastructure`, so no module imports `intelliroute.api` except other `intelliroute.api` modules and `intelliroute.main`.

  Each forbidden import gets its own failing-case test, using a temporary module written to `tmp_path`. This covers spec NFR-014 checks 2 and 3. Depends on T004.

**Checkpoint**: The project installs, the tooling runs, and the safety tests pass.

---

## Phase 2: Foundational — Milestone 1 (part 2) and Milestone 2 (Model Registry)

**Purpose**: The domain types, settings, logging, model registry, configuration loading, and app
factory with the health endpoint. Every later milestone needs these.

**⚠️ CRITICAL**: No user-story work can begin until this phase is complete.

### Domain foundations

- [X] T008 [P] Define the domain enums in `src/intelliroute/domain/types.py` as `enum.StrEnum`, using exactly the values in data-model.md §1: `Classification`, `Capability`, `Provider`, `AvailabilityReason`, `ExclusionReason`, `DecidingFactor`, `ExecutionStatus`, `ProviderErrorCategory`, `ProviderExecutionStatus`, `CredentialPolicy`, `MockBehaviorKind`. Keep the `ExclusionReason` members in evaluation order. *(A1: `Provider.GROQ`, `Provider.OPENROUTER`, and `BillingTier` are added by T084.)*
- [X] T009 [P] Define frozen dataclasses for the configured entities in `src/intelliroute/domain/models.py`:
  - `ModelDefinition`, citing data-model.md `ModelDefinition.model_id`, `.provider`, `.provider_model`, `.capabilities`, `.context_window`, `.input_price_per_mtok`, `.output_price_per_mtok`, `.available`, `.availability_reason`, `.priorities`, `.allowed_policies`, `.timeout_s`, `.execution`;
  - `ExecutionTarget` and `MockBehavior` (the `ModelDefinition.execution` sub-fields), citing data-model.md §2.1 `MockBehavior.kind`, `MockBehavior.latency_ms` (≥ 0), `MockBehavior.fixed_content` (only with `fixed`), and `MockBehavior.retry_after_s` (≥ 0; only with `rate_limited`);
  - `ApiClient`, citing data-model.md §2.3 `ApiClient.client_id` (pattern `^[a-z0-9][a-z0-9._-]{0,63}$`, unique), `ApiClient.key_sha256` (32 bytes, unique across clients, never logged), `ApiClient.enabled`, and `ApiClient.policies` (every entry exists in the registry's policies);
  - `ClientContext(client_id, policies)` (data-model.md §2.3);
  - `RoutingRules`, citing data-model.md §2.4 `RoutingRules.moderate_min_tokens`, `.moderate_min_turns`, `.complex_min_tokens`, `.complex_min_turns`, `.long_context_min_tokens`, `.default_output_reserve_tokens`, `.reasoning_keywords`, `.extraction_keywords`, `.classification_capabilities`, and the §2.4 rules: `moderate_min_tokens < complex_min_tokens < long_context_min_tokens`, `moderate_min_turns < complex_min_turns`, and keyword lists of non-empty lowercase strings with no duplicates.

  Use `Decimal` for prices. Mapping fields are frozen (for example with `types.MappingProxyType`). Depends on T008. *(A1: `ModelDefinition.billing` is added by T084.)*
- [X] T010 [P] Define frozen dataclasses for the per-request entities in `src/intelliroute/domain/routing_types.py`:
  - `RoutingRequest`, citing data-model.md `RoutingRequest.requested_model`, `.user_texts`, `.text_part_chars`, `.message_count`, `.turn_count`, `.image_count`, `.has_tools`, `.structured_output_requested`, `.max_output_tokens`;
  - `ClassificationResult` (`.classification`, `.matched_rules`, `.estimated_input_tokens`);
  - `CandidateEvaluation` (`.model_id`, `.eligible`, `.exclusion`, `.priority`, `.estimated_cost_usd`);
  - `RoutingDecision` (`.classification`, `.required_capabilities`, `.mode`, `.selected`, `.deciding_factor`, `.candidates`, `.considered_count`, `.excluded_counts`, `.policy_restricted_count`, `.reason`);
  - `ExecutionResult` (`.message`, `.finish_reason`, `.usage`, `.attempt_latency_ms`, `.provider_response_id`);
  - `TokenUsage` and `AssistantMessage`.

  Depends on T008, T009. *(Phase 3 owner-approved resolution: `RoutingRequest.all_text_chars` is replaced by `RoutingRequest.text_part_chars` (data-model.md §2.5), with `all_text_chars` kept as a derived property, so T033 can apply FR-005.7 per text part.)*
- [X] T011 [P] Define the domain errors in `src/intelliroute/domain/errors.py`: `NoAvailableModelsError`, `ModelNotFoundError`, `NoAuthorizedModelsError`, `UnsupportedCapabilityError(unsatisfied)`, `NoEligibleModelError(excluded_counts)` (data-model §2.8 error table), and `ProviderError`, citing data-model.md `ProviderError.category`, `.status_code`, `.error_class`, `.retry_after_s`. Error messages must never carry provider text or model ids other than the one requested. Depends on T008.
- [X] T012 Implement `ModelRegistry` in `src/intelliroute/domain/registry.py`, citing data-model.md `ModelRegistry.models` and `ModelRegistry.policies`. Methods: `get(model_id)`, `available_count()`, `authorized_for(policies)`. Sort the models by `model_id` when the registry is built, and allow an empty registry. Depends on T009.
- [X] T013 [P] Define the ports in `src/intelliroute/domain/ports.py`:
  - the `ModelExecutor` protocol: `async execute(model: ModelDefinition, request: ProviderRequest, timeout_s: float) -> ExecutionResult`, which raises `ProviderError`;
  - the `Clock` protocol: `monotonic() -> float` and `async sleep(seconds: float)`, so retry and deadline logic can be tested with a fake clock. Also a `SystemClock` default built on `time.monotonic` and `asyncio.sleep` (standard library only);
  - the frozen `ProviderRequest` dataclass, citing data-model.md `ProviderRequest.messages`, `.params`, `.user`. It is the only full-content carrier, passed to the executor without being read by routing logic.

  Depends on T010, T011.
- [X] T014 [P] Write `tests/unit/domain/test_registry.py`:
  - the registry is sorted regardless of input order;
  - an empty registry works (`available_count() == 0`);
  - `authorized_for` returns only models whose policies intersect the caller's, preserving the sorted order;
  - `get` on an unknown id returns `None`.

  Depends on T012.

### Settings and logging (Milestone 1)

- [X] T015 [P] Implement `Settings` in `src/intelliroute/infrastructure/config/settings.py` using pydantic-settings with prefix `INTELLIROUTE_` and `.env` support, citing data-model.md `Settings.models_file`, `.routing_file`, `.clients_file`, `.default_timeout_s`, `.retry_count`, `.retry_backoff_base_s`, `.total_deadline_s`, `.max_request_bytes`, `.max_messages`, `.max_images`, `.log_queue_capacity`, `.log_level`, `.host`, `.port`. Only the composition root (`api/app.py`) reads `Settings`. Depends on T004.
- [X] T016 [P] Implement structured logging in `src/intelliroute/infrastructure/logging.py` (research R14):
  - a JSON-lines formatter (`timestamp`, `level`, `logger`, `event`, extra fields);
  - `request_id` and `client_id` context variables, plus a filter that stamps them on each record as it is created;
  - `configure_logging(level, queue_capacity) -> QueueListener`, which installs a single root handler: a small `QueueHandler` subclass over a **bounded** `queue.Queue(maxsize=queue_capacity)` (data-model.md `Settings.log_queue_capacity`, default 10,000). It returns a `logging.handlers.QueueListener` that owns the real console handler and does the writing on its own thread. Console and file writes never block the async request path;
  - **non-blocking enqueue**: the subclass overrides `enqueue` to use `put_nowait`;
  - **overflow handling**: on `queue.Full`, the record is dropped (the request is never blocked or failed) and a thread-safe `dropped_records` counter is incremented;
  - **dropped-log counter**: a `log_records_dropped` warning event (with the count since the last report) is written by the listener side at most once every 60 seconds while drops occur, and once at shutdown; the counter is readable in tests;
  - **safe shutdown**: `stop_logging(listener)` calls `QueueListener.stop()`, which flushes the queued records, and then reports any remaining drops.

  Standard library only (research R14). The caller starts and stops the listener (T027). Depends on T004.
- [X] T017 [P] Write `tests/unit/infrastructure/test_settings.py`:
  - defaults: retry 2, backoff 0.5, deadline 60, body 1,048,576, messages 256, images 0, log queue 10,000;
  - `retry_count` outside 0–2 is rejected;
  - `default_timeout_s` ≤ 0, `total_deadline_s` ≤ 0, `retry_backoff_base_s` < 0, `max_request_bytes` ≤ 0, `max_messages` < 1, `max_images` < 0, and `log_queue_capacity` < 1 are rejected;
  - a missing `clients_file` raises.

  Depends on T015.
- [X] T018 [P] Write `tests/unit/infrastructure/test_logging.py`:
  - each record is exactly one parseable JSON object;
  - `request_id` and `client_id` are present inside a context and absent outside it;
  - extra fields are serialized;
  - after configuration the root logger has exactly one handler, and it is a `QueueHandler`;
  - logging from a coroutine doesn't call the console handler on the event-loop thread (checked with a recording handler that notes its thread id);
  - stopping the listener flushes every queued record;
  - with a queue capacity of 2 and the listener not yet started, the third log call returns immediately (never blocks), the record is dropped, `dropped_records` becomes 1, and a `log_records_dropped` event with count 1 is written after the listener is started and stopped.

  Depends on T016.

### Model registry configuration (Milestone 2)

- [X] T019 [P] Create the test fixtures listed in plan.md §Project Structure:
  - `tests/fixtures/models.test.yaml`: at least 8 mock models across all classifications, capabilities, availability states, and 3 policies, including tie cases on priority and cost. It also has one mock model per `MockBehaviorKind` (data-model.md `MockBehavior.kind`), using these **standard ids**, which T024's `config/models.mock.yaml`, T062, and the quickstart also use:

    | Model id | Mock behavior |
    |----------|---------------|
    | `mock-general` | `echo` |
    | `mock-fixed` | `fixed` |
    | `mock-timeout` | `timeout` |
    | `mock-unreachable` | `connection_error` |
    | `mock-unstable` | `transient` (always retryable) |
    | `mock-ratelimited` | `rate_limited`, with `retry_after_s` |
    | `mock-error` | `error` |
    | `mock-flaky` | `transient_then_success` |
    | `mock-nousage` | `no_usage` |
    | `mock-malformed` | `malformed` |
    | `mock-slow` | `echo` with `latency_ms` > the test per-attempt timeout |
    | `mock-text` | `echo`; capabilities `chat` and `structured_output` only (no `vision`); allowed policy `text-only` only |

    `mock-general` declares the `vision` capability and allows the `general` policy. In addition to the 3 policy profiles, the fixture declares a `text-only` policy whose only model is `mock-text`.
  - `tests/fixtures/models.empty.yaml` (`models: []`);
  - `tests/fixtures/routing.test.yaml` (defaults);
  - `tests/fixtures/clients.test.yaml`: one client per policy profile (including a `general` client), one client whose only policy is `text-only` (used for the S16 / unsupported-`vision` 422 case), one disabled client, and one client authorized for no model.

  Test keys are random strings of at least 22 characters (spec FR-002.5), documented in a comment in `tests/conftest.py`. They are **test-only credentials**: allowed only in `tests/conftest.py` and `tests/fixtures/clients.test.yaml`, valid only for test apps built from test fixtures, and never usable against a live deployment or real provider. Depends on T004.
- [X] T020 Write `tests/unit/infrastructure/test_config_schemas.py`, with **one failing test for each rejection rule** in contracts/configuration.md §1, §2, and §3:
  - duplicate id, missing `chat`, unknown capability, provider, or classification, negative price, `context_window <= 0`, empty priorities or allowed_policies, undeclared policy;
  - `api_key_env` missing for openai, anthropic, or gemini; `api_base` missing for vllm, or containing userinfo or a query string; a `mock` block on a non-mock provider; `retry_after_s` on a mock behavior other than `rate_limited`; `mock` under `providers`; a bad `credentials` value; a required vllm model without `api_key_env`;
  - a literal `api_key` field; secret-looking values;
  - routing threshold ordering and keyword rules; a `routing.yaml` `version` other than 1;
  - clients: duplicate id or hash, bad hash format, unknown policy; a clients file `version` other than 1.

  Also assert that an empty `models: []` is valid and that error text names the file, entry index, id, and field path but never the offending value. Depends on T019.
- [X] T021 Implement the configuration schemas in `src/intelliroute/infrastructure/config/schemas.py` (Pydantic v2, `extra="forbid"`, `frozen=True`):
  - `ModelsFile`, citing data-model.md `ModelsFile.version`, `.policies`, `.providers`, `.models`;
  - `ProviderConfig` (`credentials: CredentialPolicy`);
  - `ModelConfig` and its sub-models, citing data-model.md `ModelConfig.id`, `.provider`, `.provider_model`, `.capabilities`, `.context_window`, `.pricing`, `.enabled`, `.priorities`, `.allowed_policies`, `.timeout_s`, `.api_key_env`, `.api_base`, `.mock` (with `MockBehavior.kind` restricted to the `MockBehaviorKind` values);
  - `RoutingFile`, mirroring the data-model.md §2.4 `RoutingRules` fields and enforcing their validation rules (`moderate_min_tokens < complex_min_tokens < long_context_min_tokens`, `moderate_min_turns < complex_min_turns`, keyword lists of non-empty lowercase strings with no duplicates), and citing data-model.md `RoutingFile.version`;
  - `ClientsFile` and `ClientConfig`, citing data-model.md `ClientsFile.version` and `ClientConfig.client_id`, `.key_sha256`, `.enabled`, `.policies`.

  Implement the multi-field checks and the secret-pattern scan from data-model §3.2 and research R10. Makes T020 pass. Depends on T008, T020. *(A1: the Groq/OpenRouter, `provider_model` prefix, `billing`, and `free_only_policies` rules are added by T084.)* *(Post-Phase 4: the reserved model id `auto` is rejected here and in `ModelDefinition`, per spec FR-001.2 and data-model.md `ModelDefinition.model_id`.)*
- [X] T022 Write `tests/unit/infrastructure/test_config_loader.py`:
  - the credential matrix from spec FR-010.4 and data-model §3.2: provider `required`/`optional`/undeclared/`mock` × variable set/unset/empty × model enabled/disabled, asserting either a startup failure that names the provider, model, and variable (never a value) or `availability_reason`;
  - client policies are checked against `ModelsFile.policies`;
  - registry order doesn't depend on YAML order;
  - one `config_loaded` event and one `model_unavailable` event per unavailable model, each without secret values.

  Depends on T019, T021.
- [X] T023 Implement `load_configuration(settings) -> LoadedConfig(registry, rules, clients)` in `src/intelliroute/infrastructure/config/loader.py`:
  - reads all three files with `yaml.safe_load` and validates them together; partial loading isn't allowed (FR-010.2);
  - checks cross-file policies;
  - maps to the domain objects (T009, T012), applying `Settings.default_timeout_s` when `ModelConfig.timeout_s` is null;
  - resolves credentials per FR-010.4;
  - raises `ConfigurationError` with a message that contains no values (FR-009.3).

  Makes T022 pass. Depends on T012, T015, T016, T021, T022.
- [X] T024 [P] Create the shipped configuration (contracts/configuration.md §1–3):
  - `config/models.yaml`: the real-provider example; OpenAI declared `credentials: required`, as quickstart S15 expects;
  - `config/models.mock.yaml`: mock models covering every classification, capability, policy, and mock behavior, using the standard mock ids from T019 (including `mock-general`, `mock-timeout`, and `mock-flaky`, which quickstart S7, S10, and S11 use). It declares the same `mock-text` model and `text-only` policy as T019. For quickstart S16:
    - a client with `policies: [text-only]` can reach only `mock-text`, which has no `vision`, so an image request returns 422 `unsupported_capability` naming `vision`;
    - a client with `policies: [general]` (the policy used by the developer key in quickstart §2 and by the `clients.example.yaml` entry, contracts/configuration.md §3) can reach `mock-general`, which declares `vision` and allows `general`, so the same request returns 200;
  - `config/routing.yaml` (defaults);
  - `config/clients.example.yaml`: one placeholder entry whose `key_sha256` matches no real key, plus comments explaining how to generate a key of at least 128 bits and put its hash in the git-ignored `config/clients.local.yaml`. **No usable key is shipped** (spec FR-002.5).

  Add `tests/unit/infrastructure/test_shipped_config.py`. It loads `models.mock.yaml` + `routing.yaml` + `clients.example.yaml` successfully with no credentials set. It also asserts that no **shipped** file (everything under `config/` and `docs/`, plus `README.md` and `specs/001-multi-llm-gateway-mvp/quickstart.md`) contains a plaintext key whose SHA-256 appears in any committed clients file. Test-only credentials in `tests/conftest.py` and `tests/fixtures/clients.test.yaml` are excluded by spec FR-002.5. The test also checks that the test fixture key hashes don't appear in any file under `config/`, so test keys can't authenticate against shipped configuration. Depends on T023.

### App factory and health endpoint (Milestone 1)

- [X] T025 [P] Define the API schemas `HealthResponse` (data-model.md `HealthResponse.status`, `.models_total`, `.models_available`, `.version`) in `src/intelliroute/api/schemas/health.py`, and `ErrorResponse` in `src/intelliroute/api/schemas/errors.py`, citing data-model.md `ErrorResponse.message`, `.type`, `.code`, `.param`, `.request_id`. `ErrorResponse.code` is restricted to the values listed there and in spec FR-009.2, including `payload_too_large`; `type` follows the data-model rule. Depends on T004.
- [X] T026 [P] Implement pure-ASGI request middleware in `src/intelliroute/api/middleware.py` (research R20, R21):
  - **Request id**: generates it per data-model.md `RoutingRecord.request_id`, stores it in the logging context variable, and records `t0` from an injected `Clock`.
  - **Body-size limit**: enforces `max_request_bytes`, received as a plain int from the composition root (data-model.md `Settings.max_request_bytes`). It returns 413 `payload_too_large` at once when `Content-Length` is too large; otherwise it wraps `receive`, counts bytes, and aborts with 413 once the count passes the limit, never buffering more. It runs before body parsing and authentication, logs one `request_rejected` event (request id, reason, declared length; no client id, no body), and produces no routing record. *(Phase 7 remediation: a body streamed past the limit after authentication now gets one minimal record, T088.)*
  - **Headers**: sets `X-IntelliRoute-Request-Id` on **every** response, including 401, 413, 4xx, and 500 (spec FR-007.5).
  - **Latency finalization**: when the app sends `http.response.start`, if `request.state` holds a record implementing a small `FinalizableRecord` protocol (`finalize(latency_ms) -> dict`; `RoutingRecord` implements it in T060), it calls `finalize(now − t0)`. After the response is passed on, it writes exactly one `routing_decision` event. The write isn't measured (spec SC-009, FR-007.5).

  Depends on T015, T016. *(Phase 6 readiness finding H1: T063 extends this middleware to own unexpected exceptions, returning a sanitized 500 with exactly one record; research R20.)*
- [X] T027 Implement `create_app(settings: Settings | None = None)` in `src/intelliroute/api/app.py` as the composition root:
  - a lifespan that calls `configure_logging(level, queue_capacity=Settings.log_queue_capacity)`, starts the returned `QueueListener` (and stops it safely with `stop_logging` on shutdown, flushing queued records and reporting drops), then calls `load_configuration`, letting `ConfigurationError` stop startup;
  - stores the registry, rules, and clients on `app.state`;
  - registers the middleware with plain values (`max_request_bytes`, a system `Clock`).

  Also create `src/intelliroute/main.py` (`app = create_app()`). `Settings` is read here and nowhere else in `src/`. Depends on T023, T026.
- [X] T028 Implement `GET /health` (unauthenticated, spec FR-001.4) in `src/intelliroute/api/routes/health.py`: `ok`, or `degraded` when `available_count() == 0`; counts only, never model ids. Register it in `api/app.py`. Depends on T025, T027.
- [X] T029 Add the shared test infrastructure:
  - an `app_factory` fixture in `tests/conftest.py`. It builds the app from fixture paths and optional settings overrides (for example `max_images=1`, or short timeouts), and enters `app.router.lifespan_context(app)`. An `httpx.AsyncClient(transport=ASGITransport(app))` client fixture uses it;
  - a log-capture fixture;
  - the shared redaction helper `tests/support/assertions.py`: `assert_no_sensitive_output(texts, markers)`, which fails if any prompt marker, `user` marker, API key, or key hash appears in captured logs, records, headers, or response bodies. T055, T062, and T071 reuse it instead of repeating these checks (analysis finding D1).

  Write `tests/integration/test_health.py`:
  - `ok` with `models.test.yaml`;
  - `degraded` with `models.empty.yaml`;
  - no model ids in the body;
  - the `X-IntelliRoute-Request-Id` header is present;
  - an invalid config makes lifespan startup raise.

  Depends on T028.

### Amendment A1 — free-tier providers (foundational; appended IDs)

- [X] T084 Amend the completed Phase 2 code for the new providers and paid-model authorization (spec FR-003.3, FR-006.4, FR-010.5; research R24). Change only what the amendment requires:
  - `src/intelliroute/domain/types.py`: add `Provider.GROQ = "groq"` and `Provider.OPENROUTER = "openrouter"`, and a new `BillingTier` enum (`free`, `paid`) (data-model.md §1);
  - `src/intelliroute/domain/models.py`: add `ModelDefinition.billing` (data-model.md `ModelDefinition.billing`; default `paid`); a `free` model of a non-mock provider must have zero prices (mock models may keep synthetic prices; spec FR-010.5, option A);
  - `src/intelliroute/infrastructure/config/schemas.py`:
    - `api_key_env` is required for `groq` and `openrouter` too;
    - `ModelConfig.provider_model` must start with its provider's LiteLLM prefix (owner-approved; spec FR-006.4; research R24). Implement it as one provider → prefix constant (`openai/`, `anthropic/`, `gemini/`, `groq/`, `openrouter/`, `hosted_vllm/` for vllm, `mock/`), compared exactly (case-sensitive) on the text before the first `/`, with a non-empty identifier after it. It's validated during configuration loading (schema validation inside `load_configuration`) for every entry, enabled or disabled, before credentials are resolved. Check it after the existing per-model rules, so their error messages are unchanged. The error names the file, entry index, id, `provider_model`, and the expected prefix, never the configured value;
    - `ModelConfig.billing`, citing data-model.md §3.2 `ModelConfig.billing` (`free`, `paid`, or omitted: omitted means `paid`, or `free` for `mock`). Reject `free` with a non-zero price on a non-mock provider (priced mock models stay valid), and `paid` on a `mock` model;
    - `ModelsFile.free_only_policies` (default `[]`, ⊆ `policies`). Reject a paid model (explicit or by default) whose `allowed_policies` include a free-only policy, naming the entry, the id, and the policy (data-model.md §3.2);
  - `src/intelliroute/infrastructure/config/loader.py`: map the resolved billing tier onto `ModelDefinition.billing`. No credential-resolution change: Groq and OpenRouter follow the existing optional and required rules;
  - `.env.example`: add empty `GROQ_API_KEY=` and `OPENROUTER_API_KEY=`;
  - `tests/conftest.py`: add `GROQ_API_KEY` and `OPENROUTER_API_KEY` to the cleared credential variables, so the network guard and credential clearing still apply to **every** test with no exception (constitution Principle VI). Add a test-only key for a new `client-free-dev` client. `pyproject.toml` is unchanged (no new test marker);
  - `tests/fixtures/models.test.yaml`: add policy `free-dev`, listed in `free_only_policies`, and three free models allowed for it: `test-groq-free` (`groq/…`, `GROQ_API_KEY`), `test-openrouter-free` (`openrouter/…:free`, `OPENROUTER_API_KEY`), and `mock-free` (mock `echo`). Add `free-dev` to `models.empty.yaml`. Add `client-free-dev` (policies `[free-dev]`) to `clients.test.yaml`;
  - update the tests whose expectations depend on the fixture's contents: `tests/integration/test_health.py` derives the unavailable count from the fixture instead of hardcoding it, and the `model_unavailable` list in `tests/unit/infrastructure/test_config_loader.py` includes the new keyless models.

  Add tests:
  - in `tests/unit/infrastructure/test_config_schemas.py`, one failing case each for: `api_key_env` missing for `groq` and for `openrouter`; a provider/prefix mismatch for each provider (including `provider: groq` with `openai/...`); a wrong-case prefix (`OpenAI/...`); a prefix with no model identifier (`groq/`); a non-mock `free` model with a non-zero price (and acceptance of a priced mock model); `mock` declared `paid`; a paid model (explicit and by default) on a free-only policy; an undeclared `free_only_policies` entry. Also check that the prefix mismatch error contains the expected prefix but not the configured string; that the prefix constant has an entry for every `Provider` value; that a disabled model with a wrong prefix is still rejected; that valid Groq and OpenRouter entries are accepted; and that `:free` model strings aren't flagged as secrets;
  - a preservation test: `config/models.yaml`, `config/models.mock.yaml`, and `tests/fixtures/models.test.yaml` pass schema validation unchanged (every existing `provider_model` already has the correct prefix);
  - add `groq` and `openrouter` (undeclared, so optional) rows to the credential matrix in `tests/unit/infrastructure/test_config_loader.py`.

  Outcome: `uv run pytest`, ruff, and mypy pass; the layering test is unchanged and passes; the network guard still covers every test. Depends on T029.
- [X] T085 Create the shipped free-tier registry `config/models.free.yaml` from contracts/configuration.md §1a: Groq, OpenRouter `:free`, and Gemini free-tier models plus `mock-general`, all `billing: free`, under the free-only policy `general`, with every provider optional. Comments say that identifiers, capabilities, and quotas are examples to verify against each provider's current documentation, and that free tiers are for non-confidential data. Extend `tests/unit/infrastructure/test_shipped_config.py`:
  - `models.free.yaml` loads with `routing.yaml` and `clients.example.yaml` with no keys set: only `mock-general` is available, and the others are `credentials_missing`;
  - with dummy values for `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY` (set with monkeypatch), every model is available;
  - every model is `billing: free`, and no paid model is reachable from any policy;
  - `models.yaml` and `models.mock.yaml` still load (every `provider_model` has the right prefix);
  - the usable-key scan still passes.

  Depends on T084.

**Checkpoint**: The app starts from YAML and environment variables, `/health` works, and the
registry is loaded, validated, and has availability resolved. After Amendment A1 (T084–T085),
Groq and OpenRouter models validate and resolve credentials, and paid-model authorization is
enforced at startup. Routing work can begin.

---

## Phase 3: Milestone 3 — Request Classification (User Story 3, part 1) 🎯

**Goal**: Deterministic, rule-based classification and required-capability resolution (spec
FR-004, FR-005.1, FR-005.7).

**Independent Test**: `uv run pytest tests/unit/domain/test_tokens.py tests/unit/domain/test_classification.py tests/unit/domain/test_capabilities.py tests/eval/test_classification_accuracy.py` passes without any API or provider.

### Tests for Milestone 3 (write first, confirm they fail)

- [X] T030 [P] [US3] Write `tests/unit/domain/test_tokens.py`: ⌈chars/4⌉ per text part (from data-model.md `RoutingRequest.text_part_chars`), plus 4 per message, plus 85 per image (spec FR-005.7); reserved output precedence `max_completion_tokens` → `max_tokens` → `RoutingRules.default_output_reserve_tokens`; results are deterministic.
- [X] T031 [P] [US3] Write `tests/unit/domain/test_classification.py`:
  - each rule in spec FR-004.5 individually;
  - thresholds at exactly, one below, and one above each default (300 and 2,000 tokens; 3 and 8 turns);
  - **ambiguous requests**: every pair of mixed signals resolves by the FR-004.4 precedence, and `matched_rules` lists every rule that fired;
  - keywords in `system`, `developer`, `assistant`, and `tool` messages are ignored (US3 scenario 5);
  - case-insensitive, whole-word matching ("Analyze" matches; "psychoanalyzed" doesn't);
  - tools or images alone give *moderate*; no signals give *simple*.
- [X] T032 [P] [US3] Write `tests/unit/domain/test_capabilities.py`: `chat` is always required; the classification mapping comes from `RoutingRules.classification_capabilities`; tools → `tool_calling`; images → `vision`; ≥ `RoutingRules.long_context_min_tokens` → `long_context`; combinations; the result is a frozenset.

### Implementation for Milestone 3

- [X] T033 [P] [US3] Implement the `TokenEstimator` protocol, `HeuristicTokenEstimator`, and `reserved_output_tokens(request, rules)` in `src/intelliroute/domain/tokens.py` (research R4, spec FR-005.7). Makes T030 pass.
- [X] T034 [US3] Implement `RuleBasedClassifier.classify(request: RoutingRequest, rules: RoutingRules) -> ClassificationResult` in `src/intelliroute/domain/classification.py`:
  - uses only the inputs in spec FR-004.2;
  - applies the rules from FR-004.5 and the precedence from FR-004.4;
  - matches keywords from `RoutingRules.reasoning_keywords` and `RoutingRules.extraction_keywords` against `RoutingRequest.user_texts` only, with precompiled regexes using `\b` boundaries;
  - returns `ClassificationResult.matched_rules` strings such as `keyword:step by step`, `response_format`, `tokens>=2000`, `turns>=8`, `tools`, `images`, `default`.

  Makes T031 pass. Depends on T033.
- [X] T035 [P] [US3] Implement `resolve_required_capabilities(classification, request, estimated_tokens, rules) -> frozenset[Capability]` in `src/intelliroute/domain/capabilities.py` (spec FR-005.1). Makes T032 pass.
- [ ] T036 [US3] Create the evaluation-dataset harness (research R19), in two separately verifiable parts:
  - **Part (a), dataset and harness (no human gate)**:
    - `tests/fixtures/classification_eval.yaml`: version 1; 80 request entries, 20 per intended classification, split 10 dev and 10 holdout per class. Each entry has `id`, `split`, `messages`, the optional `response_format`/`tools`/images, and empty `label`, `labeler_a`, `labeler_b`, and `notes` fields. It covers the cases listed in spec SC-004;
    - `tests/eval/test_classification_accuracy.py`: verifies the manifest, prints a confusion matrix, and asserts holdout accuracy ≥ 90% and per-class recall ≥ 80%. It is skipped with a clear reason until labels are signed off.

    Part (a) is done when the 80 requests are authored and the harness runs.
  - **Part (b), labeling sign-off (human gate)**: two reviewers fill in `labeler_a` and `labeler_b` independently, the product owner settles disagreements into `label`, and the holdout is frozen by writing `tests/fixtures/classification_eval.holdout.sha256`. All of this happens **before** anyone tunes `config/routing.yaml`. Part (b) removes the skip.

  Only the SC-004 accuracy assertion waits on part (b). Depends on T034.

  *Status: part (a) done and verified (80 entries authored; harness runs; the SC-004 gate skips with a clear reason). Part (b), the human labeling sign-off, is pending, so T036 stays open.*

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

- [X] T037 [P] [US3] Write `tests/unit/domain/test_eligibility.py`, with one test per step in spec FR-005.2:
  - step 0: an empty registry and an all-unavailable registry both raise `NoAvailableModelsError`, even when the request needs an unsupported capability;
  - step 1: automatic routing with no authorized models → `NoAuthorizedModelsError`; an explicit unknown model and an explicit unauthorized model both raise `ModelNotFoundError` with identical messages;
  - step 2: → `UnsupportedCapabilityError` when only a *restricted* model has the capability; when authorized models together have every capability but no single one has all of them, `unsatisfied` lists the whole combination;
  - steps 3–5: an authorized, capable model that is unavailable, not configured for the classification, or whose context window is too small → `NoEligibleModelError`;
  - each excluded model records exactly the first rejecting step's `ExclusionReason`;
  - step 4 is skipped for explicit requests;
  - **explicit requests** (research R8; analysis finding U3), using an authorized named model:
    - authorization runs first: the unknown-model and unauthorized-model 404s are identical apart from echoing the caller's own requested id (T011, research R8, the OpenAPI 404 example), so nothing reveals that the model exists, and no other model id appears in the error;
    - only the named model is evaluated: no other model appears in `candidates`, and `considered_count == 1`;
    - a named model that lacks a required capability → `UnsupportedCapabilityError` whose `unsatisfied` is exactly the required capabilities missing from that model, even when another authorized model has them (no fallback);
    - a named model that is unavailable → `NoEligibleModelError` with `excluded_counts == {unavailable: 1}`;
    - a named model whose context window is too small → `NoEligibleModelError` with `excluded_counts == {context_window_exceeded: 1}`.
- [X] T038 [P] [US3] Write `tests/unit/domain/test_ranking.py`:
  - the highest priority wins;
  - equal priority → lower `CandidateEvaluation.estimated_cost_usd` wins (Decimal formula from spec FR-005.7);
  - **cost units** (analysis finding U2): `estimate_cost` returns USD as an exact `Decimal`, `(input_tokens × input_price_per_mtok + reserved_output × output_price_per_mtok) / 1_000_000`. For example, 1,000 input tokens at `3.00` plus 1,024 reserved at `15.00` gives `Decimal("0.01836")`. The result is never a `float`, and costs that differ only beyond the sixth decimal place still rank by their exact values;
  - equal cost → ascending `model_id`;
  - `DecidingFactor` detection for `priority`, `cost_tiebreak`, `identifier_tiebreak`, `single_candidate`, and `explicit_request`.
- [X] T039 [P] [US3] Write `tests/unit/domain/test_explanation.py`:
  - the reason follows the data-model §2.8 template and formatting rules **exactly**, asserted as complete strings (analysis finding U1). This includes both §2.8 examples;
  - it includes the classification, matched rules (joined with `", "` in classifier order), sorted required capabilities, authorized considered count, per-reason counts for steps 2–5 (in `ExclusionReason` order, zero counts left out, `none` when empty), and the deciding factor (spec FR-005.5);
  - the cost is shown to exactly six decimal places (`$0.000000`, `$0.002090`, and a value that needs rounding);
  - explicit requests show `priority n/a`;
  - the text contains **no** restricted model ids and no `policy_restricted` count;
  - identical inputs produce identical strings.
- [X] T040 [US3] Write `tests/unit/domain/test_router.py`:
  - `RoutingEngine.route` covers US3 scenarios 6–12 using the `models.test.yaml` registry;
  - **determinism (SC-003; analysis finding C1)**: load all 80 requests from `tests/fixtures/classification_eval.yaml` with `tests/support/eval_dataset.py` (`load_dataset`, `routing_request`). Route each request 1,000 times for a `general` caller, then again against a registry built from the reversed model order. Every run must give an identical `RoutingDecision.selected` and `RoutingDecision.reason`; a request that raises a routing error must raise the same error type and message every time. Only the request entries are used, not the labels;
  - `RoutingDecision.policy_restricted_count` is populated but excluded from `reason`;
  - explicit requests produce `deciding_factor == explicit_request`, `considered_count == 1`, `policy_restricted_count == 0`, `candidates` holding only the named model, and `priority n/a` in the reason (research R8).

  Depends on T036 **part (a)** only (the dataset entries and `tests/support/eval_dataset.py`); it doesn't wait for the labeling sign-off in T036 part (b).

### Implementation for Milestone 4

- [X] T041 [P] [US3] Implement `evaluate_candidates(...)` in `src/intelliroute/domain/eligibility.py`. It runs steps 0–5 in order, returns `CandidateEvaluation` items, and raises the step-specific errors from T011 (existing classes and HTTP mappings are unchanged). In explicit mode it follows research R8: authorization first, then only the named model is evaluated against steps 2, 3, and 5, with no fallback. `unsatisfied` is the set of required capabilities missing from that model. Makes T037 pass. Depends on T012, T033, T035.
- [X] T042 [P] [US3] Implement `estimate_cost(model, input_tokens, reserved_output) -> Decimal` and `rank(candidates) -> (selected, DecidingFactor)` in `src/intelliroute/domain/ranking.py`:
  - `estimate_cost` returns USD as an exact `Decimal`: `(input_tokens × input_price_per_mtok + reserved_output × output_price_per_mtok) / 1_000_000` (spec FR-005.7, data-model §2.7), with no `float` conversion;
  - the sort key is `(-priority, estimated_cost_usd, model_id)` over the exact, unrounded values (research R7);
  - `rank` takes no `classification` argument (analysis finding L3), because each `CandidateEvaluation.priority` already holds the priority for the request's classification (filled in by T041).

  Makes T038 pass.
- [X] T043 [P] [US3] Implement `build_reason(...)` in `src/intelliroute/domain/explanation.py` using the deterministic template and formatting rules from data-model §2.8:
  - `", "` joins;
  - matched rules in classifier order;
  - exclusions in `ExclusionReason` order, with zero counts left out, or `none`;
  - six-decimal `Decimal` cost;
  - `priority n/a` for explicit requests.

  It counts authorized models only, and names no model other than the selected one. Makes T039 pass.
- [X] T044 [US3] Implement `RoutingEngine.route(request: RoutingRequest, client: ClientContext, rules: RoutingRules) -> RoutingDecision` in `src/intelliroute/domain/router.py`: steps a–h of the plan.md §Routing workflow, combining T034, T035, T041, T042, and T043. Makes T040 pass. Depends on T034, T035, T041, T042, T043.
- [X] T045 [US3] Write `tests/eval/test_routing_eligibility.py` (SC-005):
  - route all 80 evaluation-dataset requests against `tests/fixtures/models.test.yaml` for **3 caller policy profiles: `general`, `internal-only`, and `text-only`** (analysis finding L1);
  - build each request with the shared helper `tests/support/eval_dataset.routing_request`, not a second mapping (analysis finding L2);
  - assert 0 selections that are unavailable, lack a required capability, exceed the context window, or are unauthorized for the profile;
  - a routing error counts as "no selection". Only the documented step 2–5 routing errors (`UnsupportedCapabilityError`, `NoEligibleModelError`) are accepted, for example image or tool requests under `text-only`; any other exception fails the test.

  The test needs only the request entries, not the labels. Depends on T044 and on T036 **part (a)** only; it doesn't wait for the labeling sign-off in T036 part (b) (analysis finding P1).

**Checkpoint**: User Story 3's routing logic is complete and fully verified in the domain layer
(spec SC-003 and SC-005).

---

## Phase 5: Milestone 5 — LiteLLM Integration (User Story 1, execution path)

**Goal**: Provider execution behind the `ModelExecutor` port: a deterministic mock executor, a
LiteLLM adapter, error mapping, and same-model retries (spec FR-006, FR-009.4).

**Independent Test**: `uv run pytest tests/unit/infrastructure/test_mock_executor.py tests/unit/infrastructure/test_litellm_error_mapping.py tests/integration/test_litellm_adapter.py tests/unit/application/test_retry.py` passes with the network blocked and no credentials.

### Tests for Milestone 5 (write first, confirm they fail)

- [X] T046 [P] [US1] Write `tests/unit/infrastructure/test_mock_executor.py`. Cover each behavior in spec FR-006.2 (data-model.md `MockBehavior.kind`):
  - `echo` and `fixed` return content plus deterministic `TokenUsage` (analysis finding M1). Assert exact values:
    - `echo` content is the last user message's text parts joined by `"\n"`; it is `""` with no user message, or when the last user message has only an image;
    - `fixed` content is `MockBehavior.fixed_content`, or `""` when that isn't configured;
    - `prompt_tokens` equals `HeuristicTokenEstimator` applied to the `RoutingRequest` built from the same messages; for example, one user message `"hello"` → 6;
    - `completion_tokens` = ⌈len(content) ÷ 4⌉, and `total_tokens` is the sum;
  - `timeout` raises a `transient_timeout` `ProviderError`;
  - `connection_error` raises a `transient` error that represents a connection failure;
  - `transient` always raises a `transient` error, which leads to retry exhaustion;
  - `rate_limited` raises a `transient` error with status 429 and `ProviderError.retry_after_s` equal to the configured `MockBehavior.retry_after_s`;
  - `error` raises a `permanent` error;
  - `transient_then_success` (research R11; analysis finding M2):
    - the first attempt with a `ProviderRequest` object fails with `transient`, and the next attempt with **the same object** succeeds;
    - two different objects with identical content each fail once (no value-based state);
    - two requests interleaved with `asyncio.gather` don't affect each other;
    - after a success, the same object starts a new lifecycle and fails once again;
    - after the last strong reference is dropped and `gc.collect()` runs, the executor's internal state is empty, so no request object is retained;
  - `no_usage` returns `ExecutionResult.usage is None`;
  - `malformed` raises `permanent`.

  Also check that `latency_ms` simulates slow responses, that a `timeout_s` shorter than `latency_ms` produces a `transient_timeout`, and that no credentials or network are used.
- [X] T047 [P] [US1] Write `tests/unit/infrastructure/test_litellm_error_mapping.py`. Cover every row of the research R12 table:
  - connection errors, timeouts and 408, 429, and 500/502/503/504/529 are retryable;
  - 400/401/403/404/413/422, 501, 505, other statuses, and malformed responses (no choices, no message) are permanent;
  - (A1) 402 (for example OpenRouter's "insufficient credits") is permanent and carries no retry, and Groq- and OpenRouter-style 429 errors with a `Retry-After` header map to `transient` with `retry_after_s` set (research R12, R24).

  Also cover `Retry-After` parsing: seconds, an HTTP date, and missing or unparseable values give `None`; negative values clamp to 0. Check that the `ProviderError` only carries `error_class`, `status_code`, and `retry_after_s`, never provider message text.
- [X] T048 [P] [US1] Write `tests/integration/test_litellm_adapter.py`, exercising the real `LiteLLMExecutor` through LiteLLM `mock_response=` with no network access:
  - the forwarded FR-001.6 parameters, including `user`, reach `acompletion`;
  - `num_retries=0` and `max_retries=0` are always passed (approved deviation D-3: no duplicate retries);
  - `timeout` equals the `timeout_s` argument the caller passed;
  - `api_key` is read at call time from the environment variable named in `ModelDefinition.execution`;
  - the response is normalized to `ExecutionResult`, with `tool_calls` passed through unchanged;
  - after `harden_litellm()`, `suppress_debug_info` is True and `success_callback`/`failure_callback` are empty (research R13);
  - (A1) for `groq` and `openrouter` models, `acompletion` receives the configured `provider_model` unchanged (`groq/…`, `openrouter/…:free`), the `api_key` read from `GROQ_API_KEY` or `OPENROUTER_API_KEY`, `api_base=None`, and the same retry-disabling arguments, and the mocked response is normalized like any other provider's (research R24).
- [X] T049 [P] [US1] Write `tests/unit/application/test_retry.py` (spec FR-006.3 and FR-009.4; research R2). Construct `RetryPolicy` from **plain values** only (`retry_count`, `backoff_base_s`, and a fake `Clock` whose `sleep` advances virtual time and records each wait); the absolute `deadline` is passed to each `run(call, deadline, attempt_timeout_s)` call, never to the constructor. This keeps every test deterministic and instant. Never import or build `Settings`. Use a scripted fake executor call, plus the mock behaviors from T046 where noted:
  - **retry budget**: with `retry_count` 0, 1, or 2, a retryable error gives exactly `retry_count + 1` attempts. A non-retryable error (authentication, authorization, invalid request, unsupported, or permanent) gives 1 attempt;
  - **retryable classes**: connection errors (`connection_error`), timeouts, rate limits (`rate_limited`), and retryable 5xx are each retried;
  - **slow responses**: a call slower than the per-attempt timeout times out, the attempt is counted, and it is retried;
  - **connection timeouts**: retried until the budget is exhausted, then a `provider_timeout` outcome;
  - **retry exhaustion** (`transient`): attempts = `retry_count + 1`, and the outcome is `provider_error` with `ProviderExecutionStatus.transient_error`;
  - **backoff**: the recorded waits are `[0.5, 1.0]` for the defaults;
  - **`Retry-After`**: the wait is `max(backoff, retry_after_s)`; a `retry_after_s` that would end at or after the deadline means no wait and no retry, and the last error is returned at once;
  - **deadline (absolute)**: `run(call, deadline, attempt_timeout_s)` gives each attempt a timeout of `min(attempt_timeout_s, deadline − now)`; with `attempt_timeout_s` larger than the remaining time, the attempt gets only the remaining time. No attempt starts at or after `deadline`. A retry whose wait would reach `deadline` isn't started. The provider phase **ends at or before the absolute `deadline`**, backoff waits included (checked against virtual time), even when the phase starts late, for example with `deadline − now` = 0.8 s at phase start;
  - **retry budget vs deadline**: whichever runs out first stops retrying; the maximum of `retry_count` retries is never exceeded, even with time left;
  - transient-then-success gives a result with `attempts == 2`;
  - the attempt count, final `ProviderExecutionStatus`, status code, and phase duration are always reported;
  - the model is never changed.

  Add one real-time sanity test using `MockModelExecutor` with `latency_ms=200`, `attempt_timeout_s` of 50 ms, and an absolute deadline 300 ms after the start. Assert the phase ends no later than the deadline + 50 ms of scheduling tolerance (a short, deterministic bound).

### Implementation for Milestone 5

- [X] T050 [P] [US1] Implement `MockModelExecutor` in `src/intelliroute/infrastructure/llm/mock_executor.py`. Behavior comes from `ModelDefinition.execution` (`MockBehavior`), covering all ten `MockBehaviorKind` values; `latency_ms` is simulated with `asyncio.sleep`, bounded by the `timeout_s` argument.
  - **Shared counting first** (research R11; analysis finding L1): add `MessageParts`, `count_message_parts(messages)`, `estimate_tokens(text_part_chars, message_count, image_count)`, and `estimate_text_tokens(text)` to `src/intelliroute/domain/tokens.py`, standard library only. `HeuristicTokenEstimator.estimate_input_tokens` must delegate to `estimate_tokens`, so its results don't change: the existing `tests/unit/domain/test_tokens.py` must still pass unmodified. Add tests for the new functions to that file: counting rules for string, list, and `null` content; ignored `tool_calls` and `name`; and image parts.
  - Refactor `tests/support/eval_dataset.py::routing_request` to call `count_message_parts`, keeping only its dataset-specific extra `images` count. T036, T040, and T045 must still pass unchanged.
  - Mock usage follows spec FR-006.2: `prompt_tokens = estimate_tokens(...)` over `count_message_parts(request.messages)`, `completion_tokens = estimate_text_tokens(content)`, and `total_tokens` is the sum. `echo` content follows FR-006.2.
  - `transient_then_success` state follows research R11 (owner-approved option A): a private `dict[int, weakref.ref[ProviderRequest]]` keyed by `id(request)` and checked with `ref() is request`. The entry is removed on success or by the weak reference's callback. There is no global counter, no value-based key, and no `await` between the check and the update. The `ModelExecutor` port is unchanged.

  Makes T046 pass. Depends on T013, T033.
- [X] T051 [P] [US1] Implement `LiteLLMExecutor` and `harden_litellm()` in `src/intelliroute/infrastructure/llm/litellm_executor.py`:
  - async `litellm.acompletion(model=provider_model, messages, api_key, api_base, timeout=timeout_s, num_retries=0, max_retries=0, user=request.user, **request.params)`. Neither LiteLLM nor the provider SDK client retries, so the application `RetryPolicy` stays the single retry mechanism (approved deviations D-2 and D-3);
  - normalizes the response, measures `attempt_latency_ms` (data-model.md `ExecutionResult.attempt_latency_ms`) for the attempt, and maps exceptions with the research R12 table (connection errors, timeouts, 429, and retryable 5xx are retryable errors; everything else is permanent), keeping the mapping in one table;
  - extracts `Retry-After` into `ProviderError.retry_after_s` when the response headers are available;
  - never logs content or the `user` value;
  - (A1) contains no provider-specific branches: every provider, Groq and OpenRouter included, is called the same way with the configured `provider_model`, `api_key`, and `api_base` (research R24).

  Makes T047 and T048 pass. Depends on T013, T084.
- [X] T052 [US1] Implement `CompositeExecutor` in `src/intelliroute/infrastructure/llm/composite_executor.py`. It dispatches by `ModelDefinition.provider` (`mock` → mock executor, anything else → LiteLLM executor), driven only by configuration (spec NFR-014, check 4). Add the dispatch test to `tests/unit/infrastructure/test_mock_executor.py`, with (A1) a case for every non-mock `Provider` value, `groq` and `openrouter` included, so a future enum value can't be missed silently. Depends on T050, T051.
- [X] T053 [P] [US1] Implement `RetryPolicy(retry_count: int, backoff_base_s: float, clock: Clock)` in `src/intelliroute/application/retry.py` (research R2). It stores no deadline: the absolute request deadline, computed once at the API boundary (T064), arrives only through `run`. All arguments are plain values or domain ports, injected by the composition root (`api/app.py`), and the module never imports `Settings` or any infrastructure module (analysis finding I4). `run(call: Callable[[float], Awaitable[ExecutionResult]], deadline: float, attempt_timeout_s: float) -> ExecutionOutcome(result | error, attempts, provider_execution_status, provider_status_code, provider_phase_ms)`:
  - retries only retryable errors (the `transient_timeout` and `transient` categories), on the same model, at most `retry_count` times;
  - waits `max(backoff_base_s × 2^(n−1), retry_after_s)` before retry *n*, counted against the deadline;
  - passes each attempt `timeout_s = min(attempt_timeout_s, deadline − now)`, where `deadline` is absolute (monotonic) and `attempt_timeout_s` is the selected model's `timeout_s`;
  - never starts an attempt at or after the deadline, and doesn't start a retry whose wait would reach it; it stops retrying once the deadline has passed;
  - adds no retries of its own around LiteLLM; LiteLLM's retries stay disabled (T051, approved deviation D-3);
  - maps the final failure to the `provider_timeout` or `provider_error` outcome.

  Makes T049 pass. Depends on T011, T013.

**Checkpoint**: Execution works end to end against mock models, and the LiteLLM adapter is
verified without network access.

---

## Phase 6: Milestone 6 — API Integration (User Stories 1, 2, 4, 5, 6)

**Goal**: Authenticated, OpenAI-compatible endpoints that connect classification, routing,
execution, errors, and routing metadata.

**Independent Test**: `uv run pytest tests/integration tests/contract tests/unit/api` passes.
Quickstart S1–S19 behave as documented against `config/models.mock.yaml`.

### User Story 2 — API key authentication

- [X] T054 [P] [US2] Write `tests/unit/infrastructure/test_key_store.py`:
  - a matching key → `ClientContext`;
  - an unknown key → `None`;
  - a disabled client → `None`;
  - a presented key shorter than 22 characters → `None` without any hash lookup (verified with a spy; spec FR-002.5);
  - `hmac.compare_digest` is evaluated against **all** configured hashes (verified with a spy);
  - the plaintext key is never stored.
- [X] T055 [P] [US2] Write `tests/integration/test_auth.py`:
  - US2 scenarios 1–6;
  - missing, unknown, disabled, and too-short keys return **identical** 401 bodies apart from `request_id` (spec FR-002.2), with `code` `invalid_api_key`;
  - **authentication before JSON parsing** (research R21, analysis finding I7):
    - missing key + malformed JSON body → 401;
    - invalid key + malformed JSON body → 401;
    - valid key + malformed JSON body → 400 `invalid_request`;
    - oversized body with any key → 413;
    - in the 401 cases the route never reads or parses the body (verified with a spy on the validation function);
  - a malformed `Authorization` header → 401. That covers a non-Bearer scheme, `Bearer` with no key, two spaces before the key, and a key containing whitespace. `bearer <key>` and `BEARER <key>` authenticate (spec FR-002.1; Phase 6 readiness finding L3);
  - `/v1/chat/completions` and `/v1/models` need authentication, `/health` doesn't;
  - a spy executor is never called on a 401;
  - the `auth_rejected` log event contains no key, hash, or prompt text, checked with the shared `tests/support/assertions.py` helper;
  - no `routing_decision` event is emitted.
- [X] T056 [US2] Implement `ApiKeyStore.authenticate(raw_key) -> ClientContext | None` in `src/intelliroute/infrastructure/security/key_store.py` (research R9), using data-model.md §2.3 `ApiClient.key_sha256` (32-byte SHA-256 digest, unique across clients, compared in constant time and never logged), `ApiClient.enabled` (disabled clients are rejected with the same 401), `ApiClient.policies`, and `ApiClient.client_id` (returned in `ClientContext` as the tenant identifier). Keys shorter than 22 characters are rejected before hashing. Makes T054 pass. Depends on T009, T023.
- [X] T057 [US2] Implement the `require_client` dependency in `src/intelliroute/api/dependencies.py`, as an **`async def`** (Phase 6 readiness finding M3). FastAPI runs plain `def` dependencies in a worker thread with a copy of the context variables, so the `client_id` it sets would be lost:
  - `Authorization` parsing per spec FR-002.1 (finding L3): the scheme `Bearer` in any letter case, exactly one space, then a non-empty key with no whitespace. Anything else is treated as a missing key;
  - on success, store the `ClientContext` on `request.state` and set the logging `client_id` context variable (the tenant identifier; approved deviation D-4). It then stays set for the rest of the request and is reset by the middleware (T026);
  - on failure, log `auth_rejected` and raise the 401 handled in T063.

  Wire `ApiKeyStore` into the `api/app.py` lifespan. Depends on T027, T056.

### User Story 1 — Chat completion and model list

- [X] T058 [P] [US1] Define the chat API schemas in `src/intelliroute/api/schemas/chat.py` (data-model §4):
  - `ChatCompletionRequest`, implementing the field rules for data-model.md `ChatCompletionRequest.model`, `ChatCompletionRequest.messages`, `ChatCompletionRequest.stream`, `ChatCompletionRequest.temperature`, `ChatCompletionRequest.top_p`, `ChatCompletionRequest.n`, `ChatCompletionRequest.max_tokens`, `ChatCompletionRequest.max_completion_tokens`, `ChatCompletionRequest.response_format`, `ChatCompletionRequest.tools`, and `ChatCompletionRequest.user`, plus the rest of the supported parameter set in spec FR-001.6. Unknown fields are ignored and never forwarded. The configurable message and image limits are **not** schema bounds; the mapper checks them in T064;
  - `ChatMessage`, citing data-model.md `ChatMessage.role` and `ChatMessage.content`;
  - `ContentPart`;
  - `ChatCompletionResponse`, with `model` set to the public id (spec FR-008.2) and nullable `usage`;
  - `RoutingMetadata`, citing data-model.md `RoutingMetadata` fields, with `latency_ms` documented as provisional.

  Depends on T008.
- [X] T059 [P] [US1] Write `tests/unit/api/test_chat_schemas.py`. Cover one accepted and one rejected case for each field rule cited in T058 (`model`, `messages`, `stream`, `temperature`, `top_p`, `n`, `max_tokens`, `max_completion_tokens`, `response_format`, `tools`, `user`), with `param` reported as the field path. Also check that unknown fields are dropped, that the content-part and tool-call shapes are accepted, and that no validation error text contains the submitted value (spec FR-009.5). Depends on T058.
- [X] T060 [US1] Implement `RoutingRecord` in `src/intelliroute/application/records.py`, citing data-model.md `RoutingRecord.request_id`, `.client_id`, `.requested_model`, `.classification`, `.matched_rules`, `.required_capabilities`, `.selected_model`, `.provider`, `.deciding_factor`, `.routing_reason`, `.excluded_counts`, `.policy_restricted_count`, `.attempts`, `.provider_execution_status`, `.provider_status_code`, `.latency_ms`, `.provider_latency_ms`, `.overhead_ms`, `.usage`, `.estimated_cost_usd`, `.status`. It provides:
  - `minimal(request_id, client_id, status, requested_model="")`, for authenticated requests that fail before the service runs;
  - `finalize(latency_ms) -> dict`, which sets `latency_ms` and `overhead_ms = latency_ms − provider_latency_ms` and returns `to_log_dict()`. It implements the `FinalizableRecord` protocol used by the middleware (T026);
  - `to_log_dict()`: the operator view, allowlisted fields only, JSON-serializable;
  - `to_client_metadata()`: the `RoutingMetadata` fields only, with no `policy_restricted_count`, `matched_rules`, or `excluded_counts`, and a provisional `latency_ms`;
  - `headers()`: the `X-IntelliRoute-*` headers, leaving out unknown values.

  It never holds the `user` value. The usage-based `estimated_cost_usd` follows data-model.md `RoutingRecord.estimated_cost_usd` (Phase 6 readiness finding M1): `(prompt_tokens × input_price_per_mtok + completion_tokens × output_price_per_mtok) / 1_000_000` in exact `Decimal`, serialized with exactly six decimal places (reuse `domain/explanation.py::format_cost`); `"0.000000"` for `billing: free` models, mock models with synthetic prices included; `None` without usage.

  Add `tests/unit/application/test_records.py`, covering:
  - field presence per data-model §2.11;
  - cost from usage × prices: exact units (for example 1,000 prompt + 500 completion tokens at `3.00`/`15.00` → `"0.010500"`), six-decimal rounding, `"0.000000"` for a free mock model with synthetic prices, and `None` without usage;
  - `finalize` arithmetic;
  - redaction, using the shared helper with a `user` marker;
  - a lossless round trip of `to_log_dict()` through `json.dumps`/`json.loads` (spec NFR-014, check 1).

  Depends on T010.
- [X] T061 [US1] Implement `ChatCompletionService.complete(routing_request: RoutingRequest, provider_request: ProviderRequest, client: ClientContext, request_id: str, deadline: float) -> ChatOutcome` in `src/intelliroute/application/chat_service.py`, and `ChatOutcome` / `ChatFailed` in `src/intelliroute/application/outcomes.py`, citing data-model.md §2.13 `ChatOutcome.result`, `.record`, `.selected` and `ChatFailed.status`, `.record`, `.cause` (Phase 6 readiness finding M2). It receives **only domain objects and plain values**; it never sees or imports API schemas (`intelliroute.api`), `Settings`, or any infrastructure module (analysis finding I2):
  - call `RoutingEngine.route(routing_request, client, rules)`. A `RoutingError` becomes `ChatFailed(status, record, cause=the error)`, with the record holding what is known so far (classification, required capabilities and excluded counts when available, `attempts = 0`, `not_executed`);
  - run `RetryPolicy.run(lambda timeout_s: executor.execute(selected, provider_request, timeout_s), deadline, attempt_timeout_s=selected.timeout_s)`. The closure passes the **same** `provider_request` object to every attempt, and the service never creates or reuses another one for the request (the lifecycle contract in research R11). A failed `ExecutionOutcome` becomes `ChatFailed(outcome.status, record, cause=outcome.error)`;
  - compute the usage-based cost (T060) and assemble the `RoutingRecord` (status, decision, attempts, provider execution status and code, provider phase duration as `provider_latency_ms`);
  - **return** `ChatOutcome(result, record, selected)` on success. The service **never emits** the `routing_decision` event; the middleware finalizes and emits it after the response is prepared (T026, research R20). Unexpected exceptions aren't wrapped; they reach the middleware (research R20).

  Add `tests/unit/application/test_chat_service.py`, using a fake executor. It asserts that a record is returned in `ChatOutcome` or carried by `ChatFailed` on every path, with the correct `status` and `cause` type for each data-model §2.13 row, that nothing is logged as `routing_decision`, that `ProviderRequest.user` reaches the executor but not the record, and that `RetryPolicy.run` receives the selected model's `timeout_s` as `attempt_timeout_s` and the absolute `deadline` unchanged. Depends on T044, T052, T053, T060.
- [X] T062 [P] [US5] Write `tests/integration/test_errors.py`. Cover every row of spec FR-009.2, through HTTP:
  - an app built from `models.empty.yaml` → 503 `no_available_models`;
  - an all-unavailable registry (optional credentials unset) → 503 `no_available_models`;
  - an unknown model and a restricted model → byte-identical 404 `model_not_found` bodies apart from `request_id`;
  - a capability found only on a restricted model → 422 that doesn't reveal the model;
  - an authorized, capable, unavailable model → 503 `no_eligible_model`;
  - a context window exceeded on every model → 503 `no_eligible_model`;
  - a client with no authorized models (`client-unassigned`, valid configuration per spec FR-010.7) → 403 `no_eligible_model` for `model: "auto"`, and 404 `model_not_found` (byte-identical to the unknown-model 404 apart from `request_id`) for an explicit model id. Neither request calls any executor;
  - `mock-timeout` → 504 after `retry_count + 1` attempts (default 3), within the total request deadline;
  - `mock-unstable` (always retryable) → 502 after retry exhaustion; `mock-unreachable` (connection error) → retried, then 502; `mock-ratelimited` with a `Retry-After` beyond the deadline → 502 with `attempts == 1`; `mock-slow` with a short per-attempt timeout → 504. Use short test timeouts and deadlines through `app_factory` overrides;
  - `mock-flaky` → 200 with `intelliroute.attempts == 2`;
  - `mock-error` → 502, without retry;
  - `mock-malformed` → 502; `mock-nousage` → 200 with `usage: null`;
  - `stream=true`, `n=2`, empty messages, an invalid role, or blank user text → 400 with `param`;
  - a valid key with a malformed JSON body → 400 `invalid_request` with `param: null` and no echoed content;
  - **request limits (spec FR-001.8)**:
    - a body over 1 MB → 413 `payload_too_large`, both with an honest `Content-Length` and with a streamed body; no routing record, and a `request_rejected` event *(Phase 7 remediation: T088 changes the authenticated streamed case to exactly one minimal `invalid_request` record)*;
    - 257 messages → 400 `invalid_request`, `param: messages`;
    - one image part with the default image limit → 400 `invalid_request` pointing to the part;
    - with `max_images=1`, the image is accepted and routed to a `vision` model;
  - an invalid `user` value (non-string) → 400 whose body doesn't contain the value;
  - an injected unexpected exception (raised inside the route after authentication) → 500 `internal_error` with no traceback or exception message in the body, the `x-intelliroute-request-id` header present, exactly one `routing_decision` with status `internal_error`, and a `request_failed` log event that carries only `error_class` (research R20; Phase 6 readiness finding H1). The same exception before authentication → 500 with no record. An oversized streamed body still gives 413, not 500.

  In every case, assert the OpenAI error envelope and `request_id`. Check with the shared helper (`tests/support/assertions.py`) that no prompt marker or `user` marker appears in any body (SC-007, spec FR-001.9). Depends on T029.
- [X] T063 [US5] Implement the exception handlers in `src/intelliroute/api/errors.py`:
  - map each domain or application error to `ErrorResponse` with the HTTP status, `type`, and `code` from spec FR-009.2. `ChatFailed` (T061) is mapped **by cause type first** using the data-model.md §2.13 table (`NoAuthorizedModelsError` → 403 and `NoEligibleModelError` → 503, both `no_eligible_model`; provider failures → 504 or 502 from `ChatFailed.status`). Its `record` goes on `request.state`;
  - `UnsupportedCapabilityError` → 422 `unsupported_capability`, using the existing message template (`No authorized model supports required capabilities: <sorted list>`, as in the OpenAPI example) for **both** automatic and explicit requests (analysis finding L2). For an explicit request the named model is the only candidate considered (research R8), so the wording stays accurate and reveals no other model. No mode-specific message or new error class is introduced;
  - validation errors → 400 `invalid_request`. That covers the `pydantic.ValidationError` raised by `ChatCompletionRequest.model_validate_json` in the chat route (with `param` set to the dotted field path, or null for malformed JSON) and any FastAPI `RequestValidationError` (replacing FastAPI's default 422). Messages are built from the field path and error type only; Pydantic's `input` and `ctx` values are never included, so no submitted value is echoed (research R22);
  - **define the request-limit error types here** (Phase 6 readiness finding L1), for example `RequestLimitError(param: str)` with `MessageLimitExceeded` and `ImageLimitExceeded` subclasses, mapped to 400 `invalid_request` with `param`. The mapper (T064) imports them, so there is no cycle;
  - authentication → 401;
  - **no catch-all `Exception` or 500 handler is registered with FastAPI** (Phase 6 readiness finding H1): Starlette would run it in `ServerErrorMiddleware`, outside the request middleware. Instead, extend `RequestContextMiddleware` (`api/middleware.py`, from T026) per research R20 "unexpected errors":
    - it catches any exception other than its body-limit signal (413 handling is unchanged);
    - if the response hasn't started, it sends a sanitized 500 `internal_error` envelope with the request id header. For authenticated requests (a `ClientContext` on the state), it replaces any record on the state with `RoutingRecord.minimal(request_id, client_id, internal_error, requested_model)`, finalized through the normal path, so exactly one `routing_decision` is emitted;
    - if the response has already started, it sends nothing more and emits the already-finalized record once;
    - either way it logs one `request_failed` event with only `error_class` and `response_started`, and doesn't re-raise. Flags prevent duplicate response starts and duplicate records.

    Extend `tests/unit/api/test_middleware.py` (the existing tests stay unchanged and must pass) with cases for:
    - a failure before the response starts, authenticated and not;
    - a failure after the response starts (no second send, one record);
    - an exception message containing a marker that never appears in logs or the body;
    - the body-limit signal still producing 413;
  - for authenticated requests (`ClientContext` on `request.state`), put the record carried by the error, or a `RoutingRecord.minimal(...)` for failures before the service ran, on `request.state`, so the middleware emits exactly one record;
  - attach `X-IntelliRoute-*` headers from the record when present.

  Register the handlers in `api/app.py`. The 413 response is produced by the middleware (T026). Depends on T011, T025, T027, T060, T061 (`ChatFailed`).
- [X] T064 [US1] Implement API-to-domain mapping and `POST /v1/chat/completions` (analysis finding I2; research R3, R21):
  - `src/intelliroute/api/mappers.py`:
    - `to_domain(request: ChatCompletionRequest, limits: RequestLimits) -> tuple[RoutingRequest, ProviderRequest]`. It enforces `max_messages` and `max_images`, raising a limit error mapped to 400 with `param`. It builds `RoutingRequest` (data-model §2.5; only user-message text as content) and `ProviderRequest` (data-model.md `ProviderRequest.messages`, `.params`, `.user`). It creates **one new `ProviderRequest` per HTTP request** (research R11 lifecycle contract). It gets `text_part_chars`, `user_texts`, `message_count`, `turn_count`, and `image_count` **only** from the shared `domain/tokens.py::count_message_parts` (T050; analysis finding L1), with no counting loop of its own;
    - `RequestLimits` holds plain ints from the composition root. This module is the only place where API schemas become domain objects.
  - `src/intelliroute/api/routes/chat.py` (analysis finding I7; research R21). The endpoint declares **no** Pydantic body parameter, so FastAPI never reads or parses the body before authentication. In order, it:
    1. accepts the raw FastAPI `Request`;
    2. relies on the middleware (T026), which has already enforced the body-size limit (413);
    3. authenticates with `require_client` (401 on failure, before the body is read);
    4. reads `await request.body()`;
    5. validates with `ChatCompletionRequest.model_validate_json(body)`. A malformed body or schema failure raises a validation error, which T063 maps to 400 with a minimal routing record for the authenticated client. Once parsing succeeds, stores the requested model on `request.state`, so that any later minimal record, including the middleware's 500 record, carries it;
    6. converts the request with `to_domain(...)`;
    7. computes the absolute request deadline **once, here at the API boundary**: `deadline = t0 + total_deadline_s` (t0 from the middleware; `total_deadline_s` is a plain value injected by the composition root). Nothing else computes or stores a request deadline;
    8. calls `ChatCompletionService.complete(routing_request, provider_request, client, request_id, deadline)`. The service receives only domain objects.

    The route then:
    - builds a `ChatCompletionResponse` from `ChatOutcome` (data-model §2.13), including `intelliroute` from `to_client_metadata()` and the `X-IntelliRoute-*` headers;
    - sets `model` to the selected public id;
    - sets `id` and `created` per spec FR-008.1 (Phase 6 readiness finding L4): `id` = `result.provider_response_id` when non-empty, otherwise `"chatcmpl-" + request_id[4:]` (the 26 characters after `req_`); `created` = `int(time.time())` when the response is assembled;
    - passes `choices[].message.tool_calls` and null content through (spec FR-008.3);
    - places the record on `request.state` for the middleware.
  - The OpenAPI schema for the endpoint's request body is supplied explicitly (`openapi_extra`), so the published contract still shows `ChatCompletionRequest`.
  - `src/intelliroute/api/app.py`, in the lifespan:
    - wire one shared `MockModelExecutor` and `LiteLLMExecutor` into `CompositeExecutor`, and wire `RoutingEngine`;
    - build **one** `SystemClock` instance in `create_app` and pass it to both `RequestContextMiddleware` and `RetryPolicy` (Phase 6 readiness finding L6; research R20), so the deadline from the middleware's `t0` and the retry policy's time checks share one timebase;
    - build `RetryPolicy` from `Settings.retry_count`, `Settings.retry_backoff_base_s`, and that clock, passed as plain values (no deadline is stored in `RetryPolicy`);
    - pass `Settings.total_deadline_s` as a plain value to the chat route (step 7), the only place the request deadline is computed;
    - build `RequestLimits` from `Settings.max_messages` and `Settings.max_images`;
    - construct the service;
    - call `harden_litellm()` at startup.

  Add `tests/unit/api/test_mappers.py`:
  - the message limit at exactly 256 and 257;
  - the image limit at 0 and 1;
  - `user` appears only in `ProviderRequest`;
  - `RoutingRequest.user_texts` has only user-role text;
  - unknown fields never reach `ProviderRequest.params`;
  - **Phase 3 mapping (analysis finding C2)**:
    - data-model.md `RoutingRequest.text_part_chars` holds one character count per text part across **all** roles (`system`, `developer`, `user`, `assistant`, `tool`), for both string and list content;
    - `RoutingRequest.image_count` counts `image_url` content parts;
    - `RoutingRequest.max_output_tokens` is filled with `select_max_output_tokens` (T033): `max_completion_tokens` takes precedence over `max_tokens`, and the value is `None` when neither is set;
    - for a sample of evaluation-dataset entries, `to_domain(...)` produces the same `RoutingRequest` as the shared test helper `tests/support/eval_dataset.routing_request`, so the helper used by T040 and T045 stays faithful to the real mapper (both use `count_message_parts`, so this checks the remaining field mapping).

  Depends on T013, T050 (`count_message_parts`), T057, T058, T061, T063.
- [X] T065 [P] [US1] Write `tests/integration/test_chat_completions.py`:
  - US1 scenarios 1–4 (scenarios 5 and 6 are covered by T029 and T070);
  - quickstart S3–S7 (simple, structured, complex, determinism over 20 calls, explicit model);
  - US3 scenarios end to end through HTTP (classification and selection visible in `intelliroute`);
  - tool definitions route only to `tool_calling` models, and tool-call responses are returned unchanged; with `max_images=1` set through `app_factory`, image parts route only to `vision` models (the default limit of 0 is covered in T062);
  - an unknown extra request field is ignored and not forwarded (spy executor).

  Depends on T064.
- [X] T066 [P] [US1] Write `tests/contract/test_openapi_contract.py`. Load `specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml` with PyYAML and assert that real responses from the chat, error, model-list, and health endpoints contain every `required` field with the declared enum values and nullability. Also check the reserved gateway namespace (spec FR-007.3):
  - successful chat and model-list responses carry no top-level or per-entry field outside the contract's schema except `intelliroute`;
  - every non-standard response header starts with `X-IntelliRoute-`;
  - a request carrying a top-level `intelliroute` field is accepted, but the field isn't forwarded to the executor, and the response's `intelliroute` object contains only gateway-generated metadata.

  No new dependency. Depends on T064.
- [X] T067 [P] [US1] Write `tests/contract/test_openai_sdk_compat.py` (SC-001a). Create an `openai.AsyncOpenAI(base_url="http://testserver/v1", api_key=<test key>, max_retries=0, http_client=httpx.AsyncClient(transport=ASGITransport(app)))` and run `chat.completions.create(model="auto", ...)` and `models.list()`. `max_retries=0` (Phase 6 readiness finding L2) stops the SDK from retrying 429 and 5xx responses, so each error check sends exactly one request and emits one `routing_decision`. Each documented error status must raise the SDK's standard exception class: `AuthenticationError` 401, `BadRequestError` 400, `NotFoundError` 404, `UnprocessableEntityError` 422, `PermissionDeniedError` 403, the generic `APIStatusError` for 413, and `InternalServerError` for 5xx. The traffic stays in-process. Depends on T064.
- [X] T068 [P] [US1] Define `ModelList` and `ModelInfo` in `src/intelliroute/api/schemas/models.py`, citing data-model.md `ModelInfo` fields, including (A1) `billing`; never `provider_model`, `api_key_env`, or `api_base`. Depends on T008, T084.
- [X] T069 [US1] Implement `GET /v1/models` (authenticated, spec FR-001.5) in `src/intelliroute/api/routes/models.py`, using `registry.authorized_for(client.policies)`. Register it in `api/app.py`. Depends on T057, T063 (the 401 error envelope), and T068.
- [X] T070 [P] [US1] Write `tests/integration/test_models_endpoint.py`:
  - only authorized models are listed, and the restricted count isn't exposed;
  - `client-unassigned` (policies that match no model; spec FR-010.7) gets 200 with an empty `data` list;
  - entries include availability, priorities, and (A1) `billing`;
  - no credential references or provider strings appear;
  - 401 without a key.

  This also closes checklist gap CHK001 for FR-001.5. Depends on T069.

### User Story 6 — Routing metadata

- [X] T071 [P] [US6] Write `tests/integration/test_routing_metadata.py`:
  - **exactly one** `routing_decision` event per authenticated request, emitted by the middleware after the response is prepared, for success and for every FR-009.2 failure path. That includes 400 validation and limit failures, which carry a minimal record, and an unexpected 500, which carries the middleware's `internal_error` record (research R20);
  - a valid key with a malformed JSON body → exactly one `routing_decision` event with status `invalid_request`, the `client_id`, an empty `requested_model`, and `provider_execution_status` `not_executed`. A missing or invalid key with a malformed body → no `routing_decision` event, only `auth_rejected` (research R21);
  - a 413 produces no `routing_decision` event, only a `request_rejected` event;
  - the fields present match the data-model §2.11 presence column, including `client_id` (the tenant identifier) and `overhead_ms`. `estimated_cost_usd` is a six-decimal string; it is `"0.000000"` for mock models even when their synthetic prices are non-zero, and it can differ from the pre-routing estimate in `routing_reason` (finding M1);
  - `provider_execution_status` is `not_executed` for pre-execution failures;
  - `latency_ms ≥ provider_latency_ms`, `overhead_ms == latency_ms − provider_latency_ms`, and the record's `latency_ms` ≥ the provisional body `intelliroute.latency_ms`;
  - every request-scoped log entry after authentication carries `request_id` and `client_id` (spec NFR-011);
  - `policy_restricted_count` appears in the log but never in responses;
  - using the shared helper: no prompt or response text, key, hash, `api_key_env`, `api_base`, or client `user` value in any record, header, or log (spec FR-001.9, US6 scenario 4);
  - `X-IntelliRoute-*` headers are present on failures where values are known (US6 scenarios 1–5).

  Depends on T064.

### User Story 4 — Configuration lifecycle

- [X] T072 [P] [US4] Write `tests/integration/test_configuration_lifecycle.py`. Cover US4 scenarios 1–7 by building the app from temporary YAML files:
  - adding a model or swapping priorities changes routing after the app is rebuilt, with no code change (SC-008);
  - `enabled: false` removes the model from selection;
  - each invalid-config class makes lifespan startup fail with a message that names the entry and field;
  - a missing required credential makes startup fail, naming the provider, model, and variable, and no value appears in the output;
  - a missing optional credential leaves the model unavailable (`credentials_missing`), and the app still serves other models;
  - a mock-only config starts with no credentials;
  - **configurable classification (spec FR-004.3; analysis finding G3)**:
    - adding a phrase to `keywords.reasoning` in a temporary `routing.yaml` turns a request that was *simple* into *complex reasoning*, and removing it reverts the change;
    - adding a phrase to `keywords.extraction` gives *structured extraction*;
    - lowering `moderate_min_tokens` or `moderate_min_turns` turns a *simple* request into *moderate*;
    - raising `complex_min_tokens` turns a *complex reasoning* request (one classified by size only) into *moderate*.

    Each case is checked through `intelliroute.classification` and the routing reason's matched rules, with no code change;
  - **configuration-driven provider integration (spec NFR-014, check 4)**: a model for a non-mock provider (for example `openai`), added only in YAML with its credential variable set to a dummy test value, is dispatched by `CompositeExecutor` to the LiteLLM adapter, with `litellm.acompletion` patched to a recording stub, so no network is used.

  Depends on T064.

### Amendment A1 — free-tier providers, mocked end to end

- [X] T086 [P] [US4] Write `tests/integration/test_free_tier_providers.py` (spec US4 scenarios 8–10, FR-003.3, FR-006.4, FR-010.5; research R24). Use `app_factory` with `models.test.yaml` and `litellm.acompletion` patched to a recording stub, so there is no network access. Every Groq and OpenRouter request is sent **as `client-free-dev`**, using its test-only key from `tests/conftest.py`:
  - **client scope**: `client-free-dev` holds only the `free-dev` policy, `free-dev` is listed in `free_only_policies`, and `/v1/models` for this client lists exactly `mock-free`, `test-groq-free`, and `test-openrouter-free`, all `billing: free`, and no paid model;
  - with dummy `GROQ_API_KEY` and `OPENROUTER_API_KEY` values (set with monkeypatch), explicit requests as `client-free-dev` for `test-groq-free` and `test-openrouter-free` return 200. The stub sees the prefixed `provider_model` and the matching key, and `intelliroute.provider` is `groq` or `openrouter`;
  - the stub raising a rate-limit error with `Retry-After` is retried on the **same** model (then succeeds, or ends in 502 `provider_error`); an authentication error (401) and a 402 are not retried (`attempts == 1`, 502);
  - without the keys, both models are `credentials_missing`: an explicit request as `client-free-dev` gets 503 `no_eligible_model` (`mock-free` keeps the registry non-empty, so step 0 passes), and the stub is never called;
  - **no paid fallback**: with a temporary models file in which `free-dev` is free-only and its free models are all unavailable while paid models exist under other policies and are available, `client-free-dev` gets 503 `no_eligible_model` for `model: "auto"`. No paid model is selected or called, and the routing record shows no paid model. With a registry in which **no** model is available, the same request gets 503 `no_available_models` (US4 scenario 9);
  - a paid model on a free-only policy, or a `provider_model` with the wrong prefix, makes lifespan startup fail and names the entry and field (US4 scenario 10);
  - using the shared helper, the dummy key values never appear in logs, records, headers, or response bodies.

  Depends on T064, T069, T084.

**Checkpoint**: All six user stories work end to end against mock providers. The automated suite
passes with no credentials and no network access. (A1) Groq and OpenRouter are verified through
mocked LiteLLM calls only.

---

## Phase 7: Milestone 7 — Quality and Documentation (Polish & Cross-Cutting)

**Purpose**: Complete the test coverage, run the quality gates, write the documentation, and
package the app.

### Readiness remediation (run first; findings C1, C2, M1, M2, L1, L2)

- [X] T088 [US6] Emit one minimal routing record for an authenticated request rejected with 413 (constitution Principle V condition 2; spec FR-001.8, FR-007.1; research R21; data-model.md §1 note and `RoutingRecord`). In `src/intelliroute/api/middleware.py`'s body-limit handler, when the request state holds a `ClientContext`, set `RoutingRecord.minimal(request_id, client.client_id, ExecutionStatus.INVALID_REQUEST, "")` as the state's record and send the 413 envelope through `send_with_context`, so the record is finalized at response start and emitted once after the response. Without a `ClientContext`, behavior is unchanged: no record. Keep authentication before the body read, never read past the limit, and never buffer before authentication. Update the acceptance tests: in `tests/integration/test_errors.py`, the streamed-body case with a valid key now expects exactly one `routing_decision` with status `invalid_request`, `requested_model` `""`, `attempts` 0, and `provider_execution_status` `not_executed`, while the declared-length case still expects none. Add middleware unit cases for "client on state at 413" (one record) and "no client" (none), and assert that the post-authentication `request_rejected` event carries `client_id` and no body. Depends on T063.
- [X] T089 Add the application entry point and route server logging into the JSON pipeline (constitution Principles IV and V; spec NFR-011, NFR-013, FR-007.5; research R14):
  - `src/intelliroute/__main__.py`: `main()` reads `Settings` and calls `uvicorn.run("intelliroute.main:app", host=settings.host, port=settings.port, workers=1, access_log=False, log_config=None)`, called only under `if __name__ == "__main__":`;
  - `infrastructure/logging.py::configure_logging` also clears the handlers of the `uvicorn` and `uvicorn.error` loggers and sets `propagate=True` (the root queue handler then formats them as JSON), and `stop_logging` restores their previous state;
  - tests (no real server start): calling `main()` with `uvicorn.run` patched records exactly those arguments, including the configured host and port; after `configure_logging`, the `uvicorn` and `uvicorn.error` loggers have no handlers of their own and propagate, and a record logged to them reaches the capture handler as JSON; `stop_logging` restores them.

  Depends on T016, T027.
- [X] T090 Normalize framework 404/405 responses, add the documentation switch, and add `ModelInfo.created` (spec FR-001.5, FR-001.7, FR-002.1, FR-009.2; research R15; data-model.md §3.1 `Settings.docs_enabled`, §4 `ModelInfo`, `ErrorResponse`):
  - in `api/errors.py`, register a handler for Starlette's `HTTPException` that returns the envelope with the original status (404 or 405), `code` `invalid_request`, a fixed message that doesn't echo the path, `param` null, and the original headers (keeping `Allow`). No record is produced;
  - add `docs_enabled: bool = True` (`INTELLIROUTE_DOCS_ENABLED`) to `Settings`; `create_app` passes `docs_url`, `redoc_url`, and `openapi_url` as `None` when it is false. Add the variable to `.env.example` (`INTELLIROUTE_DOCS_ENABLED=true`);
  - `ModelInfo.created`: the gateway's startup time in Unix seconds, captured once in the lifespan and identical for every entry;
  - tests: `GET /v1/nope` → 404 envelope with the request id header and no `routing_decision`; `GET /v1/chat/completions` → 405 envelope with `Allow`; `/docs` and `/openapi.json` → 200 by default and 404 envelope with `docs_enabled=False`; every `/v1/models` entry has the same integer `created`, which the OpenAI SDK test also reads; a settings test for the default and the environment override.

  Depends on T063, T069, and T089 (both edit `api/app.py` and `settings.py`, so they run in sequence).

### Quality, documentation, and packaging

- [X] T073 Audit test coverage against the spec, and record the result in a **coverage matrix**, `specs/001-multi-llm-gateway-mvp/coverage-matrix.md` (Phase 7 finding M6): one row per criterion, listing the test files and test names that prove it, or "manual (T074/T082)" for criteria that can't be automated. The criteria are every acceptance scenario (US1–US6), every Edge Cases bullet, every FR-009.2 row (including 413, and 404/405 from T090), the four NFR-014 checks, NFR-011, FR-001.9, SC-001a, SC-002, SC-003, SC-005, SC-007, SC-008, and SC-010. Add a `# covers: …` comment only where a test's link to its criterion isn't obvious from its name or file; it isn't required on every test. Write the missing tests in the existing files under `tests/unit/`, `tests/integration/`, and `tests/contract/`, including (finding M3) a test that request-scoped log events emitted **after authentication** carry `client_id`: at least the `request_failed` event on the post-authentication 500 path and the post-authentication `request_rejected` event from T088. Such a test must fail if `require_client` is changed to a plain `def`. Outcome: no uncovered automatable acceptance criterion. Depends on T045, T062, T065–T067, T070–T072, T086, T088–T090.
- [X] T074 Validate error handling and authentication **manually**, against a running server (`uv run python -m intelliroute`), using quickstart scenarios S2, S8, S9, and S13–S21, **including S16b** (malformed JSON with no key, an invalid key, and a valid key: 401, 401, and 400 plus one `routing_decision` event, confirming authentication happens before JSON parsing, research R21). Also confirm that the server log has no plain-text access-log lines (spec FR-007.5). Fix any deviation from spec FR-001.8, FR-002, FR-007.5, and FR-009. The automated suites (`tests/integration/test_errors.py`, `tests/integration/test_auth.py`) are already audited by T073 and run by T075, so they aren't repeated here (analysis finding D1). Depends on T073.
- [X] T075 Run the formatting, lint, and test gates over `src/intelliroute/`, `tests/`, and `scripts/`:
  - `uv run ruff format .` (apply formatting), followed by `uv run ruff format --check .` (the plan.md quality gate; must report no changes);
  - `uv run ruff check .`;
  - `uv run mypy src` (strict);
  - `uv run mypy scripts/live_smoke.py`, under the same strict `[tool.mypy]` settings, which aren't weakened or overridden for the script;
  - `uv run pytest` (the full default suite, including the integration suites from T074's scope; it never executes the manual script's real provider path).

  Fix every finding. Outcome: `ruff format --check`, `ruff check`, both mypy runs, and `pytest` all exit 0. Depends on T073, T076, T087 (the benchmark is a new file under `tests/`, so the gates must cover it).
- [X] T076 [P] Create the performance benchmark (research R20 "Decision (benchmark)", SC-009; Phase 7 findings H2, H4):
  - `tests/fixtures/models.bench.yaml`: 20 `echo` mock models with 0 ms latency, across 4 policies, with enough capabilities (`vision`, `tool_calling`, `structured_output`, `advanced_reasoning`) that every evaluation-dataset entry can be routed;
  - `tests/fixtures/clients.bench.yaml`: one test-only key per policy, using exactly the bench registry's policies (test-only keys are allowed under `tests/fixtures/`, spec FR-002.5);
  - `tests/perf/test_bench_overhead.py` (marker `perf`; the `test_` prefix lets `uv run pytest -m perf` collect it):
    - for each of 3 runs, start a **fresh gateway subprocess**, `python -m intelliroute` (1 Uvicorn worker on a free loopback port, INFO logging, access log disabled), with environment overrides pointing at the bench fixtures, `INTELLIROUTE_MAX_IMAGES` set to the largest image count in the dataset, and `INTELLIROUTE_LOG_QUEUE_CAPACITY` well above 10,500. It inherits the test environment, so provider keys are cleared and the LiteLLM offline flags are set; wait for `/health` before sending load;
    - the pytest process is the load generator: 50 closed-loop `httpx.AsyncClient` tasks, each authenticated, sending requests round-robin from the evaluation dataset with an equal share per classification, and converting the dataset's test-only `images` field into `image_url` content parts. Send 500 warm-up requests, wait until their 500 records are captured, then send 10,000 measured requests;
    - parse the subprocess's JSON log lines (stderr) for `routing_decision` events. The run **fails** if the record count differs from the requests sent (10,500), if any `log_records_dropped` event appears, or if any request fails;
    - overhead is the record's **middleware-finalized** `overhead_ms` (request arrival to response prepared, minus the provider phase, excluding the record write; spec SC-009), over the measured records only. Report p50, p95, and p99 per run, the median run, and the CPU, OS, and Python version; client-side latency is informational;
    - assert the median-run p95 ≤ 50 ms **only when `IR_BENCH_REFERENCE=1`** declares the reference hardware; otherwise the result is diagnostic (printed, never asserted). The integrity checks always apply.

  Depends on T064, T071 (which verifies that `overhead_ms` is finalized correctly), and T089 (the entry point).
- [X] T077 [P] Create a multi-stage `Dockerfile` and a `.dockerignore` (NFR-001, NFR-013; research R17 "Container packaging"; plan.md §Dependency management; Phase 7 findings H1, M5, M7):
  - **builder**: `python:3.11-slim` with the `uv` binary copied in; `uv sync --frozen --no-dev --no-editable` into `/app/.venv` using that Python 3.11. `README.md` is part of the build context, because `pyproject.toml` declares it as the package readme;
  - **test** (target `test`): the same base with the dev group (`uv sync --frozen`) and the `tests/` directory; its command is `uv run pytest`, which verifies Python 3.11 compatibility under the usual offline guard (spec NFR-001);
  - **runtime**: `python:3.11-slim`, copies only `/app/.venv`, runs as a non-root user, `ENTRYPOINT ["python", "-m", "intelliroute"]` (T089), and a `HEALTHCHECK` that requests `GET /health` with Python's standard library. `config/` is mounted read-only at runtime, and the image contains no clients file;
  - **`.dockerignore`**: excludes `.env`, `.venv`, `proj_venv`, `specs`, `scripts/` (manual development verification scripts such as `scripts/live_smoke.py` never enter the build context or image), and `config/clients*.yaml` except the example. `tests/` is excluded from the runtime image (only the `test` target copies it).

  Depends on T064, T078 (`README.md` must be committed before packaging), and T089.
- [X] T078 [P] Rewrite `README.md`, and commit it before T077 (Phase 7 finding H1). It is currently an empty, untracked file, and `pyproject.toml` declares it as the package readme, so a clean checkout can't build without it. Cover:
  - what IntelliRoute does;
  - prerequisites;
  - install (`uv sync`; this repository's developers set `UV_PROJECT_ENVIRONMENT=proj_venv` instead of using the default `.venv`), configure (`.env.example`, `config/`, and generating a local API key with at least 128 bits, since no usable key is shipped), run (`uv run python -m intelliroute`), test (`uv run pytest`, eval, perf), and Docker;
  - an API usage summary with PowerShell/curl and OpenAI SDK (`base_url`) examples;
  - the error-code table from spec FR-009.2;
  - links to `docs/`, `docs/learning/`, and the spec folder; that CI is optional and not part of the MVP (research R17).

  Depends on T064, T089.
- [X] T079 [P] Write `docs/api.md`. Document:
  - the endpoints and the request parameter set (FR-001.6);
  - the request limits (FR-001.8: 413 for the body, 400 for messages and images; images are off by default);
  - the `user` field policy (forwarded, never logged or echoed; FR-001.9);
  - the response with the `intelliroute` extension (provisional `latency_ms`) and `X-IntelliRoute-*` headers;
  - the retry and deadline behavior clients can expect (FR-006.3, FR-009.4);
  - the error envelope and codes, including 404/405 for unknown paths and methods;
  - **the two costs** (Phase 7 finding L5): the pre-routing *estimate* shown in `routing_reason`
    (used for ranking) versus the usage-based `intelliroute.estimated_cost_usd` (from reported
    usage, `0.000000` for free models), with one example of each;
  - `GET /v1/models` fields, including `created` (the gateway startup time);
  - that `contracts/openapi.yaml` is authoritative, and the generated `/docs` and `/openapi.json`
    are informational, may differ, and are disabled with `INTELLIROUTE_DOCS_ENABLED=false` in
    production (Phase 7 finding L1);
  - examples for auto routing, explicit models, structured output, and tools.

  Link `specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml` as the authoritative contract. Depends on T064, T090.
- [X] T080 [P] Write `docs/configuration.md`. Document:
  - every environment variable, including retry, backoff, deadline, the request limits, `INTELLIROUTE_HOST`/`INTELLIROUTE_PORT` (used by `python -m intelliroute`), and `INTELLIROUTE_DOCS_ENABLED`;
  - how to start the gateway (`uv run python -m intelliroute`; `uvicorn … --reload --no-access-log` for auto-reload) and the logging behavior: JSON only, no access log (spec FR-007.5);
  - the `models.yaml`/`routing.yaml`/`clients.yaml` structure (linking contracts/configuration.md);
  - the `required`/`optional` credential policy;
  - how to generate an API key of at least 128 bits and its SHA-256 hash, and that key rotation is out of scope;
  - which files must never be committed;
  - how to run in mock-only mode;
  - (A1) how to develop without paid subscriptions using `config/models.free.yaml`: getting free-tier keys for Gemini (AI Studio), GroqCloud, and OpenRouter; the `billing` label and `free_only_policies`; that identifiers, capabilities, and quotas must be checked against each provider's current documentation; that free tiers are for non-confidential data only; and how to run the manual verification script (`uv run python scripts/live_smoke.py --confirm-live`, never part of the test suite or CI).

  Make sure `.env.example` and `config/*.yaml` match it. Depends on T024, T085, T089, T090.
- [X] T081 [P] Write `docs/architecture.md`. Cover:
  - the layers and the dependency rule, including API-to-domain conversion in `api/mappers.py`, and how `tests/unit/test_layering.py` enforces it;
  - the routing workflow and eligibility steps 0–5;
  - the single retry mechanism with backoff and deadline;
  - middleware latency finalization and queue-based logging;
  - the error mapping and security design;
  - the observability scope (constitution v1.1.0 phased adoption, feature 002);
  Depends on T064.

  Link the existing learning guides in `docs/learning/` (especially `02-system-architecture.md`, `04-request-lifecycle.md`, and `05-technical-decisions.md`) for depth, instead of duplicating them; `docs/architecture.md` stays a concise reference (Phase 7 finding L7).
- [X] T087 [P] Write the standalone **manual** verification script `scripts/live_smoke.py` (spec NFR-010; research R18, R24). It is not a test: it lives outside `tests/`, so pytest never collects it, and nothing in CI/CD invokes it. Behavior:
  1. **Explicit invocation only**: run as `uv run python scripts/live_smoke.py --confirm-live`. Without `--confirm-live` it prints what it would do and exits with code 2, making no provider call.
  2. **Never in CI**: if the `CI` environment variable is set to any non-empty value, it refuses to run (exit code 2), even with `--confirm-live`.
  3. **Free-tier models only, no paid fallback**: it loads `config/models.free.yaml` (overridable with `--models-file`) through the gateway's own `load_configuration`, and it refuses to run (exit code 2) if the file declares no `free_only_policies`. It builds the app in-process with a temporary clients file containing a single key generated in memory and granted **only** the file's free-only policies, so routing itself guarantees that no paid model can be selected. It sends **explicit** requests only to models that are `billing: free`, `available`, and non-mock. After each response it checks that the selected model equals the requested one and is free, and aborts at once if not.
  4. **Credentials**: keys are read only from the environment variables named by each model's `api_key_env`. For each, it reports only `set` or `missing`, and never prints or logs a value. It runs with the gateway's standard logging, which never logs credentials.
  5. **Fail safely**: models whose keys are missing are reported as `skipped (credentials missing: <VARIABLE_NAME>)`. If no free, non-mock model is available, it exits with code 2 after making no provider call. Unexpected errors are reported by exception class only.
  6. **Small and rate-limit friendly**: one request per eligible model, at most `--max-requests` (default 3, hard cap 5), sent one at a time with a pause between them (`--delay-s`, default 2, minimum 1). It adds no retries of its own beyond the gateway's bounded retry policy (FR-009.4), and after a 502 whose provider status was 429 it skips that provider's remaining models.
     - **Provider status** (Phase 7 finding M4; research R24): HTTP error bodies are sanitized and never carry provider details (FR-009.5), so the script reads the provider status from the structured routing record. It builds the gateway with `create_app(settings, log_handler=…)` using an in-memory handler that keeps parsed `routing_decision` events. After each response, and after flushing the log queue, it takes the record whose `request_id` equals the response's `X-IntelliRoute-Request-Id` header. "Provider status was 429" means `provider_status_code == 429` in that record. `send_request` returns both the HTTP response and that record (or `None`), so tests can stub both.
  7. **Synthetic prompts only**: a fixed built-in prompt (for example "Reply with the single word: pong."), `max_tokens` ≤ 16, no user-supplied prompt argument, and no `user` field.
  8. **Report**: one line per model with the model id, provider, HTTP status, `status` or error `code`, `attempts`, the record's `provider_execution_status` and `provider_status_code`, client-measured latency, `intelliroute.latency_ms`, and the request id. Response content is never printed. The exit code is 0 when every attempted model succeeded and 1 when any failed.

  Structure the script so that **importing it never executes anything**: all work happens in `main(argv)`, called only under `if __name__ == "__main__":`. Provider calls go through one small injectable function (for example `send_request`), so tests can stub it.

  Add `tests/unit/test_live_smoke_guards.py`. It may import or inspect the script with `importlib`, and does nothing else with it. It runs **with the existing autouse network guard and credential clearing fully active**; no marker, fixture, or monkeypatch may disable or bypass them. Any test that reaches the execution path replaces `send_request` (and nothing that weakens the guard) with an offline stub that records calls. It verifies:
  - importing the module makes no call and prints nothing;
  - without `--confirm-live` it makes no call and exits 2;
  - with `CI=true` it refuses and exits 2;
  - from a models file with paid and free models, it selects only free, non-mock, available models, and the generated client holds only free-only policies;
  - a missing key yields `skipped`, and no key value appears in captured output;
  - `--max-requests` is capped at 5, and `--delay-s` below 1 is rejected;
  - with the stub in place and every guard satisfied, at most the capped number of stubbed calls happen, each for a free model, and no real network access is attempted (the network guard would raise);
  - a stubbed 502 whose record has `provider_status_code: 429` makes the script skip that provider's remaining models, and no provider detail from the record beyond the status code is printed.

  The script is never invoked by pytest, by any `pyproject.toml` setting or test command, or by any CI workflow; real provider execution happens only when a developer runs `uv run python scripts/live_smoke.py --confirm-live` by hand. Its Docker exclusion is part of T077, and its strict type check is part of T075. Outcome: `uv run pytest` passes without any real provider call. Depends on T064, T069, T085.
- [ ] T082 Run the full quickstart validation (`specs/001-multi-llm-gateway-mvp/quickstart.md` §1–6): install, the automated gates, local run with `uv run python -m intelliroute` and S1–S21 (including S16b, the malformed-JSON authentication-order check), the Docker check including the Python 3.11 `test` target (spec NFR-001), `uv run pytest tests/eval -s`, and `uv run pytest -m perf -s` with `IR_BENCH_REFERENCE=1` on the reference hardware (spec SC-009; results on other hardware are diagnostic only and don't satisfy SC-009).

  **SC-004 acceptance (Phase 7 finding H3)**: requires T036 part (b) to be complete (labels, product-owner adjudication, frozen holdout). The accuracy test must **execute and pass**; a skip is not a pass. Record the dataset version, holdout SHA-256, overall accuracy, per-class recall, labeler agreement rate, and evaluation-cycle number. If it fails, record the failure as that cycle's result, tune only against the development half, and repeat the holdout measurement only in a new evaluation cycle approved by the product owner (research R19). T082 can't be completed while SC-004 is unmeasured or failing.

  **Manual routing-explanation review (SC-006; analysis finding G5)**: pick 10 routed requests from the evaluation dataset that cover all four classifications, at least one cost tie-break, one identifier tie-break, one explicit request, and one request where models were excluded. A reviewer who has not read the code confirms, from each `intelliroute.routing_reason` alone, why that model was selected. Record each sample's request id, reason, and verdict. The criterion passes only if all 10 are confirmed.

  Record the results (SC-001b, SC-004, SC-006, SC-009, and the Python 3.11 run) in the pull request description. Depends on T036 part (b), T074–T081, T087, T088–T090.
- [ ] T083 Do the pre-merge constitution compliance review of the branch diff against `main`, and record the outcome in a **separate** results file, `specs/001-multi-llm-gateway-mvp/compliance-review.md` (Phase 7 finding L4). Don't add items to the completed requirements-quality checklists in `checklists/`; their open checkboxes would stop `/speckit-implement`. Record each check below as passed or failed, with evidence:
  - no secrets, `.env`, real clients file, or usable API key in the diff;
  - the layering test passes, including the `intelliroute.api` prohibitions;
  - LiteLLM hardening is applied, and every LiteLLM call passes `num_retries=0` and `max_retries=0` (approved deviation D-3);
  - the approved deviations D-1 to D-4 in plan.md Complexity Tracking are still within their stated conditions;
  - Principle V phased-adoption conditions 1–3 are met, including exactly one record for an authenticated 413 (T088) and no access-log or other synchronous request-scoped logging (T089) (condition 4 is enforced up front by Pre-Implementation Gate G1, not by this task);
  - (A1) no shipped configuration lets a free-only policy reach a paid model; every `provider_model` has its provider's prefix;
  - (A1) no automated test calls a real provider: every test runs under the autouse network guard and credential clearing, and no test marker, fixture, or monkeypatch disables or bypasses them. The only test that touches `scripts/live_smoke.py` is `tests/unit/test_live_smoke_guards.py`, which only imports or inspects it with `importlib` and exercises the execution path through the stubbed `send_request`. Importing the script executes nothing. The script isn't invoked from pytest, any `pyproject.toml` setting or test command, or any CI workflow, and it's excluded from the Docker build context (T077);
  - (A1, spec FR-010.6) a review of `src/` finds **no hardcoded provider prices, quotas, or rate limits**:
    - model prices come only from model configuration (`pricing`);
    - availability is determined at startup only from configuration and credentials;
    - free-tier labels come only from the `billing` field in model configuration;
    - provider rate limits are handled only through 429 and `Retry-After`.
    
    Provider identifiers, the provider-to-prefix table, and protocol constants (HTTP status codes, header names) are allowed where integration requires them.

  Depends on T082.

---

## Dependencies & Execution Order

### Phase (milestone) dependencies

```text
Pre-Implementation Gate G1 (specs/002-gateway-observability/spec.md exists AND is committed)
   │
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

### Amendment A1 task dependencies

- T084 (after T029) → T085. Both finish **before Phase 3 starts**, because the routing and
  execution tasks use the amended `Provider` enum and `ModelDefinition.billing`.
- T051 and T068 depend on T084. T080 depends on T085.
- T086 [US4] runs with the other Phase 6 tests (after T064, T069, T084). T073 depends on it.
- T087 (Phase 7) writes the manual script `scripts/live_smoke.py` and its offline guard tests,
  after T064, T069, and T085. T075 depends on it, because the strict type check and the full
  default suite cover the script and its guard tests, and so does T082. Neither T082 nor CI
  ever **runs** the script; only a developer runs it, by hand.
- T077's `.dockerignore` excludes `scripts/`, so T077 and T087 don't need to be ordered.

### Phase 7 readiness remediation dependencies

- T088 (after T063), T089 (after T016, T027), then T090 (after T063, T069, T089; it edits the
  same `api/app.py` and `settings.py` as T089). They run before the rest of Phase 7.
- T073 depends on T088–T090 (their tests are part of the audited coverage).
- T076 and T077 depend on T089 (the `python -m intelliroute` entry point). T077 also depends on
  T078, because `README.md` must be committed before packaging (finding H1).
- T075 depends on T076, because the gates also cover the new benchmark file.
- T079 depends on T090; T080 on T089 and T090; T078 on T089.
- T082 depends on T036 part (b) for SC-004 acceptance (finding H3), and on T088–T090. Every other
  Phase 7 task can be completed while the labeling is pending.

---

## Parallel Opportunities

- **Phase 1**: T005, T006, and T007 run in parallel once T004 is done.
- **Phase 2**: T008 first; then T009, T011, T015, T016, T019, and T025 in parallel; then T010, T012, and T026 in parallel; then T013 (after T010 and T011 are complete); then T014, T017, and T018 in parallel. (A1) After T029: T084, then T085.
- **Phases 3–4 and Phase 5 are independent tracks** after Phase 2. One developer can build classification and routing while another builds the executors and retry.
- **Phase 3**: tests T030, T031, and T032 together; then T033 and T035 together.
- **Phase 4**: tests T037, T038, and T039 together; then T041, T042, and T043 together. T040 and T045 need only T036 part (a), which is done, never the labels from part (b).
- **Phase 5**: tests T046–T049 together; then T050, T051, and T053 together.
- **Phase 6**: T054, T055, T058, T059, T062, and T068 can all start once their dependencies are done; after T064, the test tasks T065, T066, T067, T071, T072, and (A1) T086 run together.
- **Phase 7**: T088 and T089 first (in parallel), then T090; then T073; (A1) T087 alongside T073, or right after it; T078 early (it must be committed before T077); T076, T079, T080, and T081 in parallel; then T077 (after T078); then T074 and T075 (T075 needs T076 and T087); then T082 (also needs T036 part (b)) and T083.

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

Before step 1, confirm that Pre-Implementation Gate G1 holds.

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
  rate limiting, API key rotation, semantic caching, ML-based routing, Redis, PostgreSQL,
  Prometheus and Langfuse (deferred to feature 002), hot reload, admin APIs, gateway-executed
  tools, Kubernetes (spec §Out of Scope).
- **Open items carried into implementation**:
  - Pre-Implementation Gate G1 is satisfied (002 spec committed in `343adbe`). Keep that file in
    the repository until this feature is merged;
  - the human labeling of the evaluation dataset, which gates only T036 part (b) and the SC-004
    accuracy assertion;
  - the other unresolved `checklists/gateway.md` items don't block any task.
- The `[P]` tasks touch different files and have no unfinished dependencies.
- No test may call a real provider (constitution Principle VI). Any test that needs network
  access is a defect, with no exceptions. Real free-tier checks exist only as the manual script
  `scripts/live_smoke.py` (T087), which is not a test, is never collected by pytest, never runs
  in CI, and calls only `billing: free` models.
- No-leak assertions (prompt, `user`, key, and hash markers) always use the shared helper
  `tests/support/assertions.py` (T029) instead of repeating the checks.
