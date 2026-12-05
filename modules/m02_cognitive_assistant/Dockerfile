# CDIP M02 Cognitive Assistant (end-user portal) image. Build context: repository root.
# Stage 1 compiles AND tests the frontend inside Docker (no toolchain on the host).
FROM node:24-slim AS frontend
ENV npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
WORKDIR /build
COPY modules/m02_cognitive_assistant/frontend/package.json modules/m02_cognitive_assistant/frontend/package-lock.json ./
RUN npm ci
COPY modules/m02_cognitive_assistant/frontend/index.html modules/m02_cognitive_assistant/frontend/tsconfig.json modules/m02_cognitive_assistant/frontend/vite.config.ts ./
COPY modules/m02_cognitive_assistant/frontend/src ./src
# Centralised es-ES dictionary of M02 (ADR-018); imported as ../../../i18n/es-ES.json from src/i18n.
COPY modules/m02_cognitive_assistant/i18n /i18n
RUN npm run typecheck && npm run test && npm run build \
 && mkdir -p dist/pdfjs \
 && cp -r node_modules/pdfjs-dist/cmaps node_modules/pdfjs-dist/standard_fonts node_modules/pdfjs-dist/wasm \
          node_modules/pdfjs-dist/iccs node_modules/pdfjs-dist/LICENSE dist/pdfjs/

# Stage 2: minimal, hardened Python runtime (no Node.js in the final image).
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m02_cognitive_assistant/backend
RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip
COPY modules/m02_cognitive_assistant/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m02_cognitive_assistant/module.yaml modules/m02_cognitive_assistant/module.yaml
COPY modules/m02_cognitive_assistant/config modules/m02_cognitive_assistant/config
COPY modules/m02_cognitive_assistant/contracts modules/m02_cognitive_assistant/contracts
COPY modules/m02_cognitive_assistant/backend modules/m02_cognitive_assistant/backend
COPY --from=frontend /build/dist modules/m02_cognitive_assistant/frontend/dist
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_assistant"]
