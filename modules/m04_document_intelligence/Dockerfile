# CDIP M04 Document intelligence image. Build context: repository root. No UI (consumed by M02/M05/M07 backends).
# Tesseract OCR (Apache-2.0) with Spanish and English models from Debian bookworm.
FROM python:3.12.8-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m04_document_intelligence/backend OMP_THREAD_LIMIT=1
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip \
    && mkdir -p /var/lib/cdip-m04/work /var/lib/cdip-m04/data && chown -R 10001:10001 /var/lib/cdip-m04 && chmod 700 /var/lib/cdip-m04/work /var/lib/cdip-m04/data
COPY modules/m04_document_intelligence/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /srv/cdip
COPY modules/m04_document_intelligence/module.yaml modules/m04_document_intelligence/module.yaml
COPY modules/m04_document_intelligence/config modules/m04_document_intelligence/config
COPY modules/m04_document_intelligence/contracts modules/m04_document_intelligence/contracts
COPY modules/m04_document_intelligence/backend modules/m04_document_intelligence/backend
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_docintel"]
