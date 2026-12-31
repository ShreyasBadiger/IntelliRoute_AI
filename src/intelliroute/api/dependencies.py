"""Request dependencies: API key authentication (spec FR-002; research R9, R21).

`require_client` is `async def` so it runs in the request's own task: the `client_id` context
variable it sets stays visible to everything that logs for the request (finding M3).
"""

from __future__ import annotations

import logging
import re

from fastapi import Request

from intelliroute.api.errors import AuthenticationFailed
from intelliroute.api.middleware import STATE_CLIENT
from intelliroute.domain.models import ClientContext
from intelliroute.infrastructure.logging import client_id_var, log_event

# Scheme in any case, exactly one space, then a non-empty key without whitespace (finding L3).
_BEARER = re.compile(r"bearer (\S+)", re.IGNORECASE)

logger = logging.getLogger("intelliroute.auth")


async def require_client(request: Request) -> ClientContext:
    match = _BEARER.fullmatch(request.headers.get("authorization", ""))
    client = request.app.state.key_store.authenticate(match.group(1)) if match else None
    if not isinstance(client, ClientContext):
        log_event(logger, "auth_rejected", logging.WARNING, status=401)
        raise AuthenticationFailed
    setattr(request.state, STATE_CLIENT, client)
    client_id_var.set(client.client_id)
    return client
