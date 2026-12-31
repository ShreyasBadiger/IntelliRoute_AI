"""SC-009 routing-overhead benchmark (T076; research R20).

Run explicitly with `uv run pytest -m perf -s`. The p95 <= 50 ms assertion applies only when
`IR_BENCH_REFERENCE=1` declares reference hardware; integrity checks always apply.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import socket
import statistics
import subprocess
import sys
import threading
import time
from typing import Any

import httpx
import pytest

from tests.support.eval_dataset import FIXTURES, EvalEntry, load_dataset

MODELS_BENCH = FIXTURES / "models.bench.yaml"
CLIENTS_BENCH = FIXTURES / "clients.bench.yaml"
BENCH_KEYS = (
    "irtest_bench_policy_a_0000000000",
    "irtest_bench_policy_b_0000000000",
    "irtest_bench_policy_c_0000000000",
    "irtest_bench_policy_d_0000000000",
)

RUNS = 3
CONCURRENCY = 50
WARMUP_REQUESTS = 500
MEASURED_REQUESTS = 10_000
QUEUE_CAPACITY = 50_000


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _entry_to_payload(entry: EvalEntry) -> dict[str, Any]:
    raw = entry.raw
    messages = [dict(m) for m in raw["messages"]]
    images = raw.get("images") or []
    if images:
        parts: list[dict[str, Any]] = []
        last = messages[-1]
        content = last.get("content")
        if isinstance(content, str):
            parts.append({"type": "text", "text": content})
        elif isinstance(content, list):
            parts.extend(content)
        for img in images:
            url = img if isinstance(img, str) else "https://example.invalid/bench.png"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        messages[-1] = {**last, "content": parts}
    payload: dict[str, Any] = {"model": "auto", "messages": messages}
    for key in ("response_format", "tools"):
        if key in raw and raw[key] is not None:
            payload[key] = raw[key]
    return payload


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def _start_reader(stream: Any, records: list[dict[str, Any]], dropped: list[dict[str, Any]]) -> Any:
    lock = threading.Lock()

    def read() -> None:
        for line in stream:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("event") == "routing_decision":
                with lock:
                    records.append(event)
            elif event.get("event") == "log_records_dropped":
                with lock:
                    dropped.append(event)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    return thread, lock


async def _wait_for_health(base_url: str, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    async with httpx.AsyncClient(base_url=base_url) as client:
        while time.monotonic() < deadline:
            try:
                resp = await client.get("/health")
                if resp.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
    raise RuntimeError("Gateway subprocess did not become healthy in time.")


async def _send_batch(
    base_url: str,
    payloads: list[dict[str, Any]],
    total: int,
    start_index: int,
) -> list[float]:
    latencies_ms: list[float] = []
    counter = start_index
    lock = asyncio.Lock()

    async def worker(client: httpx.AsyncClient) -> None:
        nonlocal counter
        while True:
            async with lock:
                if counter >= start_index + total:
                    return
                idx = counter
                counter += 1
            payload = payloads[idx % len(payloads)]
            key = BENCH_KEYS[idx % len(BENCH_KEYS)]
            t0 = time.monotonic()
            resp = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
            assert resp.status_code == 200, f"Unexpected status {resp.status_code}: {resp.text}"
            latencies_ms.append((time.monotonic() - t0) * 1000.0)

    limits = httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=CONCURRENCY)
    async with httpx.AsyncClient(base_url=base_url, limits=limits, timeout=30.0) as client:
        await asyncio.gather(*(worker(client) for _ in range(CONCURRENCY)))
    return latencies_ms


async def _run_once(payloads: list[dict[str, Any]], max_images: int) -> tuple[float, float, float]:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "INTELLIROUTE_MODELS_FILE": str(MODELS_BENCH),
            "INTELLIROUTE_CLIENTS_FILE": str(CLIENTS_BENCH),
            "INTELLIROUTE_HOST": "127.0.0.1",
            "INTELLIROUTE_PORT": str(port),
            "INTELLIROUTE_LOG_LEVEL": "INFO",
            "INTELLIROUTE_LOG_QUEUE_CAPACITY": str(QUEUE_CAPACITY),
            "INTELLIROUTE_MAX_IMAGES": str(max_images),
        }
    )
    records: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    proc = subprocess.Popen(
        [sys.executable, "-m", "intelliroute"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    reader_thread, rec_lock = _start_reader(proc.stderr, records, dropped)
    try:
        await _wait_for_health(base_url)
        await _send_batch(base_url, payloads, WARMUP_REQUESTS, 0)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            with rec_lock:
                if len(records) >= WARMUP_REQUESTS:
                    break
            await asyncio.sleep(0.02)
        with rec_lock:
            assert len(records) == WARMUP_REQUESTS, (
                f"Expected {WARMUP_REQUESTS} warmup records, got {len(records)}"
            )
        client_ms = await _send_batch(base_url, payloads, MEASURED_REQUESTS, WARMUP_REQUESTS)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        reader_thread.join(timeout=5)

    assert dropped == [], f"Log records were dropped: {dropped}"
    expected_total = WARMUP_REQUESTS + MEASURED_REQUESTS
    assert len(records) == expected_total, f"Expected {expected_total} records, got {len(records)}"
    overheads = [float(r["overhead_ms"]) for r in records[WARMUP_REQUESTS:]]
    p50 = _percentile(overheads, 50)
    p95 = _percentile(overheads, 95)
    p99 = _percentile(overheads, 99)
    print(
        f"  overhead_ms p50={p50:.2f} p95={p95:.2f} p99={p99:.2f} "
        f"(client_p95={_percentile(client_ms, 95):.2f} ms)"
    )
    return p50, p95, p99


@pytest.mark.perf
async def test_sc009_routing_overhead_benchmark() -> None:
    _, entries = load_dataset()
    payloads = [_entry_to_payload(e) for e in entries]
    max_images = max((len(e.raw.get("images") or []) for e in entries), default=0)
    print(
        f"\nSC-009 benchmark: os={platform.platform()} python={platform.python_version()} "
        f"cpu={os.cpu_count()} entries={len(payloads)} max_images={max_images}"
    )
    p95_runs: list[float] = []
    for run in range(1, RUNS + 1):
        print(f"Run {run}/{RUNS}:")
        _, p95, _ = await _run_once(payloads, max_images)
        p95_runs.append(p95)
    median_p95 = statistics.median(p95_runs)
    print(f"Median p95 overhead_ms: {median_p95:.2f}")
    if os.environ.get("IR_BENCH_REFERENCE") == "1":
        assert median_p95 <= 50.0, f"Median p95 overhead {median_p95:.2f} ms exceeds 50 ms"
