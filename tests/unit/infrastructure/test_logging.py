"""Structured, non-blocking logging (T018; research R14)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
from collections.abc import Iterator
from logging.handlers import QueueHandler

import pytest

from intelliroute.infrastructure.logging import (
    JsonFormatter,
    client_id_var,
    configure_logging,
    log_event,
    request_id_var,
    stop_logging,
)


class RecordingHandler(logging.Handler):
    """Records each formatted line and the thread that wrote it."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.lines: list[str] = []
        self.thread_ids: list[int] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))
        self.thread_ids.append(threading.get_ident())

    def events(self) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.lines]


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


def test_each_record_is_one_json_object_with_extra_fields() -> None:
    stream = io.StringIO()
    output = logging.StreamHandler(stream)
    listener = configure_logging("INFO", queue_capacity=100, handler=output)
    listener.start()
    log_event(logging.getLogger("intelliroute.test"), "config_loaded", models_total=3, ok=True)
    logging.getLogger("intelliroute.test").warning("plain message")
    stop_logging(listener)

    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    first, second = (json.loads(line) for line in lines)
    assert first["event"] == "config_loaded"
    assert first["level"] == "INFO"
    assert first["logger"] == "intelliroute.test"
    assert first["models_total"] == 3
    assert first["ok"] is True
    assert "timestamp" in first
    assert second["event"] == "plain message"


def test_request_context_is_present_inside_and_absent_outside() -> None:
    recorder = RecordingHandler()
    listener = configure_logging("INFO", queue_capacity=100, handler=recorder)
    listener.start()
    logger = logging.getLogger("intelliroute.test")
    request_token = request_id_var.set("req_TEST")
    client_token = client_id_var.set("client-a")
    try:
        log_event(logger, "inside")
    finally:
        request_id_var.reset(request_token)
        client_id_var.reset(client_token)
    log_event(logger, "outside")
    stop_logging(listener)

    inside, outside = recorder.events()
    assert inside["request_id"] == "req_TEST"
    assert inside["client_id"] == "client-a"
    assert "request_id" not in outside
    assert "client_id" not in outside


def test_root_logger_has_exactly_one_queue_handler() -> None:
    listener = configure_logging("INFO", queue_capacity=10, handler=RecordingHandler())
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0], QueueHandler)
    stop_logging(listener)


async def test_logging_from_a_coroutine_writes_on_the_listener_thread() -> None:
    recorder = RecordingHandler()
    listener = configure_logging("INFO", queue_capacity=100, handler=recorder)
    listener.start()
    loop_thread = threading.get_ident()

    async def work() -> None:
        log_event(logging.getLogger("intelliroute.test"), "from_coroutine")

    await asyncio.gather(work(), work())
    stop_logging(listener)

    assert len(recorder.thread_ids) == 2
    assert loop_thread not in recorder.thread_ids


def test_stopping_the_listener_flushes_every_queued_record() -> None:
    recorder = RecordingHandler()
    listener = configure_logging("INFO", queue_capacity=1000, handler=recorder)
    listener.start()
    logger = logging.getLogger("intelliroute.test")
    for i in range(200):
        log_event(logger, "burst", index=i)
    stop_logging(listener)
    assert [e["index"] for e in recorder.events()] == list(range(200))


def test_full_queue_drops_without_blocking_and_reports_the_count() -> None:
    recorder = RecordingHandler()
    listener = configure_logging("INFO", queue_capacity=2, handler=recorder)
    logger = logging.getLogger("intelliroute.test")

    log_event(logger, "first")
    log_event(logger, "second")
    done = threading.Event()

    def third() -> None:
        log_event(logger, "third")
        done.set()

    worker = threading.Thread(target=third)
    worker.start()
    assert done.wait(timeout=1.0), "logging blocked on a full queue"
    worker.join()
    assert listener.dropped_records == 1

    listener.start()
    stop_logging(listener)

    events = recorder.events()
    assert [e["event"] for e in events if e["event"] != "log_records_dropped"] == [
        "first",
        "second",
    ]
    reports = [e for e in events if e["event"] == "log_records_dropped"]
    assert len(reports) == 1
    assert reports[0]["count"] == 1
    assert reports[0]["level"] == "WARNING"


def test_stop_logging_restores_previous_root_handlers() -> None:
    root = logging.getLogger()
    sentinel = logging.NullHandler()
    root.addHandler(sentinel)
    before = list(root.handlers)
    listener = configure_logging("INFO", queue_capacity=10, handler=RecordingHandler())
    listener.start()
    stop_logging(listener)
    assert root.handlers == before
