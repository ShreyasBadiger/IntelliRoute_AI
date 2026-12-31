# Configuration Guide

The authoritative configuration contract is [specs/001-multi-llm-gateway-mvp/contracts/configuration.md](../specs/001-multi-llm-gateway-mvp/contracts/configuration.md). Keep [.env.example](../.env.example) and `config/*.yaml` aligned with this document.

## Starting the Gateway & Logging

- **Supported command**: `uv run python -m intelliroute` (uses `INTELLIROUTE_HOST` and `INTELLIROUTE_PORT`, single worker, `access_log=False`, `log_config=None`).
- **Auto-reload during development**: `uv run uvicorn intelliroute.main:app --reload --no-access-log`.
- **Logging**: Every log line (including Uvicorn's own startup/shutdown messages) goes through the asynchronous JSON queue pipeline. There are no plain-text access-log lines.

## Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `INTELLIROUTE_MODELS_FILE` | `config/models.yaml` | Path to models registry YAML |
| `INTELLIROUTE_ROUTING_FILE` | `config/routing.yaml` | Path to classification rules YAML |
| `INTELLIROUTE_CLIENTS_FILE` | *(required)* | Path to clients SHA-256 hash YAML |
| `INTELLIROUTE_DEFAULT_TIMEOUT_S` | `30` | Default per-attempt timeout (s) |
| `INTELLIROUTE_RETRY_COUNT` | `2` | Max retries after initial attempt (0–2) |
| `INTELLIROUTE_RETRY_BACKOFF_BASE_S` | `0.5` | Exponential backoff base delay (s) |
| `INTELLIROUTE_TOTAL_DEADLINE_S` | `60` | Total request deadline (s) |
| `INTELLIROUTE_MAX_REQUEST_BYTES` | `1048576` | Max HTTP request body size (bytes) |
| `INTELLIROUTE_MAX_MESSAGES` | `256` | Max messages per request |
| `INTELLIROUTE_MAX_IMAGES` | `0` | Max image parts per request (0 = off) |
| `INTELLIROUTE_LOG_QUEUE_CAPACITY` | `10000` | Async log queue size |
| `INTELLIROUTE_LOG_LEVEL` | `INFO` | Minimum log level |
| `INTELLIROUTE_DOCS_ENABLED` | `true` | Enable `/docs`, `/redoc`, `/openapi.json` |
| `INTELLIROUTE_HOST` | `0.0.0.0` | Bind host for `python -m intelliroute` |
| `INTELLIROUTE_PORT` | `8000` | Bind port for `python -m intelliroute` |

Provider credential env vars (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`) are referenced by name in each model's `api_key_env`.

## YAML Configuration Files

- `config/models.yaml` — Default model registry (providers, capabilities, context window, pricing, `billing`, priorities, allowed policies, `free_only_policies`).
- `config/models.mock.yaml` — Offline mock-only registry requiring no credentials.
- `config/models.free.yaml` — Free-tier registry (`billing: free`, `free_only_policies: [general]`).
- `config/routing.yaml` — Classification thresholds, keywords, and capability mappings.
- `config/clients.example.yaml` — Template clients file (placeholder hash matching no key). Copy to `config/clients.local.yaml` for local use.

## Credential Policy (`required` vs `optional`)

- **`required`**: Startup fails if an enabled model of that provider is missing its env var (naming provider, model, and variable — never a value).
- **`optional`** (default): Startup succeeds; affected models are marked unavailable (`credentials_missing`).

## Client API Keys

Generate a key with at least 128 bits of entropy (this gives 256 bits) and store only its SHA-256 hash:

```powershell
python -c "import secrets,hashlib;k='ir_'+secrets.token_urlsafe(32);print(k);print(hashlib.sha256(k.encode()).hexdigest())"
```

Key rotation is out of scope for this MVP.

## Files Never to Commit

- `.env` and `.env.*` (except `.env.example`)
- `config/clients*.yaml` (except `config/clients.example.yaml`)
- Any plaintext API key or provider credential

## Mock-Only Mode

Set `INTELLIROUTE_MODELS_FILE=config/models.mock.yaml` and `INTELLIROUTE_CLIENTS_FILE=config/clients.local.yaml` in `.env`, with all provider key env vars empty.

## Free-Tier Development (Amendment A1)

To develop without paid subscriptions, set `INTELLIROUTE_MODELS_FILE=config/models.free.yaml` and supply any of `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`. Every model in that file is `billing: free` and `general` is in `free_only_policies`, so no paid model can ever be reached.

- Verify model IDs, capabilities, and quotas against each provider's current documentation.
- Free tiers may use prompts for training — send **non-confidential development data only**.
- Optional manual check (never run in pytest or CI):

  ```powershell
  uv run python scripts/live_smoke.py --confirm-live
  ```
