"""Manual free-tier provider smoke check (T087; spec NFR-010, research R18, R24).

NOT a test: lives outside `tests/`, is never collected by pytest, and refuses to run in CI or
without `--confirm-live`. Sends at most 5 synthetic requests, one at a time, only to `billing: free`
non-mock models through a client limited to `free_only_policies`.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import queue as std_queue
import secrets
import tempfile
import threading
import time
from collections.abc import Sequence
from logging.handlers import QueueListener
from pathlib import Path
from typing import Any

import httpx
import yaml

from intelliroute.api.app import create_app
from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.types import BillingTier, Provider
from intelliroute.infrastructure.config.loader import load_configuration
from intelliroute.infrastructure.config.settings import Settings

DEFAULT_MODELS_FILE = Path("config/models.free.yaml")
DEFAULT_ROUTING_FILE = Path("config/routing.yaml")
DEFAULT_MAX_REQUESTS = 3
MAX_REQUESTS_CAP = 5
DEFAULT_DELAY_S = 2.0
MIN_DELAY_S = 1.0
SYNTHETIC_PROMPT = "Reply with the single word: pong."
MAX_TOKENS = 16


class RecordCapture(logging.Handler):
    """In-memory handler collecting parsed `routing_decision` JSON records by request id."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._records: dict[str, dict[str, Any]] = {}

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload = json.loads(self.format(record))
        except (TypeError, ValueError):
            return
        if not isinstance(payload, dict) or payload.get("event") != "routing_decision":
            return
        req_id = payload.get("request_id")
        if isinstance(req_id, str):
            with self._lock:
                self._records[req_id] = payload

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._records.get(request_id)


def _flush_listener(listener: QueueListener) -> None:
    log_queue = listener.queue
    if not isinstance(log_queue, std_queue.Queue):
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if log_queue.empty():
            return
        time.sleep(0.01)


async def send_request(
    client: httpx.AsyncClient,
    model_id: str,
    api_key: str,
    capture: RecordCapture,
    listener: QueueListener,
) -> tuple[httpx.Response, dict[str, Any] | None]:
    response = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model_id,
            "messages": [{"role": "user", "content": SYNTHETIC_PROMPT}],
            "max_tokens": MAX_TOKENS,
        },
    )
    _flush_listener(listener)
    req_id = response.headers.get("x-intelliroute-request-id", "")
    return response, capture.get(req_id)


def _read_free_only_policies(models_file: Path) -> list[str]:
    raw = yaml.safe_load(models_file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []
    policies = raw.get("free_only_policies")
    if not isinstance(policies, list):
        return []
    return [str(p) for p in policies if isinstance(p, str)]


def _write_temp_clients(directory: Path, key_sha256: str, policies: Sequence[str]) -> Path:
    clients_path = directory / "clients.live.yaml"
    data = {
        "version": 1,
        "clients": [
            {
                "client_id": "live-smoke",
                "key_sha256": key_sha256,
                "enabled": True,
                "policies": list(policies),
            }
        ],
    }
    clients_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return clients_path


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Manual free-tier smoke check for IntelliRoute AI."
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Required to send real requests to free-tier providers.",
    )
    parser.add_argument("--models-file", type=Path, default=DEFAULT_MODELS_FILE)
    parser.add_argument("--routing-file", type=Path, default=DEFAULT_ROUTING_FILE)
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--delay-s", type=float, default=DEFAULT_DELAY_S)
    return parser.parse_args(list(argv) if argv is not None else None)


def _report_line(
    model: ModelDefinition,
    response: httpx.Response,
    record: dict[str, Any] | None,
    client_ms: float,
) -> str:
    is_json = response.headers.get("content-type", "").startswith("application/json")
    body = response.json() if is_json else {}
    req_id = response.headers.get("x-intelliroute-request-id", "")
    ext = body.get("intelliroute") if isinstance(body, dict) else None
    err = body.get("error") if isinstance(body, dict) else None
    status_label = "ok" if response.status_code == 200 else str((err or {}).get("code", "error"))
    attempts = (ext or {}).get("attempts") or (record or {}).get("attempts") or 0
    gateway_ms = (ext or {}).get("latency_ms", "-")
    prov_exec = (record or {}).get("provider_execution_status", "-")
    prov_code = (record or {}).get("provider_status_code", "-")
    return (
        f"{model.model_id} provider={model.provider.value} http={response.status_code} "
        f"status={status_label} attempts={attempts} provider_status={prov_exec} "
        f"provider_code={prov_code} client_ms={client_ms:.1f} gateway_ms={gateway_ms} "
        f"request_id={req_id}"
    )


async def _run_checks(
    settings: Settings,
    eligible: Sequence[ModelDefinition],
    api_key: str,
    delay_s: float,
) -> int:
    capture = RecordCapture()
    app = create_app(settings, log_handler=capture)
    rate_limited: set[Provider] = set()
    all_ok = True

    async with app.router.lifespan_context(app):
        listener: QueueListener = app.state.log_listener
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://live-smoke.local"
        ) as http:
            for index, model in enumerate(eligible):
                if model.provider in rate_limited:
                    print(
                        f"{model.model_id} skipped (provider {model.provider.value} returned 429)"
                    )
                    continue
                if index > 0:
                    await asyncio.sleep(delay_s)
                t0 = time.monotonic()
                try:
                    response, record = await send_request(
                        http, model.model_id, api_key, capture, listener
                    )
                except Exception as exc:
                    print(f"{model.model_id} failed ({type(exc).__name__})")
                    all_ok = False
                    continue
                client_ms = (time.monotonic() - t0) * 1000.0
                print(_report_line(model, response, record, client_ms))

                if response.status_code == 200:
                    body = response.json()
                    selected = body.get("model")
                    if selected != model.model_id:
                        print(f"ABORT: selected model '{selected}' != requested '{model.model_id}'")
                        return 1
                else:
                    all_ok = False
                    if (
                        response.status_code == 502
                        and record is not None
                        and record.get("provider_status_code") == 429
                    ):
                        rate_limited.add(model.provider)

    return 0 if all_ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if not (1 <= args.max_requests <= MAX_REQUESTS_CAP):
        print(f"Refused: --max-requests must be between 1 and {MAX_REQUESTS_CAP}.")
        return 2
    if args.delay_s < MIN_DELAY_S:
        print(f"Refused: --delay-s must be at least {MIN_DELAY_S}.")
        return 2
    if os.environ.get("CI"):
        print("Refused: live_smoke.py never runs when CI is set.")
        return 2
    if not args.confirm_live:
        print(
            "Dry run: pass --confirm-live to send at most "
            f"{args.max_requests} synthetic requests to free-tier models in {args.models_file}."
        )
        return 2

    free_policies = _read_free_only_policies(args.models_file)
    if not free_policies:
        print(f"Refused: {args.models_file} declares no free_only_policies.")
        return 2

    api_key = "ir_live_" + secrets.token_urlsafe(32)
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()

    with tempfile.TemporaryDirectory() as tmp:
        clients_file = _write_temp_clients(Path(tmp), key_hash, free_policies)
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            models_file=args.models_file,
            routing_file=args.routing_file,
            clients_file=clients_file,
        )
        try:
            loaded = load_configuration(settings)
        except Exception as exc:
            print(f"Configuration failed ({type(exc).__name__}).")
            return 2

        eligible: list[ModelDefinition] = []
        for model in sorted(loaded.registry.models, key=lambda m: m.model_id):
            if model.provider is Provider.MOCK or model.billing is not BillingTier.FREE:
                continue
            env_name = model.execution.api_key_env or ""
            status = "set" if env_name and os.environ.get(env_name) else "missing"
            print(f"credential {model.model_id} {env_name}: {status}")
            if model.available:
                eligible.append(model)
            else:
                print(f"{model.model_id} skipped (credentials missing: {env_name})")

        if not eligible:
            print("No available free, non-mock models to check.")
            return 2

        selected = eligible[: args.max_requests]
        return asyncio.run(_run_checks(settings, selected, api_key, args.delay_s))


if __name__ == "__main__":
    raise SystemExit(main())
