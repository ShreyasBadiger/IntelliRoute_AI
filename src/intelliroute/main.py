"""ASGI entry point: `uvicorn intelliroute.main:app`."""

from __future__ import annotations

from intelliroute.api.app import create_app

app = create_app()
