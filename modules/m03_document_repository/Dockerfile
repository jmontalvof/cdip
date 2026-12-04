# CDIP M03 Document Repository image. Build context: repository root. No frontend (API consumed by modules).
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m03_document_repository/backend
RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip \
    && mkdir -p /var/lib/cdip-m03/blobs && chown 10001:10001 /var/lib/cdip-m03/blobs && chmod 700 /var/lib/cdip-m03/blobs
COPY modules/m03_document_repository/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m03_document_repository/module.yaml modules/m03_document_repository/module.yaml
COPY modules/m03_document_repository/config modules/m03_document_repository/config
COPY modules/m03_document_repository/contracts modules/m03_document_repository/contracts
COPY modules/m03_document_repository/backend modules/m03_document_repository/backend
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_documents"]
