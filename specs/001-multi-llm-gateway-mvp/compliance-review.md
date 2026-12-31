# Pre-Merge Constitution Compliance Review (T083)

**Feature**: `001-multi-llm-gateway-mvp`  
**Branch**: `001-multi-llm-gateway-mvp` *(note: `git diff main...HEAD` reported no merge base on this clone; checks below were run against the full tracked tree and working copy)*  
**Status**: Pre-merge automated & code checks **PASS**; final merge acceptance waits on **T082** (Docker build/run with daemon started, diagnostic/reference perf run, SC-006 manual review, and T036(b) human holdout labeling for SC-004).

| # | Check | Status | Evidence |
|---|-------|--------|----------|
| 1 | No secrets, `.env`, real clients file, or usable API key in repo | **PASS** | `git ls-files` shows only `config/clients.example.yaml` and `tests/fixtures/clients.test.yaml` (no `.env`, no `config/clients.local.yaml`). Secret regex scan found only synthetic test fixtures in `tests/unit/infrastructure/test_config_schemas.py` and `tests/unit/infrastructure/test_litellm_error_mapping.py`. `test_no_shipped_file_contains_a_usable_key` passes. |
| 2 | Architecture layering test passes, including `intelliroute.api` prohibitions | **PASS** | `tests/unit/test_layering.py` passes (28 tests) within `uv run pytest`. |
| 3 | LiteLLM hardening applied; every call passes `num_retries=0` and `max_retries=0` (D-3) | **PASS** | `src/intelliroute/api/app.py:58` calls `harden_litellm()` during lifespan startup; `src/intelliroute/infrastructure/llm/litellm_executor.py:228-229` passes `num_retries=0, max_retries=0`. |
| 4 | Approved deviations D-1 to D-4 within stated conditions | **PASS** | Single retry mechanism in `application/retry.py`; no fallback; LiteLLM internal retries disabled; no database/cache/tracing dependencies added. |
| 5 | Principle V phased-adoption conditions 1–3 (incl. 1 record for auth'd 413 & JSON-only logging) | **PASS** | Authenticated streamed 413 emits one `routing_decision` record (T088, verified in `test_errors.py` & `test_middleware.py`); `python -m intelliroute` sets `access_log=False, log_config=None` and propagates `uvicorn`/`uvicorn.error` to JSON queue logging (T089, verified live in T074 with 13/13 JSON lines and 0 plain-text access-log lines). |
| 6 | (A1) No shipped config lets a free-only policy reach a paid model; every `provider_model` has its provider prefix | **PASS** | `config/models.free.yaml` contains only `billing: free` models under `free_only_policies: [general]`. `test_free_tier_registry_contains_only_free_models` and `test_every_shipped_provider_model_has_its_provider_prefix` pass. |
| 7 | (A1) No automated test calls a real provider; `scripts/live_smoke.py` isolated & excluded from Docker | **PASS** | Autouse network guard and credential clearing in `tests/conftest.py` remain active for all tests (`tests/unit/test_network_guard.py` passes). Only `tests/unit/test_live_smoke_guards.py` loads `scripts/live_smoke.py` (via `importlib`, stubbing `send_request`). Importing the script executes nothing. `.dockerignore` excludes `scripts/`. |
| 8 | (A1, FR-010.6) No hardcoded provider prices, quotas, or rate limits in `src/` | **PASS** | `git grep per_mtok src/` shows prices are read strictly from YAML config (`loader.py` → `ModelDefinition.input_price_per_mtok`/`output_price_per_mtok`) and never hardcoded. Rate limits are handled solely via reactive HTTP 429 + `Retry-After` handling. |

## Remaining Items Before Merge

- **T082 (SC-004)**: Holdout accuracy test skips until T036 part (b) human labeling and adjudication are complete.
- **T082 (Docker)**: Python 3.11 `test` target **PASSED** (`docker run --rm intelliroute:test`: `778 passed, 1 skipped, 1 deselected, 17 warnings in 29.64s`). Runtime `intelliroute:dev` image built successfully; optional manual `/health` container smoke test can be run with `-v ${PWD}\config:/app/config:ro`.
- **T082 (SC-009 / SC-006)**: Diagnostic benchmark **PASSED** (`uv run pytest -m perf -s`: `1 passed, 786 deselected in 127.96s`, all 3 runs × 10,500 records verified with zero dropped records/errors; formal acceptance still requires `IR_BENCH_REFERENCE=1` on reference hardware). Manual 10-sample SC-006 routing-reason review remains pending.
