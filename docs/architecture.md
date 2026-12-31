# Architecture Reference

A concise overview of IntelliRoute AI. For detailed walkthroughs, see [docs/learning/02-system-architecture.md](learning/02-system-architecture.md), [docs/learning/04-request-lifecycle.md](learning/04-request-lifecycle.md), and [docs/learning/05-technical-decisions.md](learning/05-technical-decisions.md).

## Layers & Dependency Rule

```text
api  →  application  →  domain  ←  infrastructure
```

- **`api/`**: FastAPI routes, Pydantic schemas, `api/mappers.py` (API-to-domain conversion), auth dependency, error handlers, pure-ASGI middleware, and composition root (`api/app.py`).
- **`application/`**: Use-case orchestration (`ChatCompletionService`), `RetryPolicy`, and `RoutingRecord` assembly.
- **`domain/`**: Pure, framework-free routing engine (classification, token estimation, capability resolution, eligibility filtering, ranking, explanation).
- **`infrastructure/`**: YAML config loader/schemas, `ApiKeyStore` (SHA-256 verification), `CompositeExecutor` (`MockModelExecutor` + `LiteLLMExecutor`), and queued JSON logging.

Enforced automatically by `tests/unit/test_layering.py`.

## Routing Workflow & Eligibility Steps

1. **Step 0**: Registry has at least one available model (`no_available_models` otherwise).
2. **Step 1**: Authorized for the caller's policies (`no_eligible_model` 403 for `auto`, `model_not_found` 404 for explicit).
3. **Step 2**: Supports required capabilities (`unsupported_capability` 422).
4. **Step 3**: Available (`unavailable`).
5. **Step 4**: Configured with a priority for the request's classification (auto mode only).
6. **Step 5**: Context window fits estimated input + reserved output tokens.

Eligible models in `auto` mode are ranked by highest priority → lowest exact estimated cost → alphabetical `model_id`.

## Retry, Latency & Logging

- **Single retry mechanism**: `RetryPolicy` retries only the selected model with exponential backoff (or `Retry-After` if larger) within the request deadline. LiteLLM's internal retries are disabled (`num_retries=0`, `max_retries=0`).
- **Latency finalization**: `RequestContextMiddleware` finalizes `latency_ms` and `overhead_ms` at `http.response.start`, then emits exactly one `routing_decision` event through the non-blocking JSON queue after the response is passed on.
- **Error mapping & security**: Authentication (`async def require_client`) runs before JSON body parsing. Errors are sanitized OpenAI-compatible envelopes; secrets, prompt content, and `user` values are never logged or echoed.

## Observability Scope

Under Constitution v1.1.0 phased adoption, this MVP delivers structured JSON logging and per-request routing records. Prometheus metrics and Langfuse distributed tracing are deferred to `specs/002-gateway-observability/spec.md`.
