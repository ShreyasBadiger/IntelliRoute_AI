# 06 — Testing and Debugging

How the test suite is built, how to run and extend it, and how to debug the gateway in VS Code.
Status tags: ✅ implemented, 📋 planned.

---

## 1. Testing philosophy

1. **Tests are mandatory** (spec NFR-009, NFR-010, constitution Principle VI). Within each
   milestone, test tasks come first and must fail before the implementation task starts.
2. **No test ever calls a real provider or the internet.** This is enforced mechanically, not by
   convention (§3).
3. **Determinism over sampling.** Time is injected (`Clock`), configuration is fixture files, and
   models are mock behaviors, so tests produce the same results every run.
4. **Test the contract, not the implementation.** Config tests assert *error messages name the
   field but never the value*; logging tests assert *one JSON object per line* and *never block*.

## 2. Test inventory (today) ✅

`uv run pytest` → **767 passed, 1 skipped**. The skip is the SC-004 accuracy gate, which waits
for human labels (T036 part (b)). The suite takes about 60 s; about 11 s of that is the SC-003
determinism test, and most of the rest is integration tests that build a real app per test.

| File | What it proves | Task |
|------|----------------|------|
| `tests/unit/test_network_guard.py` | Public IPs/hostnames are blocked (sync + asyncio), loopback works, credentials and `INTELLIROUTE_*` are cleared | T006 |
| `tests/unit/test_layering.py` | Import rules per layer (28 cases incl. 19 forbidden imports) | T007 |
| `tests/unit/domain/test_registry.py` | Sorting, empty registry, `authorized_for`, duplicates, the reserved `auto` id | T014 |
| `tests/unit/domain/test_tokens.py` | ⌈chars/4⌉ **per part**, +4 per message, +85 per image, output-reserve precedence | T030 |
| `tests/unit/domain/test_classification.py` | Each FR-004.5 rule; thresholds at/below/above; every pair of mixed signals (generated from a `SIGNALS` table); user-only, whole-word keywords; prefilter parity with plain regex | T031 |
| `tests/unit/domain/test_capabilities.py` | `chat` always required, configurable mapping, tools/images/long context | T032 |
| `tests/unit/domain/test_eligibility.py` | One test per step 0–5, first-rejecting-step reasons, the 422 "whole combination" rule, explicit-mode semantics (R8) | T037 |
| `tests/unit/domain/test_ranking.py` | Cost units (`Decimal("0.01836")`), priority → cost → id ordering, every deciding factor | T038 |
| `tests/unit/domain/test_explanation.py` | Exact reason strings (both data-model §2.8 examples), six-decimal rounding, no restricted counts | T039 |
| `tests/unit/domain/test_router.py` | US3 scenarios 6–12 on the fixture registry; explicit requests; free-only callers never reach paid models; **SC-003**: 80 dataset requests × 1,000 routes plus a reversed-order registry | T040 |
| `tests/eval/test_classification_accuracy.py` | Dataset manifest and SC-004 coverage; prints a dev confusion matrix; holdout accuracy gate (skipped until labeled and frozen) | T036 |
| `tests/eval/test_routing_eligibility.py` | **SC-005**: 80 requests × `general`/`internal-only`/`text-only`, zero ineligible selections | T045 |
| `tests/unit/infrastructure/test_settings.py` | Defaults, env reading, every range rejection | T017 |
| `tests/unit/infrastructure/test_logging.py` | JSON lines, context stamping, single `QueueHandler`, writes off the event-loop thread, flush, overflow drop + report | T018 |
| `tests/unit/infrastructure/test_config_schemas.py` | One failing case per configuration rule, including A1 (prefix, billing, free-only) and the reserved `auto` id | T020, T084 |
| `tests/unit/infrastructure/test_config_loader.py` | Credential matrix (6 provider rows × 3 key states × enabled/disabled), fixture loading, ordering, cross-file policies, YAML errors | T022, T084 |
| `tests/unit/infrastructure/test_shipped_config.py` | `config/*.yaml` load; no usable key in `config/`, `docs/`, README, quickstart; free-tier registry | T024, T085 |
| `tests/unit/api/test_middleware.py` | Request ids, 413 (declared + streamed), header on every response, one `routing_decision` per record; unexpected errors before/after authentication and after the response started (raw ASGI) | T026, T063 |
| `tests/integration/test_health.py` | `/health` ok/degraded, no model ids, header, no secret leakage, invalid config stops startup | T029 |
| **Phase 5 — execution** | | |
| `tests/unit/infrastructure/test_mock_executor.py` | Every mock behavior, deterministic usage, `echo` content, `transient_then_success` isolation under concurrency and cleanup, composite dispatch for every `Provider` | T046, T052 |
| `tests/unit/infrastructure/test_litellm_error_mapping.py` | Every research R12 row: class and status → category, `Retry-After` parsing, no provider text | T047 |
| `tests/integration/test_litellm_adapter.py` | The real `LiteLLMExecutor` through LiteLLM `mock_response=`: request mapping, credentials read at call time, normalization, `harden_litellm` | T048 |
| `tests/unit/application/test_retry.py` | Attempts, backoff `[0.5, 1.0]`, `Retry-After`, deadline cut-offs, permanent errors not retried, on a fake clock | T049 |
| **Phase 6 — API** | | |
| `tests/unit/infrastructure/test_key_store.py` | Constant work (every hash compared), no hashing for short keys, disabled clients, no plaintext stored | T054 |
| `tests/integration/test_auth.py` | Identical 401 bodies, Bearer parsing, auth before JSON parsing, 413 before auth, `auth_rejected` without secrets | T055 |
| `tests/unit/api/test_chat_schemas.py` | One accepted and one rejected case per field rule, `param` paths, unknown fields dropped, no echoed values | T059 |
| `tests/unit/application/test_records.py` | Field presence, usage cost units and rounding, free = `0.000000`, `finalize`, client vs operator views, JSON round trip | T060 |
| `tests/unit/application/test_chat_service.py` | Every §2.13 failure row, retries reuse the same request object, `user` reaches the executor only, nothing logged by the service | T061 |
| `tests/unit/api/test_mappers.py` | Message/image limits, params allowlist, per-part counts for all roles, parity with the evaluation helper | T064 |
| `tests/integration/test_errors.py` | Every FR-009.2 row over HTTP, retries and deadlines, limits, unexpected 500s, no echoed markers | T062 |
| `tests/integration/test_chat_completions.py` | US1 scenarios, metadata and headers, response id fallback, tool calls, images → vision | T065 |
| `tests/contract/test_openapi_contract.py` | Real responses conform to `contracts/openapi.yaml`; only `X-IntelliRoute-*` non-standard headers | T066 |
| `tests/contract/test_openai_sdk_compat.py` | The official `openai` SDK (`max_retries=0`) against the in-process app: completions, model list, error classes | T067 |
| `tests/integration/test_models_endpoint.py` | Only authorized models, no credentials or provider strings, empty list for `unassigned` | T070 |
| `tests/integration/test_routing_metadata.py` | Exactly one record per authenticated request for every outcome; none for 401/413; provisional body latency | T071 |
| `tests/integration/test_configuration_lifecycle.py` | US4: config changes change routing with no code change; invalid config stops startup | T072 |
| `tests/integration/test_free_tier_providers.py` | Groq/OpenRouter over HTTP with a stubbed `litellm.acompletion`; free-only clients never reach paid models | T086 |

> ⚠️ Because `test_shipped_config.py` scans `docs/`, **never paste a real API key or a test key
> into these learning guides** — the suite would fail, by design.

## 3. Test infrastructure (`tests/conftest.py`) ✅

```mermaid
flowchart LR
    T[every test] --> NG[_network_guard autouse]
    T --> EI[_isolated_environment autouse]
    NG -->|patches| S1[socket.connect / connect_ex]
    NG -->|patches| S2[asyncio selector & proactor sock_connect]
    EI -->|deletes| E1[OPENAI/ANTHROPIC/GEMINI/GROQ/OPENROUTER keys + INTELLIROUTE_*]
    T2[app tests] --> AF[app_factory] --> CA[create_app with fixture paths + LogCapture]
    AF --> LS[enters app.router.lifespan_context]
    T2 --> CL[client: httpx.AsyncClient + ASGITransport]
```

* **`_network_guard`**: raises `NetworkAccessBlockedError` (a `RuntimeError`) for any non-loopback
  address. It patches asyncio's `sock_connect` too, because on Windows the Proactor event loop
  connects via `ConnectEx` without calling `socket.connect`. Loopback stays allowed (the debugger
  and in-process servers need it).
* **`_isolated_environment`**: removes provider keys and settings so a developer's environment
  can't change test outcomes.
* **`app_factory(models=…, routing=…, clients=…, **settings_overrides)`**: builds a real app from
  `tests/fixtures/*` and runs its lifespan (FastAPI's `ASGITransport` does **not** run lifespan
  itself).
* **`LogCapture`**: a `logging.Handler` passed to `create_app(log_handler=…)`. `.lines`/`.events`
  first call `queue.join()` on each app's listener, so all asynchronously written records are
  visible before you assert.
* **`TEST_API_KEYS`**: test-only plaintext keys whose hashes are in
  `tests/fixtures/clients.test.yaml` (spec FR-002.5 allows them only there).
* **`tests/support/assertions.py`**: `assert_no_sensitive_output(texts, markers)` and
  `key_markers(*keys)` (key + SHA-256) — reuse them instead of hand-written "no leak" checks.
* **`tests/support/routing.py`**: `make_model(...)`, `make_request(...)`, `client(*policies)`,
  `load_test_config()` (the fixture registry and rules through the real loader), and
  `write_reversed_models_file(path)` for order-independence tests.
* **`tests/support/eval_dataset.py`**: `load_dataset()`, `routing_request(entry)` (dataset entry →
  `RoutingRequest`, using the same `count_message_parts` as `api/mappers.py`; a mapper test keeps
  them identical), and `holdout_digest()` (the hash that T036 part (b) writes to freeze the
  holdout).
* **`tests/support/gateway.py`**: HTTP helpers for app tests: `CHAT` (the endpoint path),
  `auth(client_id_or_key)` (a Bearer header with that client's test key), `chat(content, model,
  **extra)` (a request body), `http_client(app)` (an `httpx.AsyncClient` over `ASGITransport`),
  and `spy_executor(app)`, which wraps `app.state.executor.execute` and records every
  `(model, ProviderRequest)` so a test can assert "no provider was called".
* **LiteLLM offline flags**: the top of `conftest.py` sets `LITELLM_LOCAL_MODEL_COST_MAP` and
  `LITELLM_OFFLINE_MODE` before anything imports LiteLLM (D28 in
  [05](05-technical-decisions.md)).

### Fixture data highlights (`tests/fixtures/models.test.yaml`)
* Standard mock ids per behavior (`mock-timeout`, `mock-flaky`, `mock-ratelimited`, …). Most
  have `simple` priority 1, so they only win when requested explicitly. If you disable
  `mock-general` in a test, the priority-1 tie resolves by **identifier** to `mock-error`, which
  returns 502. Raise another model's priority when a test needs a working fallback model.
* Short timeouts for fast failure tests: `mock-timeout` and `mock-slow` have `timeout_s: 0.1`
  (`mock-slow` has 500 ms latency); `mock-ratelimited` sends `retry_after_s: 1.0`.
* Tie-break trio `mock-alpha`/`mock-beta`/`mock-gamma` (priority, cost and id ties).
* Availability states: `mock-disabled` (disabled), `test-openai-small`, `test-groq-free`,
  `test-openrouter-free` (credentials missing in tests).
* Policies: `general`, `internal-only`, `sensitive-data`, `text-only`, `unassigned` (no model —
  valid per FR-010.7), `free-dev` (free-only).

## 4. Running tests

```powershell
$env:UV_PROJECT_ENVIRONMENT = "proj_venv"
uv run pytest -q                                    # whole default suite (perf excluded)
uv run pytest tests/unit/infrastructure -q          # one folder
uv run pytest -k prefix -q                          # by name substring
uv run pytest "tests/unit/infrastructure/test_config_schemas.py::test_billing_defaults" -vv
uv run pytest -x --lf                               # stop at first failure; rerun last failures
uv run ruff check . ; uv run ruff format --check . ; uv run mypy src   # quality gates
uv run pytest tests/eval -s -q                      # -s shows the dev confusion matrix and SC-005 outcomes
uv run pytest tests/integration tests/contract -q   # the HTTP-level suites
uv run pytest tests/unit/domain --durations=5 -q    # find slow tests (SC-003 is the slowest)
```

Planned additions: the `-m perf` benchmark (📋 T076).

### Testing patterns used by the API tests
* **Build a real app per test** with `app_factory(...)`; override settings such as
  `retry_backoff_base_s=0.01`, `total_deadline_s=0.5`, `max_images=1` or `max_request_bytes=1000`.
* **Replace a dependency on `app.state`** to force a failure path:
  `app.state.service = Broken()` gives a 500 after authentication,
  `app.state.key_store = BrokenStore()` a 500 before it.
* **Stub LiteLLM, never the network**: `monkeypatch.setattr(litellm, "acompletion", stub)`. The
  executor looks up `litellm.acompletion` on every call, so the stub takes effect.
* **Use privacy markers**: put a unique string in the prompt and in `user`, then assert with
  `assert_no_sensitive_output` that it appears in no error body, header or log line. Success
  bodies from `echo` mocks contain the prompt by design, so leave them out of that check.

## 5. Writing a new test — a worked example

Goal: prove that a Groq model whose key is missing is unavailable *and* that `/health` still
reports `ok` because mock models exist.

```python
# tests/integration/test_health.py (example — not part of the suite)
async def test_groq_without_key_does_not_degrade_health(app_factory):
    app = await app_factory()  # models.test.yaml, keys cleared by fixture
    groq = app.state.registry.get("test-groq-free")
    assert groq is not None and not groq.available
    assert groq.availability_reason.value == "credentials_missing"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        assert (await http.get("/health")).json()["status"] == "ok"
```

Checklist for any new test: deterministic? no network? asserts behavior not implementation? uses
the shared redaction helper for leaks?

## 6. Debugging in VS Code

### 6.1 One-time setup
1. `Ctrl+Shift+P` → **Python: Select Interpreter** →
   `C:\Development\IntelliRoute_AI\proj_venv\Scripts\python.exe`.
2. Testing panel → **Configure Python Tests** → pytest → root folder. VS Code reads
   `[tool.pytest.ini_options]` from `pyproject.toml`.
3. Create `.vscode/launch.json` (it is your personal file — `.vscode/` isn't part of the project):

```jsonc
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "IntelliRoute: run gateway (debug)",
      "type": "debugpy",
      "request": "launch",
      "module": "uvicorn",
      "args": ["intelliroute.main:app", "--port", "8000"],   // no --reload while debugging
      "envFile": "${workspaceFolder}/.env",
      "justMyCode": false
    },
    {
      "name": "IntelliRoute: debug current test file",
      "type": "debugpy",
      "request": "launch",
      "module": "pytest",
      "args": ["${file}", "-x", "-q"],
      "justMyCode": false
    }
  ]
}
```

`justMyCode: false` lets you step into FastAPI/Starlette/Pydantic when needed. The debugger
communicates over loopback, so the test network guard doesn't interfere.

### 6.2 Debugging recipes

| Symptom | Where to break | What to inspect |
|---------|----------------|-----------------|
| Startup fails with `ConfigurationError` | `loader.py::load_configuration` (`errors` list), `schemas.py::validate_document` | `exc.errors()` locations; the message already names file / entry / field |
| `provider_model must start with the 'groq/' prefix…` | `ModelConfig._cross_field_rules` | `self.provider`, `PROVIDER_MODEL_PREFIXES` |
| A model is unexpectedly unavailable | `loader.py::_resolve_availability` | `entry.api_key_env`, whether the variable is set in the *process* env (not just your shell) |
| `/health` says `degraded` | `routes/health.py::health` | `registry.available_count()`; startup `model_unavailable` log lines |
| 413 on small requests | `RequestContextMiddleware._handle` | `self.max_request_bytes`, `declared` |
| No log output | `configure_logging`, `stop_logging` | `logging.getLogger().handlers` should be exactly one `NonBlockingQueueHandler`; listener thread started? |
| Test fails with `network access is blocked` | the failing test's call stack | Something tried to reach a real host — that's a bug in the test or code, never "disable the guard" |
| Logs missing in a test assertion | `LogCapture.flush_apps` | Did you read `log_capture.lines` (which flushes) rather than a stale list? |
| Unexpected classification | `RuleBasedClassifier.classify` | `tokens`, `turns`, `request.user_texts` (keywords in system prompts are *meant* to be ignored), the returned `matched_rules` |
| Wrong model selected | `eligibility.py::_first_exclusion`, `ranking.py::rank` | `decision.candidates` (each model's `exclusion`, `priority`, `estimated_cost_usd`), `decision.deciding_factor` |
| `NoEligibleModelError` / `UnsupportedCapabilityError` | `evaluate_candidates` | `error.excluded_counts` / `error.unsatisfied`; for explicit requests only the named model was checked (R8) |
| Startup error "'auto' is reserved…" | `ModelConfig._not_reserved` | Rename the model id; `auto` means automatic routing (FR-001.2) |
| 401 with a key you believe is valid | `require_client`, `ApiKeyStore.authenticate` | Header format (`Bearer <key>`, exactly one space); key length ≥ 22; the client's `enabled`; the hash in your clients file is `sha256` of the exact key |
| 400 you didn't expect | `routes/chat.py` (the `ValidationError` branch), `api/errors.py::describe_errors` | `exc.errors()` — the first error's `loc` and `type`; `param` in the body names the field |
| 502/504 from a model you expected to work | `RetryPolicy.run`, `litellm_executor.py::map_exception` | `outcome.error.error_class`, `status_code`, `category`; the record's `attempts` and `provider_execution_status` |
| `CredentialsMissing` (502) on a real provider | `LiteLLMExecutor.execute` | The variable named by `api_key_env` must be set in the **server process** environment |
| 500 `internal_error` | `RequestContextMiddleware` (`except Exception`) | The `request_failed` log line gives only `error_class`; set a breakpoint on that `except` to see the exception itself |
| Response metadata looks wrong | `RoutingRecord.to_client_metadata`, `routes/chat.py::build_response` | `outcome.record` fields; remember body latency is provisional |
| A test sees a different `ProviderRequest` on retry | `ChatCompletionService.complete` (the `attempt` closure) | The service must reuse the mapper's object; `transient_then_success` depends on it |

### 6.3 Async debugging tips
* Breakpoints work in `async def` functions; use **Step Over** to cross `await`s.
* `contextvars` (`request_id_var.get()`) show the current request's id in the Debug Console.
* The logging listener runs on its own thread — select it in the **Call Stack** panel to debug
  `JsonFormatter.format`.

### 6.4 Debugging from logs
Every request has an `x-intelliroute-request-id` header. Search the JSON logs for that id to find
all lines for that request (each line carries `request_id`, and `client_id` once authenticated).
The `routing_decision` line is the single best summary: classification, matched rules, selected
model, deciding factor, reason, attempts, provider execution status, latencies, usage, cost and
final status. For startup issues, search for `startup_failed` and `model_unavailable`; for
rejected requests, `request_rejected` (413) and `auth_rejected` (401); for crashes,
`request_failed`.

### 6.5 Debugging a routing decision interactively ✅
The router is pure Python, so you can explore it without starting the server. From the
repository root, run `uv run python` (with `UV_PROJECT_ENVIRONMENT=proj_venv`) and paste:

```python
from intelliroute.domain.router import RoutingEngine
from tests.support.routing import client, load_test_config, make_request

registry, rules = load_test_config()  # tests/fixtures/models.test.yaml + routing.test.yaml
engine = RoutingEngine(registry)
decision = engine.route(make_request(turns=3), client("internal-only"), rules)
print(decision.reason)
for c in decision.candidates:
    print(c.model_id, c.exclusion, c.priority, c.estimated_cost_usd)
```

To step through it in VS Code, save the code as a scratch file **in the repository root** (for
example `scratch_route.py`, which isn't committed) so that `tests.support` is importable. Set a
breakpoint on `engine.route` and add this configuration to the `launch.json` from §6.1:
`{"name": "Current file", "type": "debugpy", "request": "launch", "program": "${file}",
"cwd": "${workspaceFolder}", "justMyCode": false}`.

## 7. Common errors and fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `ValidationError ... clients_file Field required` on `uv run uvicorn …` | `INTELLIROUTE_CLIENTS_FILE` unset | Set it in `.env` (see quickstart §2) |
| `provider 'openai' requires credentials` | Using `config/models.yaml` without `OPENAI_API_KEY` | Use `models.mock.yaml` / `models.free.yaml`, or set the key |
| uv creates `.venv` | `UV_PROJECT_ENVIRONMENT` not set in that terminal | `$env:UV_PROJECT_ENVIRONMENT = "proj_venv"` |
| `test_no_shipped_file_contains_a_usable_key` fails | A plaintext key whose hash is in a committed clients file appears in `config/`/`docs/`/README | Remove the key from the document |

## 8. Exercises

1. Break the build on purpose: remove `"groq"` from `PROVIDER_MODEL_PREFIXES`, run the suite, and
   list every test that fails and why. Restore it.
2. Using the debugger, stop inside `NonBlockingQueueHandler.enqueue` during
   `test_full_queue_drops_without_blocking_and_reports_the_count` and watch `_dropped_total` change.
3. Write a test proving that a `free_only_policies` entry that is also used by a **disabled paid**
   model is still rejected. Which line in `_cross_entry_rules` makes this true?
4. Set a breakpoint in `RequestContextMiddleware.__call__`, run the gateway with the debug config,
   request `/health`, and step until the header is appended. Note the request id and confirm it
   matches the `x-intelliroute-request-id` response header. (A successful `/health` writes no
   gateway log line — only uvicorn's access log — so the id appears in logs only for requests that
   emit events, such as a 413 `request_rejected`.)
5. Using the §6.5 snippet, find a request that makes `mock-gamma` lose to `mock-beta` because of
   its **context window** rather than its cost. (Hint: `make_request(turns=3,
   max_output_tokens=...)`.) Then find the matching test in `test_router.py`.
6. Run `uv run pytest tests/eval/test_classification_accuracy.py -s -q` and read the dev confusion
   matrix. Open `tests/fixtures/classification_eval.yaml` and find the dev entries the rules
   misclassify. Why would adding keywords to fix them be risky before the holdout is frozen?
7. Debug a retry end to end: set breakpoints in `RetryPolicy.run` and
   `MockModelExecutor._first_attempt`, then run
   `uv run pytest tests/integration/test_errors.py -k flaky` with the debug-test configuration.
   Watch `_failed_once` gain and lose its entry, and confirm `id(request)` is the same on both
   attempts.
8. Run `uv run pytest tests/contract/test_openai_sdk_compat.py -q`, then change one error code in
   `api/errors.py::chat_failure` (for example 404 → 400). Which SDK exception class does the test
   now receive, and why does that matter to client applications? Revert.
