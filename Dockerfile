# syntax=docker/dockerfile:1.7
# health-sync: deterministic MCP-to-Wiki incremental sync worker.
# Runs as uid 1000 on a read-only root filesystem with /state mounted as a writable volume.
FROM ghcr.io/astral-sh/uv:0.9.26@sha256:9a23023be68b2ed09750ae636228e903a54a05ea56ed03a934d00fe9fbeded4b AS uv

FROM python:3.12.14-slim-trixie@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    HEALTH_SYNC_STATE_DIR=/state

COPY requirements-runtime.lock /tmp/requirements-runtime.lock
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_CACHE_DIR=/root/.cache/uv uv pip install --system --compile-bytecode --require-hashes -r /tmp/requirements-runtime.lock \
 && rm /tmp/requirements-runtime.lock

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY scripts/embed-build-identity.py scripts/
ARG VERSION=0.1.0
ARG VCS_REF=0000000000000000000000000000000000000000
RUN python scripts/embed-build-identity.py "$VERSION" "$VCS_REF"
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_CACHE_DIR=/root/.cache/uv uv pip install --system --compile-bytecode --no-deps . \
 && rm -rf /app/src \
 && install -d -o 1000 -g 1000 -m 0700 /state

ARG BUILD_DATE=unknown
ARG SOURCE_URL=https://github.com/benjamin-di/health-sync
LABEL org.opencontainers.image.title="health-sync" \
      org.opencontainers.image.description="Deterministic MCP-to-Wiki incremental sync workload for WodUp workouts and Withings body measurements" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}"

USER 1000:1000
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s CMD ["health-sync", "health"]
ENTRYPOINT ["health-sync"]
CMD ["run"]
