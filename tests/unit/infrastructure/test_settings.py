"""Settings defaults and validation (T017; data-model.md §3.1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from intelliroute.infrastructure.config.settings import Settings


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"clients_file": Path("clients.yaml")}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_defaults() -> None:
    settings = make_settings()
    assert settings.models_file == Path("config/models.yaml")
    assert settings.routing_file == Path("config/routing.yaml")
    assert settings.default_timeout_s == 30.0
    assert settings.retry_count == 2
    assert settings.retry_backoff_base_s == 0.5
    assert settings.total_deadline_s == 60.0
    assert settings.max_request_bytes == 1_048_576
    assert settings.max_messages == 256
    assert settings.max_images == 0
    assert settings.log_queue_capacity == 10_000
    assert settings.log_level == "INFO"
    assert settings.host == "0.0.0.0"
    assert settings.port == 8000
    assert settings.docs_enabled is True


def test_values_are_read_from_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTELLIROUTE_CLIENTS_FILE", "config/clients.local.yaml")
    monkeypatch.setenv("INTELLIROUTE_RETRY_COUNT", "1")
    monkeypatch.setenv("INTELLIROUTE_MAX_IMAGES", "1")
    monkeypatch.setenv("INTELLIROUTE_DOCS_ENABLED", "false")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.clients_file == Path("config/clients.local.yaml")
    assert settings.retry_count == 1
    assert settings.max_images == 1
    assert settings.docs_enabled is False


@pytest.mark.parametrize("value", [-1, 3])
def test_retry_count_outside_range_is_rejected(value: int) -> None:
    with pytest.raises(ValidationError):
        make_settings(retry_count=value)


@pytest.mark.parametrize(("field", "value"), [("retry_count", 0), ("retry_count", 2)])
def test_retry_count_bounds_are_accepted(field: str, value: int) -> None:
    assert getattr(make_settings(**{field: value}), field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("default_timeout_s", 0),
        ("default_timeout_s", -1),
        ("total_deadline_s", 0),
        ("retry_backoff_base_s", -0.1),
        ("max_request_bytes", 0),
        ("max_messages", 0),
        ("max_images", -1),
        ("log_queue_capacity", 0),
    ],
)
def test_out_of_range_values_are_rejected(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{field: value})


def test_missing_clients_file_raises() -> None:
    with pytest.raises(ValidationError, match="clients_file"):
        Settings(_env_file=None)  # type: ignore[call-arg]
