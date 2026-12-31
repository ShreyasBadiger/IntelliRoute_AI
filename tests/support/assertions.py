"""Shared redaction assertions (T029; analysis finding D1).

Reused by the authentication, error and metadata suites instead of repeating these checks.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

import pytest


def key_markers(*keys: str) -> list[str]:
    """The plaintext keys plus their SHA-256 hashes, as markers that must never be output."""
    markers: list[str] = []
    for key in keys:
        markers.append(key)
        markers.append(hashlib.sha256(key.encode()).hexdigest())
    return markers


def assert_no_sensitive_output(texts: Iterable[str | bytes], markers: Iterable[str]) -> None:
    """Fail if any marker (prompt or `user` marker, API key, key hash) appears in any text.

    `texts` are captured logs, routing records, headers, or response bodies.
    """
    marker_list = [m for m in markers if m]
    leaks: list[str] = []
    for index, text in enumerate(texts):
        content = text.decode("utf-8", errors="replace") if isinstance(text, bytes) else text
        for marker_index, marker in enumerate(marker_list):
            if marker in content:
                leaks.append(f"marker #{marker_index} found in output #{index}")
    if leaks:
        pytest.fail("Sensitive value leaked: " + "; ".join(leaks))
