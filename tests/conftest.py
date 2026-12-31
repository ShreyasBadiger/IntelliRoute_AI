"""Suite-wide fixtures (research R18; spec SC-010, NFR-010; tasks.md T006, T019, T029).

Every test runs with outbound network access blocked (loopback stays allowed) and with provider
credentials and ``INTELLIROUTE_*`` settings removed from the environment. App tests build the
gateway from test fixtures with `app_factory` and talk to it in-process through `client`.
"""

from __future__ import annotations

import os

# Keep LiteLLM offline in every test process: without these, importing litellm starts a background
# fetch of its remote model-cost map, and other self-initiated fetches stay possible (research R18).
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_OFFLINE_MODE", "true")

import ipaddress  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
from asyncio import proactor_events, selector_events  # noqa: E402
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator  # noqa: E402
from contextlib import AsyncExitStack  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from intelliroute.api.app import create_app  # noqa: E402
from intelliroute.infrastructure.config.settings import Settings  # noqa: E402
from intelliroute.infrastructure.logging import JsonFormatter  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PROVIDER_CREDENTIAL_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
)
SETTINGS_PREFIX = "INTELLIROUTE_"

# TEST-ONLY API keys (spec FR-002.5; T019). Random strings of at least 22 characters whose SHA-256
# hashes are in tests/fixtures/clients.test.yaml. They authenticate only against test apps built
# from test fixtures, never against a live deployment, and grant no access to real providers.
TEST_API_KEYS: dict[str, str] = {
    "client-general": "irtest_kF_1VrfKcP-YdFyN8VWZ499w-byRc-75",
    "client-internal": "irtest_I4dLn7g_9w2lWcS0JcJpdq-e11zzij4k",
    "client-sensitive": "irtest_c_bp1e0BFftjkIIAYLuRv846MiSrbG7v",
    "client-text-only": "irtest_9b91ud1esyemPgiCLP8lGA6lQ01CzlbS",
    "client-disabled": "irtest_kZMTbAaqLlZInAQZAKELosl330CHpB3R",
    "client-unassigned": "irtest_tBUpND92cofVHjnaPhNLOtMm2wqvOnHY",
    "client-free-dev": "irtest_qF3nb__6nUlPB-8CusnzKVVPJzlgqTza",
}


class NetworkAccessBlockedError(RuntimeError):
    """Raised when a test tries to open a connection to a non-loopback address."""


def is_loopback_address(address: Any) -> bool:
    """Return True for loopback TCP/UDP addresses and for non-IP (for example AF_UNIX) addresses."""
    if not isinstance(address, tuple):
        return True
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if not isinstance(host, str):
        return False
    if host.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_loopback
    return ip.is_loopback


def _blocked(address: Any) -> NetworkAccessBlockedError:
    return NetworkAccessBlockedError(
        f"Outbound network access is blocked in tests (attempted {address!r}); "
        "only loopback connections are allowed."
    )


@pytest.fixture(autouse=True)
def _network_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Block non-loopback connections for the duration of each test."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if not is_loopback_address(address):
            raise _blocked(address)
        real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if not is_loopback_address(address):
            raise _blocked(address)
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)

    # asyncio's proactor loop (the Windows default) connects via ConnectEx without calling
    # socket.connect, so its sock_connect is guarded as well.
    loop_classes: list[type[Any]] = [
        selector_events.BaseSelectorEventLoop,
        proactor_events.BaseProactorEventLoop,
    ]
    for loop_cls in loop_classes:
        real_sock_connect = loop_cls.sock_connect

        async def guarded_sock_connect(
            self: Any, sock: socket.socket, address: Any, _real: Any = real_sock_connect
        ) -> None:
            if not is_loopback_address(address):
                raise _blocked(address)
            await _real(self, sock, address)

        monkeypatch.setattr(loop_cls, "sock_connect", guarded_sock_connect)

    yield


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove provider credentials and every INTELLIROUTE_* setting from the environment."""
    for name in PROVIDER_CREDENTIAL_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in list(os.environ):
        if name.upper().startswith(SETTINGS_PREFIX):
            monkeypatch.delenv(name, raising=False)


# --- App and log fixtures (T029) ----------------------------------------------------------------


class LogCapture(logging.Handler):
    """Collects the gateway's JSON log lines, as written by the logging listener thread."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self._lock = threading.Lock()
        self._lines: list[str] = []
        self.apps: list[FastAPI] = []

    def emit(self, record: logging.LogRecord) -> None:
        line = self.format(record)
        with self._lock:
            self._lines.append(line)

    def flush_apps(self) -> None:
        """Wait until every running app's listener has written all queued records."""
        for app in self.apps:
            listener = getattr(app.state, "log_listener", None)
            if listener is not None and listener._thread is not None:
                listener.queue.join()

    @property
    def lines(self) -> list[str]:
        self.flush_apps()
        with self._lock:
            return list(self._lines)

    @property
    def events(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.lines]

    def find(self, event: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("event") == event]


AppFactory = Callable[..., Awaitable[FastAPI]]


@pytest.fixture
def log_capture() -> LogCapture:
    return LogCapture()


@pytest.fixture
async def app_factory(log_capture: LogCapture) -> AsyncIterator[AppFactory]:
    """Build an app from fixture files (plus `Settings` overrides) and run its lifespan."""
    async with AsyncExitStack() as stack:

        async def factory(
            models: str | Path = "models.test.yaml",
            routing: str | Path = "routing.test.yaml",
            clients: str | Path = "clients.test.yaml",
            **overrides: Any,
        ) -> FastAPI:
            settings = Settings(  # type: ignore[call-arg]
                _env_file=None,
                models_file=FIXTURES / models,
                routing_file=FIXTURES / routing,
                clients_file=FIXTURES / clients,
                **overrides,
            )
            app = create_app(settings, log_handler=log_capture)
            await stack.enter_async_context(app.router.lifespan_context(app))
            log_capture.apps.append(app)
            return app

        yield factory


@pytest.fixture
async def client(app_factory: AppFactory) -> AsyncIterator[httpx.AsyncClient]:
    """An in-process client for an app built from the default test fixtures."""
    app = await app_factory()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http
