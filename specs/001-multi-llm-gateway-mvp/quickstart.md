# Quickstart & Validation Guide: Intelligent Multi-LLM Gateway MVP

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) |
**Contracts**: [openapi.yaml](./contracts/openapi.yaml), [configuration.md](./contracts/configuration.md)

This guide shows how to prove the MVP works end to end. It needs **no real provider credentials**:
every scenario runs against `provider: mock` models.

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/).
- Optional: Docker (for the container check in step 6).

## 1. Install

```powershell
uv sync                     # creates .venv from pyproject.toml + uv.lock (incl. dev group)
```

## 2. Configure for local mock-only use

```powershell
Copy-Item config\clients.example.yaml config\clients.local.yaml   # git-ignored
Copy-Item .env.example .env                                       # git-ignored
# .env: INTELLIROUTE_MODELS_FILE=config/models.mock.yaml
#       INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml
```

`config/clients.example.yaml` contains the hash of the documented local development key
`ir_dev_local_only_key`. Don't use it anywhere except local development.

`config/models.mock.yaml` defines mock models that cover every classification, capability,
policy, and mock behavior (see `configuration.md` §1).

## 3. Run the automated validation (primary gate)

```powershell
uv run ruff check .
uv run mypy src
uv run pytest                       # unit + integration + contract + eval; no network, no credentials
uv run pytest tests/eval -s         # SC-004/SC-005: prints confusion matrix, accuracy, per-class recall
uv run pytest -m perf -s            # optional SC-009 benchmark (R20); gate only on reference hardware
```

**Expected**: everything passes with no provider credentials set. The autouse network guard fails
any test that tries to reach a non-loopback address (SC-010). The OpenAI SDK compatibility test
runs in-process (SC-001a).

## 4. Run the gateway

```powershell
uv run uvicorn intelliroute.main:app --port 8000
```

**Expected**: the startup log is JSON lines. It includes one `config_loaded` event with model,
policy, and client counts, and one `model_unavailable` event for each model whose credentials are
missing (model id and reason only).

## 5. Manual smoke scenarios

Set the variables once:
`$h = @{ Authorization = "Bearer ir_dev_local_only_key" }; $u = "http://localhost:8000"`.

| # | Scenario | Command (abridged) | Expected |
|---|----------|--------------------|----------|
| S1 | Health | `irm $u/health` | `status: ok`, model counts, no model ids |
| S2 | Missing key | `iwr $u/v1/chat/completions -Method Post -Body '{...}'` | 401 `authentication_error`; no `routing_decision` log |
| S3 | Simple auto-route | POST `{"model":"auto","messages":[{"role":"user","content":"Capital of France?"}]}` | 200; `intelliroute.classification = simple`; `X-IntelliRoute-*` headers present; OpenAI-shaped `choices` |
| S4 | Structured extraction | add `"response_format":{"type":"json_object"}` | `classification = structured_extraction`; selected model has `structured_output` |
| S5 | Complex reasoning | content `"Analyze step by step the trade-offs ..."` | `classification = complex_reasoning`; selected model has `advanced_reasoning` |
| S6 | Determinism | repeat S3 ×20 | identical `selected_model` and `routing_reason` every time |
| S7 | Explicit model | `"model":"mock-general"` | `deciding_factor = explicit_request` |
| S8 | Unknown model | `"model":"does-not-exist"` | 404 `model_not_found` |
| S9 | Streaming | `"stream": true` | 400 `invalid_request_error`, `param = stream` |
| S10 | Provider timeout | `"model":"mock-timeout"` | 504 `provider_timeout` after `retry_count + 1` attempts |
| S11 | Transient then success | `"model":"mock-flaky"` | 200; `intelliroute.attempts = 2` |
| S12 | Model list | `irm $u/v1/models -Headers $h` | only models allowed by the client's policies; no `api_key_env` or `api_base` |
| S13 | Restricted model requested | `"model":"<a model outside the client's policies>"` | 404 `model_not_found`, same body as S8 apart from `request_id` |
| S14 | Empty registry | restart with `INTELLIROUTE_MODELS_FILE=tests/fixtures/models.empty.yaml`, then repeat S3 | `/health` → `degraded`; chat → 503 `no_available_models` |
| S15 | Required credential missing | restart with `config/models.yaml` (OpenAI declared `required`) and `OPENAI_API_KEY` unset | startup fails, naming provider `openai`, the model, and `OPENAI_API_KEY`; no value is printed |
| S16 | Unsupported capability | add an `image_url` part when no authorized model has `vision` | 422 `unsupported_capability` naming `vision` |

For every request with a valid key, check that the log contains exactly one `routing_decision`
event with the FR-007.1 fields, and no prompt text, response text, key, or hash.

## 6. Container check (NFR-013)

```powershell
docker build -t intelliroute:dev .
docker run --rm -p 8000:8000 -v ${PWD}\config:/app/config:ro `
  -e INTELLIROUTE_MODELS_FILE=config/models.mock.yaml `
  -e INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml intelliroute:dev
```

**Expected**: repeat S1 and S3; the results match running locally. No database, cache, or tracing
service is needed.

## 7. Using a real provider (optional, manual)

Set `OPENAI_API_KEY` (or another provider's key) in `.env` and point `INTELLIROUTE_MODELS_FILE` at
`config/models.yaml`. Restart. The startup log should show that model as available, and S3 should
be served by it. Real-provider checks are never part of the automated suite.
