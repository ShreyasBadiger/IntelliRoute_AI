# IntelliRoute AI

An OpenAI-compatible multi-LLM gateway built with FastAPI and LiteLLM that deterministically routes chat completion requests to the most appropriate configured model.

## Prerequisites

- Python 3.11+ (`.python-version` pins `3.12`)
- [uv](https://docs.astral.sh/uv/)
- Docker (optional, for container packaging and the Python 3.11 test target)

## Install

```powershell
uv sync
```

This creates `.venv` from `pyproject.toml` and `uv.lock` (including dev tools). If your environment uses `proj_venv`, set `$env:UV_PROJECT_ENVIRONMENT = "proj_venv"` before running `uv` commands.

## Configure

1. Copy `.env.example` to `.env` (git-ignored):

   ```powershell
   Copy-Item .env.example .env
   ```

2. Generate a local API key (at least 128 bits of entropy; no usable key is shipped) and its SHA-256 hash:

   ```powershell
   python -c "import secrets,hashlib;k='ir_'+secrets.token_urlsafe(32);print(k);print(hashlib.sha256(k.encode()).hexdigest())"
   ```

3. Copy `config/clients.example.yaml` to `config/clients.local.yaml` (git-ignored) and paste the SHA-256 hash as `key_sha256`. Keep the plaintext `ir_...` key private.

4. For offline mock-only development, set in `.env`:

   ```env
   INTELLIROUTE_MODELS_FILE=config/models.mock.yaml
   INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml
   ```

   For free-tier providers without paid subscriptions, see [docs/configuration.md](docs/configuration.md).

## Run Locally

```powershell
uv run python -m intelliroute
```

Or with auto-reload during development:

```powershell
uv run uvicorn intelliroute.main:app --reload --no-access-log
```

## Test & Quality Gates

```powershell
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run mypy scripts/live_smoke.py
uv run pytest
uv run pytest tests/eval -s
uv run pytest -m perf -s
```

All automated tests run offline with an autouse network guard and cleared provider credentials.

## Docker

```powershell
docker build -t intelliroute:dev .
docker run --rm -p 8000:8000 -v ${PWD}\config:/app/config:ro `
  -e INTELLIROUTE_MODELS_FILE=config/models.mock.yaml `
  -e INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml `
  -e INTELLIROUTE_DOCS_ENABLED=false intelliroute:dev

# Verify Python 3.11 compatibility offline
docker build --target test -t intelliroute:test .
docker run --rm intelliroute:test
```

## API Usage Examples

### PowerShell

```powershell
$headers = @{ Authorization = "Bearer <your-key>"; "Content-Type" = "application/json" }
$body = @{ model = "auto"; messages = @(@{ role = "user"; content = "Capital of France?" }) } | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "http://localhost:8000/v1/chat/completions" -Method Post -Headers $headers -Body $body
```

### curl

```bash
curl -s http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer <your-key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Capital of France?"}]}'
```

### OpenAI Python SDK

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="<your-key>")
completion = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Capital of France?"}],
)
print(completion.model, completion.choices[0].message.content)
```

## Error Codes (FR-009.2)

| Scenario | HTTP | `code` |
|----------|------|--------|
| Missing, unknown, or disabled API key | 401 | `invalid_api_key` |
| Request body larger than configured limit | 413 | `payload_too_large` |
| Invalid request (malformed JSON, schema, limits) | 400 | `invalid_request` |
| Unknown or unauthorized explicit model | 404 | `model_not_found` |
| Unsupported required capability | 422 | `unsupported_capability` |
| Caller authorized for no models (auto) | 403 | `no_eligible_model` |
| Authorized models exist, none currently eligible | 503 | `no_eligible_model` |
| No models configured or none available | 503 | `no_available_models` |
| Final provider attempt timed out | 504 | `provider_timeout` |
| Provider failure or malformed response | 502 | `provider_error` |
| Unexpected internal failure | 500 | `internal_error` |
| Unknown path | 404 | `invalid_request` |
| Unsupported HTTP method (`Allow` header kept) | 405 | `invalid_request` |

## Documentation

- API reference: [docs/api.md](docs/api.md)
- Configuration guide: [docs/configuration.md](docs/configuration.md)
- Architecture reference: [docs/architecture.md](docs/architecture.md)
- In-depth learning guides: [docs/learning/](docs/learning/)
- Specifications & contracts: [specs/001-multi-llm-gateway-mvp/](specs/001-multi-llm-gateway-mvp/)

CI is optional and is not part of this MVP.
