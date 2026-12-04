# CDIP M07 RAG engine image. Build context: repository root. No UI (consumed by the M02 portal backend and M01).
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m07_cognitive_rag/backend
RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip
COPY modules/m07_cognitive_rag/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m07_cognitive_rag/module.yaml modules/m07_cognitive_rag/module.yaml
COPY modules/m07_cognitive_rag/config modules/m07_cognitive_rag/config
COPY modules/m07_cognitive_rag/contracts modules/m07_cognitive_rag/contracts
COPY modules/m07_cognitive_rag/backend modules/m07_cognitive_rag/backend
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_rag"]
