# CDIP M00 Core image. Build context: repository root.
FROM python:3.12.8-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/srv/cdip/modules/m00_core/backend

RUN groupadd --system --gid 10001 cdip && useradd --system --uid 10001 --gid cdip --no-create-home cdip

COPY modules/m00_core/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

WORKDIR /srv/cdip
COPY modules/m00_core/module.yaml modules/m00_core/module.yaml
COPY modules/m00_core/config modules/m00_core/config
COPY modules/m00_core/contracts modules/m00_core/contracts
COPY modules/m00_core/backend modules/m00_core/backend

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3).status == 200 else 1)"]
CMD ["python", "-m", "cdip_core"]
