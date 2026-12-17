# Ephemeral E2E runner for M02 (never deployed). Same pinned base as M01's runner (shared image layers, no extra disk).
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_BREAK_SYSTEM_PACKAGES=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install "playwright~=1.65.0" "pytest==8.4.2" "openpyxl==3.1.5" && python3 -m playwright --version
USER pwuser
WORKDIR /e2e
