"""Shipped configuration loads, and no usable key is shipped (T024; spec FR-002.5)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
import yaml

from intelliroute.infrastructure.config.loader import ConfigurationError, load_configuration
from intelliroute.infrastructure.config.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG = REPO_ROOT / "config"
COMMITTED_CLIENTS_FILES = (
    CONFIG / "clients.example.yaml",
    REPO_ROOT / "tests" / "fixtures" / "clients.test.yaml",
)
TEST_CLIENTS_FILE = REPO_ROOT / "tests" / "fixtures" / "clients.test.yaml"
# A presented key shorter than 22 characters is always rejected, so shorter tokens can't be keys.
KEY_CANDIDATE = re.compile(r"[A-Za-z0-9_\-+/=.~]{22,}")


def shipped_files() -> list[Path]:
    files = [p for p in CONFIG.rglob("*") if p.is_file()]
    docs = REPO_ROOT / "docs"
    if docs.exists():
        files += [p for p in docs.rglob("*") if p.is_file()]
    for extra in (
        REPO_ROOT / "README.md",
        REPO_ROOT / "specs/001-multi-llm-gateway-mvp/quickstart.md",
    ):
        if extra.exists():
            files.append(extra)
    return files


def client_hashes(path: Path) -> set[str]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {str(c["key_sha256"]) for c in document["clients"]}


def test_mock_configuration_loads_without_credentials() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        models_file=CONFIG / "models.mock.yaml",
        routing_file=CONFIG / "routing.yaml",
        clients_file=CONFIG / "clients.example.yaml",
    )
    loaded = load_configuration(settings)
    assert loaded.registry.available_count() == len(loaded.registry.models)
    general = {m.model_id for m in loaded.registry.authorized_for({"general"})}
    text_only = loaded.registry.authorized_for({"text-only"})
    assert {"mock-general", "mock-timeout", "mock-flaky"} <= general
    assert [m.model_id for m in text_only] == ["mock-text"]
    assert all("vision" not in m.capabilities for m in text_only)
    assert any("vision" in m.capabilities for m in loaded.registry.authorized_for({"general"}))


def test_real_provider_configuration_requires_openai_credentials() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        models_file=CONFIG / "models.yaml",
        routing_file=CONFIG / "routing.yaml",
        clients_file=CONFIG / "clients.example.yaml",
    )
    with pytest.raises(ConfigurationError, match="provider 'openai' requires credentials"):
        load_configuration(settings)


def test_no_shipped_file_contains_a_usable_key() -> None:
    known_hashes: set[str] = set()
    for clients_file in COMMITTED_CLIENTS_FILES:
        known_hashes |= client_hashes(clients_file)
    files = shipped_files()
    assert files, "expected shipped files to scan"
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for token in KEY_CANDIDATE.findall(text):
            digest = hashlib.sha256(token.encode()).hexdigest()
            assert digest not in known_hashes, f"{path} contains a usable client key"


def test_test_key_hashes_never_appear_in_shipped_configuration() -> None:
    test_hashes = client_hashes(TEST_CLIENTS_FILE)
    for path in (p for p in CONFIG.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not any(h in text for h in test_hashes), f"{path} contains a test key hash"
