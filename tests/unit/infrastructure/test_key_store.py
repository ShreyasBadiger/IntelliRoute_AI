"""ApiKeyStore (T054; spec FR-002.2–FR-002.5, research R9)."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from intelliroute.domain.models import ApiClient, ClientContext
from intelliroute.infrastructure.security import key_store
from intelliroute.infrastructure.security.key_store import ApiKeyStore

KEY_A = "test-only-key-alpha-0123456789abcdef"
KEY_B = "test-only-key-bravo-0123456789abcdef"
KEY_OFF = "test-only-key-off-0123456789abcdefgh"


def client(client_id: str, key: str, *, enabled: bool = True) -> ApiClient:
    return ApiClient(
        client_id=client_id,
        key_sha256=hashlib.sha256(key.encode()).digest(),
        enabled=enabled,
        policies=frozenset({"general"}),
    )


@pytest.fixture
def store() -> ApiKeyStore:
    return ApiKeyStore(
        [client("alpha", KEY_A), client("bravo", KEY_B), client("off", KEY_OFF, enabled=False)]
    )


def test_matching_key_returns_the_client_context(store: ApiKeyStore) -> None:
    assert store.authenticate(KEY_B) == ClientContext(
        client_id="bravo", policies=frozenset({"general"})
    )


def test_unknown_key_is_rejected(store: ApiKeyStore) -> None:
    assert store.authenticate("test-only-key-unknown-0123456789ab") is None


def test_disabled_client_is_rejected(store: ApiKeyStore) -> None:
    assert store.authenticate(KEY_OFF) is None


@pytest.mark.parametrize("raw", ["", "short", "x" * 21])
def test_short_keys_are_rejected_without_any_hashing(
    store: ApiKeyStore, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        key_store.hashlib, "sha256", lambda *a: calls.append(a) or hashlib.sha256(*a)
    )
    monkeypatch.setattr(key_store.hmac, "compare_digest", lambda *a: calls.append(a) or False)
    assert store.authenticate(raw) is None
    assert calls == []


def test_a_22_character_key_is_looked_up(
    store: ApiKeyStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    compared: list[Any] = []
    real = key_store.hmac.compare_digest
    monkeypatch.setattr(
        key_store.hmac, "compare_digest", lambda a, b: compared.append(1) or real(a, b)
    )
    assert store.authenticate("y" * 22) is None
    assert len(compared) == 3


@pytest.mark.parametrize("key", [KEY_A, KEY_B, "test-only-key-unknown-0123456789ab"])
def test_every_configured_hash_is_compared(
    store: ApiKeyStore, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    compared: list[bytes] = []
    real = key_store.hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        compared.append(b)
        return real(a, b)

    monkeypatch.setattr(key_store.hmac, "compare_digest", spy)
    store.authenticate(key)
    assert len(compared) == 3  # constant work whether or not (and wherever) the key matches


def test_the_plaintext_key_is_never_stored(store: ApiKeyStore) -> None:
    store.authenticate(KEY_A)
    state = repr(vars(store)) + repr([vars(c) for c in store._clients])
    assert KEY_A not in state
