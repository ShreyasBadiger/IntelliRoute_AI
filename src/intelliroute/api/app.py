"""Composition root: builds the FastAPI app (plan.md §Architecture).

This is the only module that reads `Settings`; it passes plain values inward.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from intelliroute import __version__
from intelliroute.api.errors import register_error_handlers
from intelliroute.api.mappers import RequestLimits
from intelliroute.api.middleware import RequestContextMiddleware
from intelliroute.api.routes import chat, health, models
from intelliroute.application.chat_service import ChatCompletionService
from intelliroute.application.retry import RetryPolicy
from intelliroute.domain.ports import SystemClock
from intelliroute.domain.router import RoutingEngine
from intelliroute.infrastructure.config.loader import ConfigurationError, load_configuration
from intelliroute.infrastructure.config.settings import Settings
from intelliroute.infrastructure.llm.composite_executor import CompositeExecutor
from intelliroute.infrastructure.llm.litellm_executor import LiteLLMExecutor, harden_litellm
from intelliroute.infrastructure.llm.mock_executor import MockModelExecutor
from intelliroute.infrastructure.logging import configure_logging, log_event, stop_logging
from intelliroute.infrastructure.security.key_store import ApiKeyStore

logger = logging.getLogger("intelliroute.app")


def create_app(
    settings: Settings | None = None, *, log_handler: logging.Handler | None = None
) -> FastAPI:
    """Build the gateway app. `log_handler` replaces the console output (used by tests)."""
    resolved = settings if settings is not None else Settings()  # type: ignore[call-arg]

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        listener = configure_logging(
            resolved.log_level, resolved.log_queue_capacity, handler=log_handler
        )
        listener.start()
        app.state.log_listener = listener
        try:
            try:
                loaded = load_configuration(resolved)
            except ConfigurationError as exc:
                log_event(logger, "startup_failed", logging.ERROR, error=str(exc))
                raise
            app.state.registry = loaded.registry
            app.state.rules = loaded.rules
            app.state.clients = loaded.clients
            harden_litellm()
            engine = RoutingEngine(loaded.registry)
            executor = CompositeExecutor(mock=MockModelExecutor(), litellm=LiteLLMExecutor())
            retry_policy = RetryPolicy(resolved.retry_count, resolved.retry_backoff_base_s, clock)
            app.state.key_store = ApiKeyStore(loaded.clients)
            app.state.engine = engine
            app.state.executor = executor
            app.state.retry_policy = retry_policy
            app.state.service = ChatCompletionService(engine, loaded.rules, executor, retry_policy)
            app.state.limits = RequestLimits(resolved.max_messages, resolved.max_images)
            app.state.total_deadline_s = resolved.total_deadline_s
            app.state.clock = clock
            app.state.started_at = int(time.time())
            yield
        finally:
            stop_logging(listener)

    # One clock for request timing and retry deadlines (research R20, finding L6).
    clock = SystemClock()
    docs_url = "/docs" if resolved.docs_enabled else None
    redoc_url = "/redoc" if resolved.docs_enabled else None
    openapi_url = "/openapi.json" if resolved.docs_enabled else None
    app = FastAPI(
        title="IntelliRoute AI",
        version=__version__,
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )
    app.add_middleware(
        RequestContextMiddleware,
        max_request_bytes=resolved.max_request_bytes,
        clock=clock,
    )
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(models.router)
    _declare_request_schemas(app)
    return app


def _declare_request_schemas(app: FastAPI) -> None:
    """Add the chat request schemas, which no route parameter declares, to the OpenAPI document."""
    default_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            document = default_openapi()  # also caches it as `app.openapi_schema`
            schemas = document.setdefault("components", {}).setdefault("schemas", {})
            schemas.update(chat.request_body_openapi()[1])
        assert app.openapi_schema is not None
        return app.openapi_schema

    setattr(app, "openapi", openapi)  # noqa: B010 - FastAPI's documented override point
