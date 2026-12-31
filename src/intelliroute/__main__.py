"""`python -m intelliroute`: the supported start command (spec NFR-013, research R14).

Besides `api/app.py`, this is the only module that reads `Settings`, and only for the bind
address. Uvicorn installs no logging configuration (`log_config=None`) and writes no access log,
so every log line goes through the gateway's asynchronous JSON pipeline (spec FR-007.5).
"""

from __future__ import annotations

import uvicorn

from intelliroute.infrastructure.config.settings import Settings

APP = "intelliroute.main:app"


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]
    uvicorn.run(
        APP,
        host=settings.host,
        port=settings.port,
        workers=1,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
