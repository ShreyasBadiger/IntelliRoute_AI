"""Structured, non-blocking JSON logging (research R14).

Records are stamped with the request context in the calling thread, put on a bounded queue without
ever blocking, and written by a `QueueListener` thread. When the queue is full, records are dropped
and counted, and a `log_records_dropped` event reports the count.
"""

from __future__ import annotations

import contextvars
import json
import logging
import queue
import sys
import threading
import time
from datetime import UTC, datetime
from logging.handlers import QueueHandler, QueueListener
from typing import Any

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "intelliroute_request_id", default=None
)
client_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "intelliroute_client_id", default=None
)

DROP_REPORT_INTERVAL_S = 60.0
DROP_REPORT_LOGGER = "intelliroute.logging"
# Uvicorn's own loggers are routed into this pipeline; its per-request access log is disabled
# (spec FR-007.5, research R14).
SERVER_LOGGERS = ("uvicorn", "uvicorn.error")
ACCESS_LOGGER = "uvicorn.access"

LoggerState = tuple[list[logging.Handler], bool, bool]

_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("x", logging.INFO, "x", 0, "x", None, None))) | {
    "message",
    "asctime",
    "event_fields",
}


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: Any) -> None:
    """Log one structured event; `fields` become top-level JSON keys."""
    logger.log(level, event, extra={"event_fields": fields})


class JsonFormatter(logging.Formatter):
    """Formats each record as exactly one JSON object on one line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for key in ("request_id", "client_id"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and key not in payload:
                payload[key] = value
        fields = getattr(record, "event_fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                payload.setdefault(key, value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        elif record.exc_text:
            payload["exception"] = record.exc_text
        return json.dumps(payload, default=str, ensure_ascii=False)


class RequestContextFilter(logging.Filter):
    """Stamps the current request id and client id onto each record in the calling thread."""

    def filter(self, record: logging.LogRecord) -> bool:
        request_id = request_id_var.get()
        client_id = client_id_var.get()
        if request_id is not None:
            record.request_id = request_id
        if client_id is not None:
            record.client_id = client_id
        return True


class NonBlockingQueueHandler(QueueHandler):
    """A `QueueHandler` that never blocks: when the queue is full, the record is dropped."""

    def __init__(self, log_queue: queue.Queue[logging.LogRecord]) -> None:
        super().__init__(log_queue)
        self._lock = threading.Lock()
        self._dropped_total = 0
        self._dropped_unreported = 0

    @property
    def dropped_records(self) -> int:
        with self._lock:
            return self._dropped_total

    def take_unreported_drops(self) -> int:
        with self._lock:
            count, self._dropped_unreported = self._dropped_unreported, 0
            return count

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        prepared = logging.makeLogRecord(record.__dict__)
        prepared.msg = record.getMessage()
        prepared.args = None
        if record.exc_info:
            prepared.exc_text = logging.Formatter().formatException(record.exc_info)
        prepared.exc_info = None
        return prepared

    def enqueue(self, record: logging.LogRecord) -> None:
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            with self._lock:
                self._dropped_total += 1
                self._dropped_unreported += 1


class DropReportingQueueListener(QueueListener):
    """Writes queued records and reports dropped records (at most once per interval)."""

    def __init__(
        self,
        log_queue: queue.Queue[logging.LogRecord],
        source: NonBlockingQueueHandler,
        handler: logging.Handler,
        previous_root_handlers: list[logging.Handler],
        previous_root_level: int,
    ) -> None:
        super().__init__(log_queue, handler, respect_handler_level=False)
        self.source = source
        self.previous_root_handlers = previous_root_handlers
        self.previous_root_level = previous_root_level
        self.previous_server_loggers: dict[str, LoggerState] = {}
        self._last_report: float | None = None

    @property
    def dropped_records(self) -> int:
        return self.source.dropped_records

    def handle(self, record: logging.LogRecord) -> None:
        super().handle(record)
        self._maybe_report(force=False)

    def stop(self) -> None:
        super().stop()
        self._maybe_report(force=True)

    def _maybe_report(self, force: bool) -> None:
        now = time.monotonic()
        if (
            not force
            and self._last_report is not None
            and now - self._last_report < DROP_REPORT_INTERVAL_S
        ):
            return
        count = self.source.take_unreported_drops()
        if count == 0:
            return
        self._last_report = now
        report = logging.LogRecord(
            DROP_REPORT_LOGGER, logging.WARNING, __file__, 0, "log_records_dropped", None, None
        )
        report.event_fields = {"count": count}
        super().handle(report)


def configure_logging(
    level: str | int, queue_capacity: int, handler: logging.Handler | None = None
) -> DropReportingQueueListener:
    """Install a single non-blocking root handler and return the (unstarted) listener.

    `handler` is the real output handler (console by default); the listener thread owns it.
    The caller starts the listener and stops it with `stop_logging`.
    """
    if queue_capacity < 1:
        raise ValueError("queue_capacity must be >= 1")
    log_queue: queue.Queue[logging.LogRecord] = queue.Queue(maxsize=queue_capacity)
    queue_handler = NonBlockingQueueHandler(log_queue)
    queue_handler.addFilter(RequestContextFilter())

    output = handler if handler is not None else logging.StreamHandler(sys.stderr)
    if output.formatter is None:
        output.setFormatter(JsonFormatter())

    root = logging.getLogger()
    listener = DropReportingQueueListener(
        log_queue, queue_handler, output, list(root.handlers), root.level
    )
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(queue_handler)
    root.setLevel(level.upper() if isinstance(level, str) else level)
    listener.previous_server_loggers = _route_server_loggers()
    return listener


def _route_server_loggers() -> dict[str, LoggerState]:
    """Send Uvicorn's loggers through the root queue handler and silence its access log."""
    previous: dict[str, LoggerState] = {}
    for name in (*SERVER_LOGGERS, ACCESS_LOGGER):
        logger = logging.getLogger(name)
        previous[name] = (list(logger.handlers), logger.propagate, logger.disabled)
        logger.handlers.clear()
        if name == ACCESS_LOGGER:
            logger.propagate = False
            logger.disabled = True
        else:
            logger.propagate = True
    return previous


def _restore_server_loggers(previous: dict[str, LoggerState]) -> None:
    for name, (handlers, propagate, disabled) in previous.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.propagate = propagate
        logger.disabled = disabled


def stop_logging(listener: DropReportingQueueListener) -> None:
    """Flush queued records, report remaining drops, and restore the previous root handlers."""
    if listener._thread is not None:
        listener.stop()
    else:
        listener._maybe_report(force=True)
    root = logging.getLogger()
    if listener.source in root.handlers:
        root.removeHandler(listener.source)
    for previous in listener.previous_root_handlers:
        root.addHandler(previous)
    root.setLevel(listener.previous_root_level)
    _restore_server_loggers(listener.previous_server_loggers)
