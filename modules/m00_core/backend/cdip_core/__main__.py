"""Entry point: python -m cdip_core"""

import uvicorn

from .app import create_app
from .config import CoreSettings


def main() -> None:
    settings = CoreSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port,
                log_level=settings.log_level.lower(), access_log=False, server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
