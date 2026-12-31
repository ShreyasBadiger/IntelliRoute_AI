"""Shared helpers for HTTP-level gateway tests (Phase 6)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.routing_types import ExecutionResult
from tests.conftest import TEST_API_KEYS

CHAT = "/v1/chat/completions"


def auth(key_or_client: str) -> dict[str, str]:
    """`Authorization` header for a test client id (from conftest) or a raw key."""
    key = TEST_API_KEYS.get(key_or_client, key_or_client)
    return {"Authorization": f"Bearer {key}"}


def chat(content: str = "Capital of France?", model: str = "auto", **extra: Any) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": content}], **extra}


@asynccontextmanager
async def http_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@dataclass
class ExecutorSpy:
    """Records every provider execution the gateway makes (model id and request)."""

    calls: list[tuple[ModelDefinition, ProviderRequest]] = field(default_factory=list)

    @property
    def model_ids(self) -> list[str]:
        return [model.model_id for model, _ in self.calls]


def spy_executor(app: FastAPI) -> ExecutorSpy:
    """Wrap the app's composite executor so tests can observe provider calls."""
    spy = ExecutorSpy()
    executor = app.state.executor
    original = executor.execute

    async def execute(
        model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        spy.calls.append((model, request))
        result: ExecutionResult = await original(model, request, timeout_s)
        return result

    executor.execute = execute
    return spy
