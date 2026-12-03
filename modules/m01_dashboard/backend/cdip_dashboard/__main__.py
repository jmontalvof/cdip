"""Entry point: python -m cdip_dashboard"""

import uvicorn

from .app import create_app
from .config import DashboardSettings

# Longer than httpx's default client keep-alive expiry (5 s) used by M00's health probe, so the server never
# closes an idle connection the probe is about to reuse (spurious 'health down' in M00). See M01_DASHBOARD.md.
SERVER_KEEPALIVE_S = 75


def main() -> None:
    settings = DashboardSettings.from_env()
    uvicorn.run(create_app(settings), host=settings.bind_host, port=settings.port,
                log_level=settings.log_level.lower(), access_log=False, server_header=False, proxy_headers=False,
                timeout_keep_alive=SERVER_KEEPALIVE_S)


if __name__ == "__main__":
    main()
