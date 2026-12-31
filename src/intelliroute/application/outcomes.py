"""The chat service's two results (data-model.md §2.13; Phase 6 finding M2)."""

from __future__ import annotations

from dataclasses import dataclass

from intelliroute.application.records import RoutingRecord
from intelliroute.domain.errors import ProviderError, RoutingError
from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.routing_types import ExecutionResult
from intelliroute.domain.types import ExecutionStatus


@dataclass(frozen=True)
class ChatOutcome:
    result: ExecutionResult
    record: RoutingRecord
    selected: ModelDefinition


class ChatFailed(Exception):
    """An expected routing or provider failure, with its fully assembled record.

    `cause` is already sanitized; it is `None` only when the deadline passed before any attempt.
    """

    def __init__(
        self,
        status: ExecutionStatus,
        record: RoutingRecord,
        cause: RoutingError | ProviderError | None,
    ) -> None:
        self.status = status
        self.record = record
        self.cause = cause
        super().__init__(f"Chat completion failed: {status.value}")
