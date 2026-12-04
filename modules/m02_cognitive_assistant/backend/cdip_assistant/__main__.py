"""Entry point: python -m cdip_assistant"""

import uvicorn

from .app import create_app
from .config import AssistantSettings

# Longer than httpx's default client keep-alive (5 s) used by M00's health probe: the server never closes an
# idle connection the probe is about to reuse (stale-connection race diagnosed in M01).
SERVER_KEEPALIVE_S = 75


def main() -> None:
    settings = AssistantSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port,
                log_level=settings.log_level.lower(), access_log=False, server_header=False, proxy_headers=False,
                timeout_keep_alive=SERVER_KEEPALIVE_S)


if __name__ == "__main__":
    main()
