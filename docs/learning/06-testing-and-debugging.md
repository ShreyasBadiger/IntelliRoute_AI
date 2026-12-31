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

`uv run pytest` → **209 passed** (115 test functions, expanded by parametrization).

| File | What it proves | Task |
|------|----------------|------|
| `tests/unit/test_network_guard.py` | Public IPs/hostnames are blocked (sync + asyncio), loopback works, credentials and `INTELLIROUTE_*` are cleared | T006 |
| `tests/unit/test_layering.py` | Import rules per layer (28 cases incl. 19 forbidden imports) | T007 |
| `tests/unit/domain/test_registry.py` | Sorting, empty registry, `authorized_for`, duplicates | T014 |
| `tests/unit/infrastructure/test_settings.py` | Defaults, env reading, every range rejection | T017 |
| `tests/unit/infrastructure/test_logging.py` | JSON lines, context stamping, single `QueueHandler`, writes off the event-loop thread, flush, overflow drop + report | T018 |
| `tests/unit/infrastructure/test_config_schemas.py` | One failing case per configuration rule, including A1 (prefix, billing, free-only) | T020, T084 |
| `tests/unit/infrastructure/test_config_loader.py` | Credential matrix (6 provider rows × 3 key states × enabled/disabled), fixture loading, ordering, cross-file policies, YAML errors | T022, T084 |
| `tests/unit/infrastructure/test_shipped_config.py` | `config/*.yaml` load; no usable key in `config/`, `docs/`, README, quickstart; free-tier registry | T024, T085 |
| `tests/unit/api/test_middleware.py` | Request ids, 413 (declared + streamed), header on every response, one `routing_decision` per record | T026 |
| `tests/integration/test_health.py` | `/health` ok/degraded, no model ids, header, no secret leakage, invalid config stops startup | T029 |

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

### Fixture data highlights (`tests/fixtures/models.test.yaml`)
* Standard mock ids per behavior (`mock-timeout`, `mock-flaky`, `mock-ratelimited`, …).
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
```

Planned additions: `-m perf` benchmark (📋 T076), `tests/eval` accuracy suite (📋 T036/T045).

## 5. Writing a new test — a worked example

Goal: prove that a Groq model whose key is missing is unavailable *and* that `/health` still
reports `ok` because mock models exist.

```python
# tests/integration/test_health.py (example — not part of the suite)
async def test_groq_without_key_does_not_degrade_health(app_factory):
    app = await app_factory()                       # models.test.yaml, keys cleared by fixture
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

### 6.3 Async debugging tips
* Breakpoints work in `async def` functions; use **Step Over** to cross `await`s.
* `contextvars` (`request_id_var.get()`) show the current request's id in the Debug Console.
* The logging listener runs on its own thread — select it in the **Call Stack** panel to debug
  `JsonFormatter.format`.

### 6.4 Debugging from logs
Every request has an `x-intelliroute-request-id` header. Search the JSON logs for that id to find
all lines for that request (each line carries `request_id`). For startup issues, search for
`startup_failed` and `model_unavailable`.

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
