"""Domain ports: executor and clock protocols, and the provider payload (data-model.md §2.12)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.routing_types import ExecutionResult


@dataclass(frozen=True)
class ProviderRequest:
    """The full request payload passed to the executor (data-model.md §2.12 `ProviderRequest`).

    It is the only full-content carrier. Routing logic never reads it, and its content and `user`
    value are excluded from `repr` so they can't leak into logs by accident.
    """

    messages: tuple[Mapping[str, Any], ...] = field(repr=False)
    params: Mapping[str, Any] = field(default_factory=dict, repr=False)
    user: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "messages", tuple(self.messages))
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))


class ModelExecutor(Protocol):
    """Executes one provider attempt. Raises `ProviderError` on failure."""

    async def execute(
        self, model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult: ...


class Clock(Protocol):
    """Monotonic time and sleeping, injectable so retry and deadline logic is testable."""

    def monotonic(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """The default `Clock`, built on `time.monotonic` and `asyncio.sleep`."""

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
