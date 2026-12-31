"""Chat completion orchestration: route, execute with retries, assemble the record (spec FR-009).

Routing and execution stay separate: the engine picks exactly one model, and the retry policy only
ever re-attempts that model with the same `ProviderRequest` (research R2, R11). Expected failures
become `ChatFailed`; anything else propagates to the request middleware (spec FR-009.5).
"""

from __future__ import annotations

from intelliroute.application.outcomes import ChatFailed, ChatOutcome
from intelliroute.application.records import RoutingRecord, usage_cost
from intelliroute.application.retry import RetryPolicy
from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoAuthorizedModelsError,
    NoAvailableModelsError,
    NoEligibleModelError,
    RoutingError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import ClientContext, RoutingRules
from intelliroute.domain.ports import ModelExecutor, ProviderRequest
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.routing_types import ExecutionResult, RoutingRequest
from intelliroute.domain.types import ExecutionStatus

_ROUTING_STATUS: tuple[tuple[type[RoutingError], ExecutionStatus], ...] = (
    (NoAvailableModelsError, ExecutionStatus.NO_AVAILABLE_MODELS),
    (ModelNotFoundError, ExecutionStatus.MODEL_NOT_FOUND),
    (NoAuthorizedModelsError, ExecutionStatus.NO_ELIGIBLE_MODEL),
    (UnsupportedCapabilityError, ExecutionStatus.UNSUPPORTED_CAPABILITY),
    (NoEligibleModelError, ExecutionStatus.NO_ELIGIBLE_MODEL),
)


def routing_status(error: RoutingError) -> ExecutionStatus:
    for error_type, status in _ROUTING_STATUS:
        if isinstance(error, error_type):
            return status
    return ExecutionStatus.INTERNAL_ERROR


class ChatCompletionService:
    def __init__(
        self,
        engine: RoutingEngine,
        rules: RoutingRules,
        executor: ModelExecutor,
        retry: RetryPolicy,
    ) -> None:
        self.engine = engine
        self.executor = executor
        self._rules = rules
        self._retry = retry

    async def complete(
        self,
        request: RoutingRequest,
        provider_request: ProviderRequest,
        client: ClientContext,
        request_id: str,
        deadline: float,
    ) -> ChatOutcome:
        record = RoutingRecord(
            request_id=request_id,
            client_id=client.client_id,
            status=ExecutionStatus.SUCCESS,
            requested_model=request.requested_model,
        )
        try:
            decision = self.engine.route(request, client, self._rules)
        except RoutingError as error:
            classification, required = self.engine.analyze(request, self._rules)
            record.apply_classification(classification, required)
            if isinstance(error, NoEligibleModelError):
                record.excluded_counts = dict(error.excluded_counts)
            record.routing_reason = str(error)
            record.status = routing_status(error)
            raise ChatFailed(record.status, record, error) from None

        record.apply_decision(decision)
        model = decision.selected

        async def attempt(timeout_s: float) -> ExecutionResult:
            return await self.executor.execute(model, provider_request, timeout_s)

        outcome = await self._retry.run(attempt, deadline, model.timeout_s)
        record.apply_execution(outcome)
        record.status = outcome.status
        if outcome.result is None:
            raise ChatFailed(record.status, record, outcome.error)

        record.usage = outcome.result.usage
        record.estimated_cost_usd = usage_cost(model, outcome.result.usage)
        return ChatOutcome(result=outcome.result, record=record, selected=model)
