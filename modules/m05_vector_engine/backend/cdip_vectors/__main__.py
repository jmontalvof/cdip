"""Entry point: python -m cdip_vectors"""

import uvicorn

from .app import create_app
from .config import VectorSettings

SERVER_KEEPALIVE_S = 75  # > httpx default client keep-alive (stale-connection race, M01)


def main() -> None:
    settings = VectorSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port, log_level=settings.log_level.lower(),
                access_log=False, server_header=False, proxy_headers=False, timeout_keep_alive=SERVER_KEEPALIVE_S)


if __name__ == "__main__":
    main()
