"""Suite-wide safety fixtures (research R18; spec SC-010, NFR-010).

Every test runs with outbound network access blocked (loopback stays allowed) and with provider
credentials and ``INTELLIROUTE_*`` settings removed from the environment.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from asyncio import proactor_events, selector_events
from collections.abc import Iterator
from typing import Any

import pytest

PROVIDER_CREDENTIAL_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")
SETTINGS_PREFIX = "INTELLIROUTE_"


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
