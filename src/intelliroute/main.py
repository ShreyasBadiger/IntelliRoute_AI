"""ASGI application object for `python -m intelliroute` (the supported start command).

`uvicorn intelliroute.main:app --no-access-log` also works, for example with `--reload`.
"""

from __future__ import annotations

from intelliroute.api.app import create_app

app = create_app()
