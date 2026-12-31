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

This repository's own development environment is `proj_venv` rather than `.venv`. To use it,
run `$env:UV_PROJECT_ENVIRONMENT = "proj_venv"` in each new shell before any `uv` command. Both
directory names are git-ignored.

## 2. Configure for local mock-only use

```powershell
Copy-Item .env.example .env                                       # git-ignored
# Generate your own local API key (at least 128 bits; this command gives 256). No usable key is shipped.
python -c "import secrets,hashlib;k='ir_'+secrets.token_urlsafe(32);print(k);print(hashlib.sha256(k.encode()).hexdigest())"
# Create config\clients.local.yaml (git-ignored), using clients.example.yaml as the template,
# and paste the second line (the SHA-256 hash) as key_sha256. Keep the first line (the key) private.
# .env: INTELLIROUTE_MODELS_FILE=config/models.mock.yaml
#       INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml
```

`config/clients.example.yaml` contains only a placeholder hash that matches no key (spec
FR-002.5). Never commit `clients.local.yaml` or your generated key.

`config/models.mock.yaml` defines mock models that cover every classification, capability,
policy, and mock behavior (see `configuration.md` §1).

## 3. Run the automated validation (primary gate)

```powershell
uv run ruff check .
uv run mypy src
uv run mypy scripts/live_smoke.py   # only after T087 has created the script; same strict settings; type-checked, never run here
uv run pytest                       # unit + integration + contract + eval; no network, no credentials
uv run pytest tests/eval -s         # SC-004/SC-005: prints confusion matrix, accuracy, per-class recall
uv run pytest -m perf -s            # SC-009 benchmark (tests/perf/test_bench_overhead.py, R20): diagnostic here;
                                    # the p95 gate applies only with IR_BENCH_REFERENCE=1 on reference hardware
```

**Expected**: everything passes with no provider credentials set. The autouse network guard fails
any test that tries to reach a non-loopback address (SC-010). The OpenAI SDK compatibility test
runs in-process (SC-001a). Until the evaluation dataset is human-labeled (T036 part (b)), the
SC-004 accuracy test is **skipped**; a skip is not a pass, and SC-004 is accepted only on an
executed holdout run (spec SC-004).

## 4. Run the gateway

```powershell
uv run python -m intelliroute
```

**Expected**: the startup log is JSON lines, including Uvicorn's own startup messages. It
includes one `config_loaded` event with model, policy, and client counts, and one
`model_unavailable` event for each model whose credentials are missing (model id and reason
only). There are **no** plain-text access-log lines; request-scoped information appears only in
the gateway's JSON events. (For auto-reload while developing,
`uv run uvicorn intelliroute.main:app --reload --no-access-log` also works.)

## 5. Manual smoke scenarios

Set the variables once, using the key you generated in step 2:
`$k = "<your generated key>"; $h = @{ Authorization = "Bearer $k" }; $u = "http://localhost:8000"`.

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
| S10 | Provider timeout | `"model":"mock-timeout"` | 504 `provider_timeout` after up to `retry_count + 1` attempts (default 3), with backoff waits of 0.5 s and 1 s, and never later than the total request deadline (default 60 s) |
| S11 | Transient then success | `"model":"mock-flaky"` | 200; `intelliroute.attempts = 2` |
| S12 | Model list | `irm $u/v1/models -Headers $h` | only models allowed by the client's policies; no `api_key_env` or `api_base` |
| S13 | Restricted model requested | `"model":"<a model outside the client's policies>"` | 404 `model_not_found`, same body as S8 apart from `request_id` |
| S14 | Empty registry | restart with `INTELLIROUTE_MODELS_FILE=tests/fixtures/models.empty.yaml`, then repeat S3 | `/health` → `degraded`; chat → 503 `no_available_models` |
| S15 | Required credential missing | restart with `config/models.yaml` (OpenAI declared `required`) and `OPENAI_API_KEY` unset | startup fails, naming provider `openai`, the model, and `OPENAI_API_KEY`; no value is printed |
| S16 | Unsupported capability | Generate a second local key and add it to `config/clients.local.yaml` with `policies: [text-only]`; the only model for that policy is `mock-text`, which has no `vision`. Restart with `INTELLIROUTE_MAX_IMAGES=1`, then, using the second key, add an `image_url` part to S3's request. | 422 `unsupported_capability` naming `vision` (no authorized model supports it). With the first key (created from the `clients.example.yaml` template with `policies: [general]`; `mock-general` declares `vision` and allows `general`, T024), the same request is routed and returns 200 |
| S16b | Malformed JSON | POST the body `{"model":"auto",` (a) without a key, (b) with an invalid key, (c) with your key | (a) and (b): 401 `authentication_error`; (c): 400 `invalid_request` with `param: null`, plus one `routing_decision` event |
| S17 | Oversized body | POST a body larger than 1 MB (for example a 1.1 MB user message); PowerShell and curl send an honest `Content-Length` | 413 `payload_too_large`; `X-IntelliRoute-Request-Id` present; a `request_rejected` log event without `client_id`, no `routing_decision` event (a body streamed without `Content-Length` after authentication would instead produce one minimal `invalid_request` record; covered by the automated tests) |
| S18 | Too many messages | POST 257 messages | 400 `invalid_request`, `param = messages` |
| S19 | Image with default limit | with the default `INTELLIROUTE_MAX_IMAGES=0`, add one `image_url` part | 400 `invalid_request`, `param` pointing to the image part |
| S20 | Unknown path and wrong method | `iwr $u/v1/nope`; `iwr $u/v1/chat/completions -Method Get -Headers $h` | 404 and 405 (with `Allow: POST`), both in the error envelope with `code: invalid_request` and the request id; no `routing_decision` event |
| S21 | Docs exposure | `iwr $u/docs`, then restart with `INTELLIROUTE_DOCS_ENABLED=false` and repeat | 200 the first time; 404 envelope after the restart |

For every request with a valid key, check that the log contains exactly one `routing_decision`
event with the FR-007.1 fields, including `client_id` and `overhead_ms`. Check that it contains no
prompt text, response text, key, hash, or `user` value. To test the `user` field, send
`"user": "privacy-marker-123"` and confirm that the marker appears in no log, header, or error
body.

## 6. Container check (NFR-013)

```powershell
docker build -t intelliroute:dev .
docker run --rm -p 8000:8000 -v ${PWD}\config:/app/config:ro `
  -e INTELLIROUTE_MODELS_FILE=config/models.mock.yaml `
  -e INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml `
  -e INTELLIROUTE_DOCS_ENABLED=false intelliroute:dev
docker build --target test -t intelliroute:test .   # Python 3.11 compatibility (spec NFR-001)
docker run --rm intelliroute:test                    # runs the full suite under Python 3.11, offline
```

**Expected**: repeat S1 and S3; the results match running locally. The container runs as a
non-root user, starts with `python -m intelliroute`, and reports healthy through its
`HEALTHCHECK` on `/health`. No database, cache, or tracing service is needed. The `test` image
passes the suite with the same result as locally (only the SC-004 accuracy test may skip, until
labeling is done).

## 7. Using a real provider (optional, manual)

Set `OPENAI_API_KEY` (or another provider's key) in `.env` and point `INTELLIROUTE_MODELS_FILE` at
`config/models.yaml`. Restart. The startup log should show that model as available, and S3 should
be served by it. Real-provider checks are never part of the automated suite.

## 8. Free-tier providers without a paid subscription (optional, manual; Amendment A1)

1. Get free-tier keys for any of Google Gemini (AI Studio), GroqCloud, and OpenRouter. Check each
   provider's current free-tier terms; some may use prompts for training, so send only
   non-confidential data.
2. In `.env`, set `INTELLIROUTE_MODELS_FILE=config/models.free.yaml` and whichever of
   `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY` you have. Missing keys are fine:
   those models are just unavailable (`credentials_missing`), and `mock-general` always works.
3. Restart. `config_loaded` and `model_unavailable` events show which models are available, and
   `/v1/models` lists each model with `billing: free`.
4. Request a model explicitly, for example `"model":"groq-llama-fast"`. `intelliroute.provider`
   is `groq`. Every model in this file is free, and `general` is free-only, so no request can
   reach a paid model.
5. Optional manual check of your real free-tier keys (not part of `uv run pytest`, never run in
   CI): `uv run python scripts/live_smoke.py --confirm-live`. It sends at most a few synthetic
   requests, one at a time, only to `billing: free` models. It prints each model's status,
   attempts, and latency, never your keys, and skips any provider whose key isn't set. Without
   `--confirm-live`, or when the `CI` variable is set, it makes no call.

Free-tier model identifiers, capabilities, and quotas change. If a request returns 502
`provider_error`, check the provider's current catalog and your quota, then update
`config/models.free.yaml`.
