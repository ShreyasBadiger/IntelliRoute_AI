# IntelliRoute AI Development Instructions

## Project Overview

IntelliRoute AI is an intelligent multi-LLM gateway
that dynamically selects models based on:

- Request complexity
- Model capabilities
- Expected quality
- Estimated inference cost
- Latency
- Provider availability
- Enterprise routing policies

## Technology Stack

- Python
- FastAPI
- LiteLLM
- Redis
- PostgreSQL
- SQLAlchemy
- Pydantic
- Langfuse
- Prometheus
- Docker
- pytest
- uv

## Architecture Principles

1. Follow clean, modular architecture.
2. Separate API, business logic, and infrastructure.
3. Use dependency injection where appropriate.
4. Keep routing algorithms independent of providers.
5. Use LiteLLM for model execution.
6. Avoid duplicating existing LiteLLM capabilities.
7. Make routing policies configurable.
8. Design components for independent testing.
9. Support asynchronous request processing.
10. Keep implementation simple until complexity is justified.

## Development Rules

- Follow Python typing conventions.
- Use Pydantic for request and response validation.
- Use structured logging.
- Never hardcode credentials.
- Never commit .env files.
- Add unit tests for business logic.
- Mock external LLM APIs in tests.
- Handle timeouts and provider failures.
- Avoid unnecessary dependencies.
- Use uv for dependency management.
- Do not introduce frameworks without justification.

## Spec-Driven Development

- Follow GitHub Spec Kit specifications.
- Review specifications before implementation.
- Implement one feature at a time.
- Keep tests aligned with acceptance criteria.
- Do not implement features outside the approved scope.

## Security

- Authenticate incoming requests.
- Enforce authorization before model selection.
- Never log secrets or sensitive prompt content.
- Do not allow unauthorized provider fallback.
- Enforce tenant-level model restrictions.

## Coding Workflow

For each feature:

1. Review the specification.
2. Review the implementation plan.
3. Identify affected modules.
4. Implement the smallest working change.
5. Write or update tests.
6. Execute relevant tests.
7. Explain changes and remaining limitations.