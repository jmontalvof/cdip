# CDIP M05 Vector engine image. Build context: repository root. No UI (consumed by M07 and M01 backends).
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m05_vector_engine/backend
RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip
COPY modules/m05_vector_engine/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m05_vector_engine/module.yaml modules/m05_vector_engine/module.yaml
COPY modules/m05_vector_engine/config modules/m05_vector_engine/config
COPY modules/m05_vector_engine/contracts modules/m05_vector_engine/contracts
COPY modules/m05_vector_engine/backend modules/m05_vector_engine/backend
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_vectors"]
