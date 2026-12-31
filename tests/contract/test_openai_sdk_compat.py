"""The unmodified OpenAI Python SDK works against the gateway (T067; SC-001a, FR-001.7)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import openai
import pytest
from fastapi import FastAPI

from tests.conftest import TEST_API_KEYS, AppFactory


@pytest.fixture
async def app(app_factory: AppFactory) -> FastAPI:
    return await app_factory(max_request_bytes=2000)


@pytest.fixture
async def sdk(app: FastAPI) -> AsyncIterator[openai.AsyncOpenAI]:
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
    # max_retries=0 (finding L2): one request and one routing record per check.
    client = openai.AsyncOpenAI(
        base_url="http://testserver/v1",
        api_key=TEST_API_KEYS["client-general"],
        max_retries=0,
        http_client=http,
    )
    yield client
    await client.close()


def message(text: str = "Capital of France?") -> list[dict[str, str]]:
    return [{"role": "user", "content": text}]


async def test_chat_completion_and_model_list(sdk: openai.AsyncOpenAI) -> None:
    completion = await sdk.chat.completions.create(model="auto", messages=message())  # type: ignore[arg-type]
    assert completion.model == "mock-general"
    assert completion.choices[0].message.content == "Capital of France?"
    assert completion.usage is not None and completion.usage.total_tokens > 0
    models = await sdk.models.list()
    assert "mock-general" in [m.id for m in models.data]
    assert all(isinstance(m.created, int) and m.created > 0 for m in models.data)
    assert len({m.created for m in models.data}) == 1


async def test_status_codes_raise_the_standard_sdk_exceptions(
    app: FastAPI, sdk: openai.AsyncOpenAI
) -> None:
    async def create(model: str = "auto", **kwargs: object) -> object:
        return await sdk.chat.completions.create(model=model, messages=message(), **kwargs)  # type: ignore[arg-type,call-overload]

    with pytest.raises(openai.BadRequestError):
        await create(n=2)
    with pytest.raises(openai.NotFoundError):
        await create(model="does-not-exist")
    with pytest.raises(openai.UnprocessableEntityError):
        await create(
            tools=[{"type": "function", "function": {"name": "f"}}],
            extra_headers={"Authorization": f"Bearer {TEST_API_KEYS['client-text-only']}"},
        )
    with pytest.raises(openai.PermissionDeniedError):
        await create(
            extra_headers={"Authorization": f"Bearer {TEST_API_KEYS['client-unassigned']}"}
        )
    with pytest.raises(openai.InternalServerError):
        await create(model="mock-error")
    with pytest.raises(openai.APIStatusError) as too_large:
        await sdk.chat.completions.create(model="auto", messages=message("x" * 5000))  # type: ignore[arg-type]
    assert too_large.value.status_code == 413
    unauthenticated = openai.AsyncOpenAI(
        base_url="http://testserver/v1",
        api_key="irtest_unknown_000000000000000000000000",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app)),
    )
    with pytest.raises(openai.AuthenticationError):
        await unauthenticated.chat.completions.create(model="auto", messages=message())  # type: ignore[arg-type]
    await unauthenticated.close()
