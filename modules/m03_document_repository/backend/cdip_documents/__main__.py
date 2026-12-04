"""Entry point: python -m cdip_documents (operational deployment: writes always blocked, see policy.py)."""

import uvicorn

from .app import create_app
from .config import DocumentsSettings

# Longer than httpx's default client keep-alive (5 s) used by M00's health probe (stale-connection race, M01).
SERVER_KEEPALIVE_S = 75


def main() -> None:
    settings = DocumentsSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port,
                log_level=settings.log_level.lower(), access_log=False, server_header=False, proxy_headers=False,
                timeout_keep_alive=SERVER_KEEPALIVE_S, h11_max_incomplete_event_size=65536)


if __name__ == "__main__":
    main()
