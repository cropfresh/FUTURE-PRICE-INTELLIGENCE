# CropFresh FPI API — multi-stage build.
# Base pinned by tag; pin by digest when cutting a release
# (docker images --digests, then FROM python:3.12-slim@sha256:...).
FROM python:3.12-slim AS builder

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim

LABEL org.opencontainers.image.title="cropfresh-fpi-api" \
      org.opencontainers.image.description="Future Price Intelligence API (FPI-003)"

# Non-root: the API and the daily job never need privileges. Numeric ids keep
# the user resolvable even when the image's /etc/passwd is not mounted.
RUN groupadd --gid 10001 fpi \
    && useradd --uid 10001 --gid fpi --no-create-home \
               --shell /usr/sbin/nologin fpi

WORKDIR /srv
COPY --from=builder /install /usr/local
COPY app/ ./app/
# FPI-003: the daily job runs in this image too (scripts were missing before,
# so the API container could not ingest or refresh forecasts).
COPY scripts/ ./scripts/

RUN mkdir -p logs backups && chown -R 10001:10001 /srv
USER 10001:10001

EXPOSE 8000
# /readyz is one SELECT 1. /admin/health aggregates ~28M rows (36s measured on
# 2026-12-12), so a health check pointed there could never pass.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
