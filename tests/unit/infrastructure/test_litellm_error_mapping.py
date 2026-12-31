"""LiteLLM exception mapping and Retry-After parsing (T047; research R12, R24)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import litellm
import pytest

from intelliroute.domain.errors import ProviderError
from intelliroute.domain.types import ProviderErrorCategory
from intelliroute.infrastructure.llm.litellm_executor import map_exception, parse_retry_after

TIMEOUT = ProviderErrorCategory.TRANSIENT_TIMEOUT
TRANSIENT = ProviderErrorCategory.TRANSIENT
PERMANENT = ProviderErrorCategory.PERMANENT
SECRET_TEXT = "provider said: prompt=secret-user-text key=sk-notreal0000000000000000"


def response(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status, headers=headers, request=httpx.Request("POST", "https://example.invalid/v1")
    )


def api_error(status: int, headers: dict[str, str] | None = None) -> litellm.APIError:
    return litellm.APIError(
        status_code=status,
        message=SECRET_TEXT,
        llm_provider="openai",
        model="gpt-x",
        response=response(status, headers),
    )


CASES: list[tuple[str, BaseException, ProviderErrorCategory]] = [
    ("Timeout", litellm.Timeout(SECRET_TEXT, model="m", llm_provider="openai"), TIMEOUT),
    ("HTTP 408", api_error(408), TIMEOUT),
    (
        "connection",
        litellm.APIConnectionError(SECRET_TEXT, llm_provider="openai", model="m"),
        TRANSIENT,
    ),
    (
        "RateLimitError",
        litellm.RateLimitError(SECRET_TEXT, "openai", "m", response=response(429)),
        TRANSIENT,
    ),
    ("HTTP 429", api_error(429), TRANSIENT),
    (
        "InternalServerError",
        litellm.InternalServerError(SECRET_TEXT, "openai", "m", response=response(500)),
        TRANSIENT,
    ),
    (
        "BadGatewayError",
        litellm.BadGatewayError(SECRET_TEXT, "openai", "m", response=response(502)),
        TRANSIENT,
    ),
    (
        "ServiceUnavailableError",
        litellm.ServiceUnavailableError(SECRET_TEXT, "openai", "m", response=response(503)),
        TRANSIENT,
    ),
    ("HTTP 504", api_error(504), TRANSIENT),
    ("HTTP 529", api_error(529), TRANSIENT),
    (
        "AuthenticationError",
        litellm.AuthenticationError(SECRET_TEXT, "openai", "m", response=response(401)),
        PERMANENT,
    ),
    (
        "PermissionDeniedError",
        litellm.PermissionDeniedError(SECRET_TEXT, "openai", "m", response=response(403)),
        PERMANENT,
    ),
    (
        "BadRequestError",
        litellm.BadRequestError(SECRET_TEXT, "m", "openai", response=response(400)),
        PERMANENT,
    ),
    (
        "NotFoundError",
        litellm.NotFoundError(SECRET_TEXT, "m", "openai", response=response(404)),
        PERMANENT,
    ),
    ("HTTP 413", api_error(413), PERMANENT),
    (
        "UnprocessableEntityError",
        litellm.UnprocessableEntityError(SECRET_TEXT, "m", "openai", response=response(422)),
        PERMANENT,
    ),
    (
        "ContextWindowExceededError",
        litellm.ContextWindowExceededError(SECRET_TEXT, "m", "openai"),
        PERMANENT,
    ),
    (
        "ContentPolicyViolationError",
        litellm.ContentPolicyViolationError(SECRET_TEXT, "m", "openai"),
        PERMANENT,
    ),
    ("HTTP 501", api_error(501), PERMANENT),
    ("HTTP 505", api_error(505), PERMANENT),
    ("HTTP 402 (OpenRouter insufficient credits)", api_error(402), PERMANENT),
    ("HTTP 418 (any other status)", api_error(418), PERMANENT),
    ("asyncio timeout", TimeoutError(), TIMEOUT),
    ("unknown exception", ValueError(SECRET_TEXT), PERMANENT),
]


@pytest.mark.parametrize(("label", "exc", "category"), CASES, ids=[c[0] for c in CASES])
def test_research_r12_table(
    label: str, exc: BaseException, category: ProviderErrorCategory
) -> None:
    error = map_exception(exc)
    assert isinstance(error, ProviderError)
    assert error.category is category, label
    assert error.retryable is (category is not PERMANENT)


@pytest.mark.parametrize(("label", "exc", "category"), CASES, ids=[c[0] for c in CASES])
def test_provider_text_never_reaches_the_error(
    label: str, exc: BaseException, category: ProviderErrorCategory
) -> None:
    error = map_exception(exc)
    assert error.error_class == type(exc).__name__
    for text in (str(error), repr(error), str(error.args)):
        assert "secret-user-text" not in text
        assert "sk-notreal" not in text
    assert set(vars(error)) == {"category", "status_code", "error_class", "retry_after_s"}


def test_status_codes_are_reported_for_http_errors() -> None:
    assert map_exception(api_error(503)).status_code == 503
    assert map_exception(api_error(402)).status_code == 402
    connection = litellm.APIConnectionError(SECRET_TEXT, llm_provider="openai", model="m")
    assert map_exception(connection).status_code is None  # no HTTP response at all


@pytest.mark.parametrize("provider", ["groq", "openrouter"])
def test_free_tier_429_with_retry_after_is_retryable(provider: str) -> None:
    exc = litellm.RateLimitError(
        "rate limited", provider, f"{provider}/model", response=response(429, {"Retry-After": "7"})
    )
    error = map_exception(exc)
    assert (error.category, error.status_code, error.retry_after_s) == (TRANSIENT, 429, 7.0)


def test_permanent_errors_carry_no_retry_after() -> None:
    error = map_exception(api_error(402, {"Retry-After": "30"}))
    assert error.category is PERMANENT
    assert error.retry_after_s is None


def test_retry_after_is_read_from_a_generic_status_error() -> None:
    assert map_exception(api_error(503, {"retry-after": "3"})).retry_after_s == 3.0


# --- Retry-After parsing -------------------------------------------------------------------------

NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("7", 7.0),
        ("1.5", 1.5),
        ("0", 0.0),
        ("-3", 0.0),
        (format_datetime(NOW + timedelta(seconds=10), usegmt=True), 10.0),
        (format_datetime(NOW - timedelta(seconds=10), usegmt=True), 0.0),
        (None, None),
        ("", None),
        ("soon", None),
        ("Thu, 99 Foo 2026 00:00:00 GMT", None),
    ],
)
def test_parse_retry_after(value: str | None, seconds: float | None) -> None:
    assert parse_retry_after(value, now=NOW) == seconds
