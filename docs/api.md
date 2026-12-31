# API Reference

The authoritative API contract is [specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml](../specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml). FastAPI's generated `/docs`, `/redoc`, and `/openapi.json` endpoints are informational, may differ slightly, and should be disabled in production with `INTELLIROUTE_DOCS_ENABLED=false`.

## Endpoints

- **`GET /health`**: Unauthenticated. Returns `status` (`ok` or `degraded`), `models_total`, `models_available`, and `version`. Never exposes model IDs.
- **`GET /v1/models`**: Authenticated (`Authorization: Bearer <key>`). Lists only models allowed by the caller's policies, with `id`, `object`, `created` (gateway startup time in Unix seconds), `owned_by`, and `intelliroute` metadata (`provider`, `capabilities`, `context_window`, `pricing`, `billing`, `available`, `priorities`). Never exposes `api_key_env`, `api_base`, or `provider_model`.
- **`POST /v1/chat/completions`**: Authenticated OpenAI-compatible non-streaming chat completion endpoint. Authentication runs before JSON body parsing.

## Request Limits (FR-001.8)

| Limit | Default | Env Variable | Error |
|-------|---------|--------------|-------|
| Body size | 1,048,576 bytes (1 MB) | `INTELLIROUTE_MAX_REQUEST_BYTES` | 413 `payload_too_large` |
| Messages count | 256 | `INTELLIROUTE_MAX_MESSAGES` | 400 `invalid_request` (`param: messages`) |
| Image parts | 0 (disabled) | `INTELLIROUTE_MAX_IMAGES` | 400 `invalid_request` (`param: messages.<i>.content.<j>`) |

## Privacy: `user` Field (FR-001.9)

The optional `user` string is forwarded unchanged to the selected provider and is **never** logged, placed in routing records, echoed in headers, or included in error responses.

## Response Metadata & Headers

Successful `POST /v1/chat/completions` responses include an `intelliroute` extension object (with provisional `latency_ms`) and matching `X-IntelliRoute-*` headers (`X-IntelliRoute-Request-Id`, selected model, provider, classification, etc.). The authoritative finalized `latency_ms` and `overhead_ms` are written in the `routing_decision` JSON log event after response preparation.

## The Two Costs

1. **Pre-routing estimate** (shown inside `routing_reason`): computed from estimated input tokens + reserved output tokens against configured model prices, used solely for tie-breaking during ranking.
   - Example: `estimated cost $0.000150`
2. **Usage-based cost** (`intelliroute.estimated_cost_usd`): computed after execution from provider-reported token usage (`null` when usage is unavailable, `"0.000000"` for `billing: free` models including mock models with synthetic prices).
   - Example: `"estimated_cost_usd": "0.000042"`

## Retry & Deadline Behavior (FR-006.3, FR-009.4)

- Retries apply **only to the selected model** (no cross-model or cross-provider fallback).
- Retryable: connection errors, timeouts (408), rate limits (429), and retryable 5xx (500, 502, 503, 504, 529).
- Non-retryable: 401, 403, 400/404/413/422, permanent provider errors, and malformed responses.
- Up to `INTELLIROUTE_RETRY_COUNT` retries (0–2, default 2) with exponential backoff (`INTELLIROUTE_RETRY_BACKOFF_BASE_S`, default 0.5 s) or `Retry-After` if larger, bounded by `INTELLIROUTE_TOTAL_DEADLINE_S` (default 60 s).

## Error Envelope (FR-009.1, FR-009.2)

All errors return `{"error": {"message", "type", "code", "param", "request_id"}}`:
- Unknown paths return `404` `invalid_request` (`param: null`, fixed message without echoing the path, no routing record).
- Unsupported methods return `405` `invalid_request` (`param: null`, preserving `Allow`, no routing record).
- See [README.md](../README.md#error-codes-fr-0092) for the full status/code table.

## Request Examples

- **Auto routing**: `{"model": "auto", "messages": [{"role": "user", "content": "Capital of France?"}]}`
- **Explicit model**: `{"model": "mock-general", "messages": [{"role": "user", "content": "Hi"}]}`
- **Structured output**: add `"response_format": {"type": "json_object"}`
- **Tools**: add `"tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {}}}}]`
