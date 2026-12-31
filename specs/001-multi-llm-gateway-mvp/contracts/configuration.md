# Contract: Configuration Files

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

The gateway reads three YAML files and its environment settings at startup. The whole set is
validated before the gateway serves any traffic (FR-010.2). If any check fails, the process exits
with a non-zero code and an error that names the file, the entry, and the field path (FR-009.3).
Error messages never include values that look like secrets.

| File | Env var | Committed? | Contains secrets? |
|------|---------|-----------|-------------------|
| `models.yaml` | `INTELLIROUTE_MODELS_FILE` | Yes | No (credential env var *names* only) |
| `routing.yaml` | `INTELLIROUTE_ROUTING_FILE` | Yes | No |
| `clients.yaml` | `INTELLIROUTE_CLIENTS_FILE` | **No** (only `clients.example.yaml`) | Key hashes only; still treated as sensitive and mounted as a secret |

All objects reject unknown keys.

---

## 1. `models.yaml`

```yaml
version: 1
policies: [general, internal-only, sensitive-data]
free_only_policies: []                 # optional (Amendment A1): policies that only `billing: free` models may allow

providers:                             # optional; providers not listed default to credentials: optional
  openai:    { credentials: required } # production example: missing OPENAI_API_KEY fails startup
  anthropic: { credentials: optional } # missing key → its models unavailable (credentials_missing)
  # mock may NOT appear here (it never uses credentials)

models:
  - id: fast-small                     # public id; ^[a-z0-9][a-z0-9._-]{0,63}$; unique
    provider: openai                   # openai | anthropic | gemini | groq | openrouter | vllm | mock
    provider_model: openai/gpt-4o-mini # string passed to LiteLLM; must start with the provider's prefix; never exposed via API
    capabilities: [chat, structured_output, tool_calling]   # must include chat
    context_window: 128000             # tokens, > 0
    pricing: { input_per_mtok: "0.15", output_per_mtok: "0.60" }   # USD per 1M tokens, >= 0
    enabled: true                      # default true
    priorities:                        # classification -> 0..1000 (higher wins); omitted = ineligible
      simple: 900
      moderate: 600
      structured_extraction: 500
    allowed_policies: [general, internal-only]   # non-empty, subset of top-level policies
    billing: paid                      # free | paid; default paid (mock: always free); never a routing input
    timeout_s: 20                      # optional; default INTELLIROUTE_DEFAULT_TIMEOUT_S
    api_key_env: OPENAI_API_KEY        # required for openai/anthropic/gemini/groq/openrouter; ^[A-Z][A-Z0-9_]*$

  - id: deep-reasoner
    provider: anthropic
    provider_model: anthropic/claude-sonnet-4-5
    capabilities: [chat, advanced_reasoning, structured_output, tool_calling, vision, long_context]
    context_window: 200000
    pricing: { input_per_mtok: "3.00", output_per_mtok: "15.00" }
    priorities: { complex_reasoning: 900, structured_extraction: 300, moderate: 200 }
    allowed_policies: [general, internal-only, sensitive-data]
    api_key_env: ANTHROPIC_API_KEY

  - id: gemini-flash
    provider: gemini
    provider_model: gemini/gemini-2.0-flash
    capabilities: [chat, structured_output, vision, long_context]
    context_window: 1000000
    pricing: { input_per_mtok: "0.10", output_per_mtok: "0.40" }
    priorities: { simple: 800, moderate: 700 }
    allowed_policies: [general]
    api_key_env: GEMINI_API_KEY

  - id: onprem-llama
    provider: vllm
    provider_model: hosted_vllm/meta-llama/Llama-3.1-8B-Instruct
    api_base: http://vllm.internal:8000/v1   # required for vllm; no userinfo/query string
    capabilities: [chat]
    context_window: 8192
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    priorities: { simple: 700 }
    allowed_policies: [internal-only, sensitive-data]

  - id: mock-general
    provider: mock
    provider_model: mock/general
    capabilities: [chat, structured_output, advanced_reasoning, tool_calling, vision]
    context_window: 32000
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    priorities: { simple: 100, moderate: 100, complex_reasoning: 100, structured_extraction: 100 }
    allowed_policies: [general]
    mock:                               # only allowed when provider: mock
      behavior: echo                    # echo|fixed|timeout|connection_error|transient|rate_limited|error|transient_then_success|no_usage|malformed
      latency_ms: 0                     # simulated slowness (combine with a short timeout_s to force real timeouts)
      fixed_content: null               # only with behavior: fixed
      retry_after_s: null               # only with behavior: rate_limited (simulated Retry-After)
```

**Rejected at startup** (examples):

- A duplicate `id`.
- The reserved `id: auto`, which means automatic routing in a request's `model` field (spec
  FR-001.2). Only the exact value is reserved; ids such as `auto-fast` are allowed.
- `capabilities` without `chat`.
- An unknown capability, provider, or classification key.
- A negative price, or `context_window` ≤ 0.
- An empty `priorities` or `allowed_policies` list.
- A policy that isn't declared under `policies`.
- `api_key_env` missing for a provider that requires it.
- `api_base` missing for `vllm`, or containing userinfo or a query string.
- A `mock` block on a provider other than `mock`, or `retry_after_s` on a mock behavior other
  than `rate_limited`.
- `mock` listed under `providers`, or a `credentials` value other than `required` or `optional`.
- A `required` vllm provider with an enabled model that has no `api_key_env`.
- A `provider_model` that doesn't start with its provider's LiteLLM prefix: `openai/`,
  `anthropic/`, `gemini/`, `groq/`, `openrouter/`, `hosted_vllm/` (vllm), or `mock/` (spec
  FR-006.4; owner-approved). The check is exact and case-sensitive, needs a model identifier
  after the prefix, applies to disabled entries too, and runs during configuration loading. This
  keeps each credential with the vendor it belongs to. The error names the entry, field, and
  expected prefix, never the configured value.
- `billing: free` with a non-zero price on a non-mock provider (mock models are always free and
  may carry synthetic prices, used only for cost-ranking tests); `billing: paid` on a `mock`
  model; a `paid` model
  (including one that leaves `billing` out) whose `allowed_policies` include a policy listed in
  `free_only_policies`; a `free_only_policies` entry that isn't declared under `policies`
  (spec FR-010.5).
- Any literal credential field (`api_key`, `token`, ...), because unknown keys are rejected.
- Any string that looks like a secret (`sk-…`, `sk-ant-…`, `AIza…`, or a long high-entropy token).

An empty `models: []` list is **valid**. The gateway starts, `/health` reports `degraded`, and
chat requests return 503 `no_available_models` (spec FR-005.2, step 0).

**Credential resolution at startup** (spec FR-010.4; enabled models only):

| Situation | Result |
|-----------|--------|
| `enabled: false` | Model unavailable with reason `disabled_in_config`; credentials are not checked |
| Provider `required`, variable named by `api_key_env` is unset or empty | **Startup fails**: `provider 'openai' requires credentials: model 'fast-small' env var OPENAI_API_KEY is not set` (no values are ever printed) |
| Provider `optional` (or not listed), variable unset or empty | Model unavailable with reason `credentials_missing`; logged once by model id; startup continues |
| Provider `mock` | Always available when enabled; never needs credentials |

### 1a. Free-tier development registry (`config/models.free.yaml`, Amendment A1)

For development without paid subscriptions (spec FR-010.5, FR-010.6). Every provider is optional,
so a model whose key isn't set is simply unavailable; the mock model keeps the gateway usable
with no keys at all. All entries are `billing: free`, and `general` is free-only, so no request
under this file can reach a paid model.

```yaml
version: 1
policies: [general]
free_only_policies: [general]

models:
  - id: groq-llama-fast
    provider: groq
    provider_model: groq/llama-3.1-8b-instant          # the provider's actual model id; verify in its catalog
    capabilities: [chat]                                 # declare only what this model supports
    context_window: 131072
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    billing: free
    priorities: { simple: 800, moderate: 600 }
    allowed_policies: [general]
    api_key_env: GROQ_API_KEY

  - id: openrouter-llama-free
    provider: openrouter
    provider_model: openrouter/meta-llama/llama-3.3-70b-instruct:free   # `:free` variant; verify availability
    capabilities: [chat]
    context_window: 65536
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    billing: free
    priorities: { moderate: 700, complex_reasoning: 300 }
    allowed_policies: [general]
    api_key_env: OPENROUTER_API_KEY

  - id: gemini-flash-free
    provider: gemini
    provider_model: gemini/gemini-2.0-flash
    capabilities: [chat, structured_output, vision, long_context]
    context_window: 1000000
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    billing: free
    priorities: { simple: 700, moderate: 700, structured_extraction: 600 }
    allowed_policies: [general]
    api_key_env: GEMINI_API_KEY

  - id: mock-general                                     # always available; no key needed
    provider: mock
    provider_model: mock/general
    capabilities: [chat, structured_output, advanced_reasoning, tool_calling, vision]
    context_window: 32000
    pricing: { input_per_mtok: "0", output_per_mtok: "0" }
    priorities: { simple: 100, moderate: 100, complex_reasoning: 100, structured_extraction: 100 }
    allowed_policies: [general]
    mock: { behavior: echo }
```

- **Identifiers and capabilities are examples.** Free-tier catalogs, context windows, tool and
  vision support, and quotas change over time. Check each provider's current documentation and
  declare only the capabilities that specific model supports (spec FR-003.4). Nothing about a
  provider is inferred or hardcoded.
- **Rate limits** are not configured or enforced by the gateway. Free-tier 429 responses are
  retried per FR-009.4, honoring `Retry-After`, and then returned as `provider_error`.
- **Data use**: some free tiers may use prompts for training. Use them for non-confidential
  development data only.

## 2. `routing.yaml`

```yaml
version: 1
thresholds:
  moderate_min_tokens: 300
  moderate_min_turns: 3
  complex_min_tokens: 2000
  complex_min_turns: 8
  long_context_min_tokens: 32000
  default_output_reserve_tokens: 1024
keywords:
  reasoning: [step by step, analyze, analyse, compare, prove, derive, trade-off, tradeoffs, root cause, evaluate]
  extraction: [extract, as json, json schema, structured output, parse into]
classification_capabilities:
  structured_extraction: [structured_output]
  complex_reasoning: [advanced_reasoning]
  moderate: []
  simple: []
```

The following must hold:

- `version` equals `1` (data-model `RoutingFile.version`).
- `moderate_min_tokens < complex_min_tokens < long_context_min_tokens`.
- `moderate_min_turns < complex_min_turns`.
- Keywords are non-empty, lowercase, and unique within each list.
- `classification_capabilities` covers all four classifications.

Precedence is fixed in code and can't be configured (spec FR-004.4). Keywords are matched only
against `user`-role text content, case-insensitively, on word boundaries (spec FR-004.2).
`default_output_reserve_tokens` is the reserved output used in the context-window check when a
request sets neither `max_completion_tokens` nor `max_tokens` (spec FR-005.7).

## 3. `clients.yaml` (not committed; `clients.example.yaml` is)

```yaml
version: 1
clients:
  - client_id: demo-app
    key_sha256: "<64 lowercase hex chars = sha256(api_key)>"
    enabled: true
    policies: [general]
```

The following must hold:

- `version` equals `1` (data-model `ClientsFile.version`).
- `client_id` and `key_sha256` are unique.
- `key_sha256` matches `^[0-9a-f]{64}$`.
- Every policy is declared in `models.yaml`.

**Valid by design** (spec FR-010.7): a declared policy that no model allows, and a client whose
policies match no configured model, both load without error. At request time such a client fails
closed: 403 `no_eligible_model` for `model: "auto"`, 404 `model_not_found` for an explicit model,
and an empty `GET /v1/models` list. It is never routed to an unauthorized model.

**Key strength** (spec FR-002.5): every key MUST carry at least 128 bits from a cryptographically
secure generator. The command below produces 256 bits:
`python -c "import secrets,hashlib;k='ir_'+secrets.token_urlsafe(32);print(k);print(hashlib.sha256(k.encode()).hexdigest())"`.
Give the client the first line and store only the second. The gateway rejects any presented key
shorter than 22 characters before hashing it.

**No usable key is shipped** (spec FR-002.5): no usable key appears in `config/`, `docs/`,
`README.md`, or `quickstart.md`. `config/clients.example.yaml` contains only a placeholder hash
that matches no real key. For local development, generate your own key with the command above
and put its hash in the git-ignored `config/clients.local.yaml`.

**Test-only keys** are allowed only in `tests/conftest.py` and `tests/fixtures/clients.test.yaml`.
They are isolated to test apps built from test fixtures, must not authenticate against any live
deployment, must not grant access to real providers, and are never production credentials.

Key rotation (two active keys for one client) is out of MVP scope.

## 4. Environment variables

| Variable | Purpose | Default |
|----------|---------|---------|
| `INTELLIROUTE_MODELS_FILE` | Path to `models.yaml` | `config/models.yaml` |
| `INTELLIROUTE_ROUTING_FILE` | Path to `routing.yaml` | `config/routing.yaml` |
| `INTELLIROUTE_CLIENTS_FILE` | Path to the clients file | **required** |
| `INTELLIROUTE_DEFAULT_TIMEOUT_S` | Per-attempt provider timeout (capped by the time left before the deadline) | `30` |
| `INTELLIROUTE_RETRY_COUNT` | Same-model retries after the first attempt, for retryable errors only (0–2) | `2` |
| `INTELLIROUTE_RETRY_BACKOFF_BASE_S` | Exponential backoff base: waits are base, then 2 × base (no jitter) | `0.5` |
| `INTELLIROUTE_TOTAL_DEADLINE_S` | Total request deadline covering all attempts and waits | `60` |
| `INTELLIROUTE_MAX_REQUEST_BYTES` | Maximum request body size; larger bodies get 413 | `1048576` (1 MB) |
| `INTELLIROUTE_MAX_MESSAGES` | Maximum messages per request; more get 400 | `256` |
| `INTELLIROUTE_MAX_IMAGES` | Maximum image parts per request; more get 400 (`0` disables images) | `0` |
| `INTELLIROUTE_LOG_QUEUE_CAPACITY` | Capacity of the bounded logging queue; when full, records are dropped (never blocking requests) and counted in `log_records_dropped` events | `10000` |
| `INTELLIROUTE_LOG_LEVEL` | Log level | `INFO` |
| `INTELLIROUTE_HOST`, `INTELLIROUTE_PORT` | Bind address, used by the `python -m intelliroute` entry point (spec NFR-013) | `0.0.0.0`, `8000` |
| `INTELLIROUTE_DOCS_ENABLED` | Serve the informational `/docs`, `/redoc`, `/openapi.json` pages (unauthenticated). Set `false` in production; `contracts/openapi.yaml` stays authoritative (spec FR-001.7) | `true` |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, … | Provider credentials, named by each model's `api_key_env` | unset |

`.env` is supported for local development only and is git-ignored. `.env.example` is committed with
empty values.

**Starting the gateway** (spec NFR-013, FR-007.5): `python -m intelliroute` (for example
`uv run python -m intelliroute`) reads these settings and starts Uvicorn on the configured host
and port, with one worker, Uvicorn's access log disabled, and Uvicorn's own loggers routed into
the gateway's asynchronous JSON logging. The container uses the same entry point. Running
`uvicorn intelliroute.main:app` directly (for example with `--reload`) also works but must add
`--no-access-log`.
