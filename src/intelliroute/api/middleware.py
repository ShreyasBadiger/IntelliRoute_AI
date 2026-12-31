"""Pure-ASGI request middleware (research R20, R21; spec FR-001.8, FR-007.5, SC-009).

For every HTTP request it:

- generates the request id, puts it in the logging context and on every response;
- enforces the body-size limit before parsing and authentication (413 `payload_too_large`);
- when the response starts, finalizes the latency of the routing record left on the request state;
- turns any unexpected exception into a sanitized 500 `internal_error` (or, once the response has
  started, just logs it), with exactly one record for authenticated requests;
- after the response has been passed on, writes exactly one `routing_decision` event.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Protocol, runtime_checkable

from intelliroute.api.schemas.errors import ErrorResponse
from intelliroute.application.records import RoutingRecord
from intelliroute.domain.models import ClientContext
from intelliroute.domain.ports import Clock
from intelliroute.domain.types import ExecutionStatus
from intelliroute.infrastructure.logging import client_id_var, log_event, request_id_var

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

REQUEST_ID_HEADER = b"x-intelliroute-request-id"
STATE_REQUEST_ID = "request_id"
STATE_T0 = "request_t0"
STATE_ROUTING_RECORD = "routing_record"
STATE_CLIENT = "client"
STATE_REQUESTED_MODEL = "requested_model"

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

logger = logging.getLogger("intelliroute.request")


@runtime_checkable
class FinalizableRecord(Protocol):
    """A routing record whose latency the middleware sets once the response is prepared."""

    def finalize(self, latency_ms: float) -> dict[str, Any]: ...


def new_request_id() -> str:
    """`req_` + a 26-character ULID-like id (48-bit millisecond time + 80 random bits)."""
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "req_" + "".join(reversed(chars))


class _BodyTooLargeError(Exception):
    """Raised from the wrapped `receive` once the body passes the limit."""


def _declared_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", []):
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, max_request_bytes: int, clock: Clock) -> None:
        if max_request_bytes <= 0:
            raise ValueError("max_request_bytes must be > 0")
        self.app = app
        self.max_request_bytes = max_request_bytes
        self.clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = new_request_id()
        t0 = self.clock.monotonic()
        state = scope.setdefault("state", {})
        state[STATE_REQUEST_ID] = request_id
        state[STATE_T0] = t0
        request_token = request_id_var.set(request_id)
        client_token = client_id_var.set(None)
        try:
            await self._handle(scope, receive, send, request_id, t0, state)
        finally:
            client_id_var.reset(client_token)
            request_id_var.reset(request_token)

    async def _handle(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        request_id: str,
        t0: float,
        state: MutableMapping[str, Any],
    ) -> None:
        declared = _declared_length(scope)
        if declared is not None and declared > self.max_request_bytes:
            self._log_rejected("content_length_exceeds_limit", declared)
            await self._send_payload_too_large(send, request_id)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_request_bytes:
                    raise _BodyTooLargeError
            return message

        response_started = False
        log_fields: dict[str, Any] | None = None

        async def send_with_context(message: Message) -> None:
            nonlocal response_started, log_fields
            if message["type"] == "http.response.start":
                response_started = True
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != REQUEST_ID_HEADER
                ]
                headers.append((REQUEST_ID_HEADER, request_id.encode("ascii")))
                message = {**message, "headers": headers}
                record = state.get(STATE_ROUTING_RECORD)
                if isinstance(record, FinalizableRecord):
                    log_fields = record.finalize((self.clock.monotonic() - t0) * 1000.0)
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_context)
        except _BodyTooLargeError:
            self._log_rejected("body_exceeds_limit", declared)
            if not response_started:
                # A streamed body is read only after authentication, so an authenticated caller
                # gets its one routing record here (research R21, Phase 7 finding C1).
                client = state.get(STATE_CLIENT)
                if isinstance(client, ClientContext):
                    state[STATE_ROUTING_RECORD] = RoutingRecord.minimal(
                        request_id, client.client_id, ExecutionStatus.INVALID_REQUEST
                    )
                else:
                    state.pop(STATE_ROUTING_RECORD, None)
                await self._send_payload_too_large(send_with_context, request_id)
        except Exception as exc:
            # Unexpected errors end here, inside the request context (research R20, finding H1):
            # only the exception class is logged, never its message or traceback.
            log_event(
                logger,
                "request_failed",
                logging.ERROR,
                error_class=type(exc).__name__,
                response_started=response_started,
            )
            if not response_started:
                client = state.get(STATE_CLIENT)
                if isinstance(client, ClientContext):
                    state[STATE_ROUTING_RECORD] = RoutingRecord.minimal(
                        request_id,
                        client.client_id,
                        ExecutionStatus.INTERNAL_ERROR,
                        str(state.get(STATE_REQUESTED_MODEL, "")),
                    )
                else:
                    state.pop(STATE_ROUTING_RECORD, None)
                await self._send_error(
                    send_with_context,
                    500,
                    ErrorResponse.build(
                        "internal_error", "An internal error occurred.", request_id
                    ),
                )

        if log_fields is not None:
            log_event(logger, "routing_decision", **log_fields)

    def _log_rejected(self, reason: str, declared_length: int | None) -> None:
        log_event(
            logger,
            "request_rejected",
            logging.WARNING,
            reason=reason,
            status=413,
            declared_length=declared_length,
            max_request_bytes=self.max_request_bytes,
        )

    @classmethod
    async def _send_payload_too_large(cls, send: Send, request_id: str) -> None:
        envelope = ErrorResponse.build(
            "payload_too_large",
            "Request body exceeds the maximum allowed size.",
            request_id,
        )
        await cls._send_error(send, 413, envelope)

    @staticmethod
    async def _send_error(send: Send, status: int, envelope: ErrorResponse) -> None:
        body = envelope.model_dump_json().encode("utf-8")
        request_id = envelope.error.request_id
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (REQUEST_ID_HEADER, request_id.encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
