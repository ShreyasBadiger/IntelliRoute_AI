"""Proves the suite-wide network guard and environment isolation from tests/conftest.py (T006).

Covers spec SC-010 and NFR-010: no test can reach a real provider, and no real credential or
``INTELLIROUTE_*`` setting leaks into a test.
"""

from __future__ import annotations

import asyncio
import os
import socket

import pytest

PUBLIC_ADDRESS = ("8.8.8.8", 53)

# Set while the module is imported during collection, i.e. before any fixture runs. The autouse
# environment fixture must remove them before each test body starts.
os.environ["INTELLIROUTE_GUARD_PROBE"] = "probe"
os.environ["OPENAI_API_KEY"] = "dummy-value-not-a-real-key"
os.environ["GROQ_API_KEY"] = "dummy-value-not-a-real-key"


def test_connect_to_public_ip_is_blocked() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="network access is blocked"),
    ):
        sock.connect(PUBLIC_ADDRESS)


def test_connect_ex_to_public_ip_is_blocked() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="network access is blocked"),
    ):
        sock.connect_ex(PUBLIC_ADDRESS)


def test_create_connection_to_public_ip_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="network access is blocked"):
        socket.create_connection(PUBLIC_ADDRESS, timeout=1)


def test_connect_to_hostname_is_blocked_before_dns() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="network access is blocked"),
    ):
        sock.connect(("api.openai.com", 443))


def test_loopback_connection_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=2) as client:
            conn, _ = server.accept()
            with conn:
                client.sendall(b"ping")
                assert conn.recv(4) == b"ping"


async def test_async_connection_to_public_ip_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="network access is blocked"):
        await asyncio.open_connection(*PUBLIC_ADDRESS)


async def test_async_loopback_connection_is_allowed() -> None:
    async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(await reader.readexactly(4))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(echo, "127.0.0.1", 0)
    host, port = server.sockets[0].getsockname()[:2]
    async with server:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(b"ping")
        await writer.drain()
        assert await reader.readexactly(4) == b"ping"
        writer.close()
        await writer.wait_closed()


def test_credentials_and_settings_are_removed_from_environment() -> None:
    assert "OPENAI_API_KEY" not in os.environ
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert "GEMINI_API_KEY" not in os.environ
    assert "GROQ_API_KEY" not in os.environ
    assert "OPENROUTER_API_KEY" not in os.environ
    assert not [name for name in os.environ if name.upper().startswith("INTELLIROUTE_")]
