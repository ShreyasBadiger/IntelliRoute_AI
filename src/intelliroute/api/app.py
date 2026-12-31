"""Composition root: builds the FastAPI app (plan.md §Architecture).

This is the only module that reads `Settings`; it passes plain values inward.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from intelliroute import __version__
from intelliroute.api.middleware import RequestContextMiddleware
from intelliroute.api.routes import health
from intelliroute.domain.ports import SystemClock
from intelliroute.infrastructure.config.loader import ConfigurationError, load_configuration
from intelliroute.infrastructure.config.settings import Settings
from intelliroute.infrastructure.logging import configure_logging, log_event, stop_logging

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
            yield
        finally:
            stop_logging(listener)

    app = FastAPI(title="IntelliRoute AI", version=__version__, lifespan=lifespan)
    app.add_middleware(
        RequestContextMiddleware,
        max_request_bytes=resolved.max_request_bytes,
        clock=SystemClock(),
    )
    app.include_router(health.router)
    return app
