"""`python -m intelliroute` (T089; spec NFR-013, FR-007.5, research R14). No server is started."""

from __future__ import annotations

import runpy
from typing import Any

import pytest
import uvicorn

from intelliroute import __main__ as entry


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setenv("INTELLIROUTE_CLIENTS_FILE", "tests/fixtures/clients.test.yaml")
    return calls


def test_main_starts_uvicorn_on_the_configured_address_without_access_logs(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INTELLIROUTE_HOST", "127.0.0.1")
    monkeypatch.setenv("INTELLIROUTE_PORT", "8123")
    entry.main()
    ((args, kwargs),) = uvicorn_calls
    assert args == ("intelliroute.main:app",)
    assert kwargs == {
        "host": "127.0.0.1",
        "port": 8123,
        "workers": 1,
        "access_log": False,
        "log_config": None,
    }


def test_defaults_bind_all_interfaces_on_8000(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    entry.main()
    ((_, kwargs),) = uvicorn_calls
    assert (kwargs["host"], kwargs["port"]) == ("0.0.0.0", 8000)


def test_running_the_package_calls_main(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    runpy.run_module("intelliroute", run_name="__main__")
    assert len(uvicorn_calls) == 1


def test_importing_the_entry_point_starts_nothing(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    runpy.run_module("intelliroute.__main__", run_name="not_main")
    assert uvicorn_calls == []
