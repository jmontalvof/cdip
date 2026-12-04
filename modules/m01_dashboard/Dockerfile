# CDIP M01 Dashboard image. Build context: repository root.
# Stage 1 compiles AND tests the frontend inside Docker (no toolchain on the host).
FROM node:24-slim AS frontend
ENV npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
WORKDIR /build
COPY modules/m01_dashboard/frontend/package.json modules/m01_dashboard/frontend/package-lock.json ./
RUN npm ci
COPY modules/m01_dashboard/frontend/index.html modules/m01_dashboard/frontend/tsconfig.json modules/m01_dashboard/frontend/vite.config.ts ./
COPY modules/m01_dashboard/frontend/src ./src
# Centralised es-ES dictionary (ADR-018), shared with the backend; imported as ../../../i18n/es-ES.json from src/i18n.
COPY modules/m01_dashboard/i18n /i18n
RUN npm run typecheck && npm run test && npm run build

# Stage 2: minimal, hardened Python runtime (no Node.js in the final image).
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m01_dashboard/backend
RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip
COPY modules/m01_dashboard/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m01_dashboard/module.yaml modules/m01_dashboard/module.yaml
COPY modules/m01_dashboard/config modules/m01_dashboard/config
COPY modules/m01_dashboard/contracts modules/m01_dashboard/contracts
COPY modules/m01_dashboard/backend modules/m01_dashboard/backend
COPY modules/m01_dashboard/i18n modules/m01_dashboard/i18n
COPY --from=frontend /build/dist modules/m01_dashboard/frontend/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_dashboard"]
