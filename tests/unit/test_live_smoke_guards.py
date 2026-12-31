"""Offline guard tests for `scripts/live_smoke.py` (T087; spec NFR-010, research R24).

These tests run with the autouse network guard and credential clearing fully active. The script
is loaded only with `importlib` and every execution path stubs `send_request`.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "live_smoke.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("live_smoke_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_importing_script_executes_nothing_and_prints_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = load_script()
    assert callable(module.main)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_without_confirm_live_exits_2_and_makes_no_calls(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    calls: list[str] = []

    async def stub(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args[1]))
        raise AssertionError("send_request must not be called")

    monkeypatch.setattr(module, "send_request", stub)
    code = module.main([])
    assert code == 2
    assert calls == []
    assert "--confirm-live" in capsys.readouterr().out


def test_ci_environment_refuses_even_with_confirm_live(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("GROQ_API_KEY", "dummy-groq-secret-value")
    calls: list[str] = []

    async def stub(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args[1]))
        raise AssertionError("send_request must not be called")

    monkeypatch.setattr(module, "send_request", stub)
    code = module.main(["--confirm-live"])
    assert code == 2
    assert calls == []
    out = capsys.readouterr().out
    assert "CI" in out
    assert "dummy-groq-secret-value" not in out


@pytest.mark.parametrize("extra_args", [["--max-requests", "6"], ["--delay-s", "0.5"]])
def test_invalid_limits_are_rejected(
    monkeypatch: pytest.MonkeyPatch, extra_args: list[str]
) -> None:
    module = load_script()
    assert module.main(["--confirm-live", *extra_args]) == 2


def test_missing_keys_skip_models_and_never_print_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    models = tmp_path / "models.yaml"
    models.write_text(
        "version: 1\n"
        "policies: [free-dev, paid]\n"
        "free_only_policies: [free-dev]\n"
        "models:\n"
        "  - id: free-groq\n"
        "    provider: groq\n"
        "    provider_model: groq/llama-3.1-8b-instant\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '0', output_per_mtok: '0' }\n"
        "    billing: free\n"
        "    priorities: { simple: 10 }\n"
        "    allowed_policies: [free-dev]\n"
        "    api_key_env: GROQ_API_KEY\n"
        "  - id: paid-openai\n"
        "    provider: openai\n"
        "    provider_model: openai/gpt-4o-mini\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '1', output_per_mtok: '1' }\n"
        "    billing: paid\n"
        "    priorities: { simple: 20 }\n"
        "    allowed_policies: [paid]\n"
        "    api_key_env: OPENAI_API_KEY\n"
        "  - id: mock-free\n"
        "    provider: mock\n"
        "    provider_model: mock/free\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '0', output_per_mtok: '0' }\n"
        "    priorities: { simple: 1 }\n"
        "    allowed_policies: [free-dev]\n"
        "    mock: { behavior: echo }\n",
        encoding="utf-8",
    )
    calls: list[str] = []

    async def stub(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args[1]))
        raise AssertionError("should not call when all free non-mock keys are missing")

    monkeypatch.setattr(module, "send_request", stub)
    code = module.main(["--confirm-live", "--models-file", str(models)])
    assert code == 2
    assert calls == []
    out = capsys.readouterr().out
    assert "skipped (credentials missing: GROQ_API_KEY)" in out
    assert "paid-openai" not in out


def test_stubbed_run_caps_requests_and_skips_provider_after_429(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load_script()
    secret = "dummy-groq-secret-do-not-print-9911"
    monkeypatch.setenv("GROQ_API_KEY", secret)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-secret-8822")
    models = tmp_path / "models.yaml"
    models.write_text(
        "version: 1\n"
        "policies: [free-dev, paid]\n"
        "free_only_policies: [free-dev]\n"
        "models:\n"
        "  - id: groq-1\n"
        "    provider: groq\n"
        "    provider_model: groq/model-1\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '0', output_per_mtok: '0' }\n"
        "    billing: free\n"
        "    priorities: { simple: 10 }\n"
        "    allowed_policies: [free-dev]\n"
        "    api_key_env: GROQ_API_KEY\n"
        "  - id: groq-2\n"
        "    provider: groq\n"
        "    provider_model: groq/model-2\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '0', output_per_mtok: '0' }\n"
        "    billing: free\n"
        "    priorities: { simple: 10 }\n"
        "    allowed_policies: [free-dev]\n"
        "    api_key_env: GROQ_API_KEY\n"
        "  - id: gemini-1\n"
        "    provider: gemini\n"
        "    provider_model: gemini/model-1\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '0', output_per_mtok: '0' }\n"
        "    billing: free\n"
        "    priorities: { simple: 10 }\n"
        "    allowed_policies: [free-dev]\n"
        "    api_key_env: GEMINI_API_KEY\n"
        "  - id: paid-1\n"
        "    provider: openai\n"
        "    provider_model: openai/gpt-4o-mini\n"
        "    capabilities: [chat]\n"
        "    context_window: 8192\n"
        "    pricing: { input_per_mtok: '1', output_per_mtok: '1' }\n"
        "    billing: paid\n"
        "    priorities: { simple: 10 }\n"
        "    allowed_policies: [paid]\n"
        "    api_key_env: OPENAI_API_KEY\n",
        encoding="utf-8",
    )

    calls: list[str] = []

    async def fake_send(
        http: httpx.AsyncClient, model_id: str, api_key: str, capture: Any, listener: Any
    ) -> tuple[httpx.Response, dict[str, Any] | None]:
        calls.append(model_id)
        if model_id == "groq-1":
            resp = httpx.Response(
                502,
                json={"error": {"code": "provider_error", "message": "failed", "request_id": "r1"}},
                headers={"x-intelliroute-request-id": "r1"},
            )
            rec = {
                "event": "routing_decision",
                "request_id": "r1",
                "selected_model": "groq-1",
                "attempts": 1,
                "provider_execution_status": "rate_limited",
                "provider_status_code": 429,
                "error_detail": "SECRET_PROVIDER_DETAIL_XYZ",
            }
            return resp, rec
        resp = httpx.Response(
            200,
            json={
                "model": model_id,
                "choices": [{"message": {"role": "assistant", "content": "SECRET_CONTENT_ABC"}}],
                "intelliroute": {
                    "request_id": "r2",
                    "selected_model": model_id,
                    "attempts": 1,
                    "latency_ms": 12.3,
                },
            },
            headers={"x-intelliroute-request-id": "r2"},
        )
        rec = {
            "event": "routing_decision",
            "request_id": "r2",
            "selected_model": model_id,
            "attempts": 1,
            "provider_execution_status": "success",
            "provider_status_code": 200,
        }
        return resp, rec

    monkeypatch.setattr(module, "send_request", fake_send)
    code = module.main(
        ["--confirm-live", "--models-file", str(models), "--max-requests", "3", "--delay-s", "1"]
    )
    assert code == 1  # groq-1 failed with 502
    assert calls == ["gemini-1", "groq-1"]  # groq-2 skipped after 429
    out = capsys.readouterr().out
    assert "429" in out
    assert secret not in out
    assert "dummy-gemini-secret-8822" not in out
    assert "SECRET_CONTENT_ABC" not in out
    assert "SECRET_PROVIDER_DETAIL_XYZ" not in out
    assert "paid-1" not in out
