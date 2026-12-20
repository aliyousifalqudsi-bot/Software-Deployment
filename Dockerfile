# syntax=docker/dockerfile:1
# ShortLink container image (ESOF401 - packaging phase).
#
# Stage 1 builds wheels for every dependency; stage 2 installs only those
# wheels into a clean slim image, so build caches never reach the final image.

ARG PYTHON_VERSION=3.13

# ---------- Stage 1: build dependency wheels ----------
FROM python:${PYTHON_VERSION}-slim AS builder
WORKDIR /build
COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

# ---------- Stage 2: runtime image ----------
FROM python:${PYTHON_VERSION}-slim AS runtime

LABEL org.opencontainers.image.title="shortlink" \
      org.opencontainers.image.description="URL shortener with Prometheus metrics and JSON logs"

ARG APP_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    APP_VERSION=${APP_VERSION} \
    LOG_FORMAT=json

# Run as an unprivileged user, never as root.
RUN groupadd --system app && useradd --system --gid app --no-create-home app

WORKDIR /app
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

# requirements are installed before the code is copied, so a code change
# does not invalidate the dependency layer.
COPY app ./app
USER app

EXPOSE 8000

# Docker marks the container "unhealthy" if /health stops answering.
# python is used because the slim image has no curl.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)" || exit 1

# --no-access-log: the app writes its own JSON request log instead.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-access-log"]
