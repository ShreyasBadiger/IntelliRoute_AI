"""API key authentication (research R9; spec FR-002.2–FR-002.5).

Only SHA-256 digests are held. A presented key is hashed once and compared with **every**
configured digest in constant time, so the work done never reveals whether or where a key matched.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable

from intelliroute.domain.models import ApiClient, ClientContext

MIN_KEY_LENGTH = 22  # 128 bits of randomness need at least 22 base64url characters (FR-002.5)


class ApiKeyStore:
    def __init__(self, clients: Iterable[ApiClient]) -> None:
        self._clients = tuple(clients)

    def authenticate(self, raw_key: str | None) -> ClientContext | None:
        """The client for a valid, enabled key; `None` for every kind of failure."""
        if raw_key is None or len(raw_key) < MIN_KEY_LENGTH:
            return None
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        matched: ApiClient | None = None
        for client in self._clients:
            if hmac.compare_digest(digest, client.key_sha256) and matched is None:
                matched = client
        if matched is None or not matched.enabled:
            return None
        return ClientContext(client_id=matched.client_id, policies=matched.policies)
