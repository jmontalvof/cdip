"""Entry point: python -m cdip_docintel"""

import uvicorn

from .app import create_app
from .config import DocintelSettings

SERVER_KEEPALIVE_S = 75  # > httpx default client keep-alive (stale-connection race, M01)


def main() -> None:
    settings = DocintelSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port, log_level=settings.log_level.lower(),
                access_log=False, server_header=False, proxy_headers=False, timeout_keep_alive=SERVER_KEEPALIVE_S)


if __name__ == "__main__":
    main()
