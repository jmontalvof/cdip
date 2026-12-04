"""ISOLATED TEST ENVIRONMENT ONLY — M03 with writes enabled.

Never part of the image or of the operational deployment: it is bind-mounted by scripts/m03_isolated_tests.sh
into a throw-away container attached only to the internal network cdip-m03-test-net, whose database is
cdip-m03-test-db. It refuses to start anywhere else.
"""

import socket
import sys

import uvicorn

from cdip_documents.__main__ import SERVER_KEEPALIVE_S
from cdip_documents.app import create_app
from cdip_documents.config import DocumentsSettings

settings = DocumentsSettings.from_env()
if settings.environment != "test" or settings.db_host != "cdip-m03-test-db" or settings.self_register:
    sys.exit("refusing to start: the writable harness only runs in the isolated M03 test environment")
for production_host in ("cdip-core", "cdip-m03-db"):
    try:
        socket.getaddrinfo(production_host, 8000)
        sys.exit(f"refusing to start: production service {production_host} is reachable from this network")
    except OSError:
        pass

app = create_app(settings, ingestion_allowed=True, subject_header="X-CDIP-Test-Subject")
uvicorn.run(app, host=settings.bind_host, port=settings.port, log_level=settings.log_level.lower(), access_log=False,
            server_header=False, proxy_headers=False, timeout_keep_alive=SERVER_KEEPALIVE_S)
