# Multi-stage Dockerfile for IntelliRoute AI (T077; NFR-001, NFR-013).
# Runtime uses Python 3.11; `test` target verifies compatibility offline under Python 3.11.

FROM python:3.11-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.11-slim AS test
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY config ./config
COPY tests ./tests
COPY specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml ./specs/001-multi-llm-gateway-mvp/contracts/openapi.yaml
RUN uv sync --frozen
CMD ["uv", "run", "--no-sync", "pytest", "--ignore=tests/unit/test_live_smoke_guards.py"]

FROM python:3.11-slim AS runtime
WORKDIR /app
RUN useradd --create-home --shell /usr/sbin/nologin appuser
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]
ENTRYPOINT ["python", "-m", "intelliroute"]
