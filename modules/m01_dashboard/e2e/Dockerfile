# Ephemeral E2E runner for M01 (never deployed). Browsers come from the official image.
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_BREAK_SYSTEM_PACKAGES=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install "playwright~=1.65.0" "pytest==8.4.2" && python3 -m playwright --version
USER pwuser
WORKDIR /e2e
