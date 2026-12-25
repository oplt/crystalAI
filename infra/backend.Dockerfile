FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.14-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
ARG UV_EXTRAS=""
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project $UV_EXTRAS

FROM python:3.14-slim AS crystal-runtime-builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
WORKDIR /app/runtime
COPY services/crystal-runtime/pyproject.toml services/crystal-runtime/uv.lock services/crystal-runtime/README.md ./
COPY services/crystal-runtime/src ./src
ARG INSTALL_CRYSTAL_RUNTIME="false"
RUN if [ "$INSTALL_CRYSTAL_RUNTIME" = "true" ]; then \
      uv sync --locked --no-dev --no-editable; \
    else \
      python -m venv /app/runtime/.venv; \
    fi

FROM python:3.14-slim AS runtime
WORKDIR /app
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1 PATH="/app/backend/.venv/bin:$PATH"
ENV LOG_TO_FILE=false \
    LOG_TO_CONSOLE=true \
    LOG_FORMAT=json \
    PYTHONUNBUFFERED=1
# hadolint ignore=DL3008  # ffmpeg is pinned by the digest-pinned base image
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /app/backend/.venv /app/backend/.venv
COPY --from=crystal-runtime-builder /app/runtime/.venv /app/runtime/.venv
COPY backend /app/backend
RUN groupadd --gid 10001 crystalai \
    && useradd --uid 10001 --gid 10001 --create-home crystalai \
    && chown 10001:10001 /app \
    && if [ -x /app/runtime/.venv/bin/crystal-runtime ]; then \
         ln -s /app/runtime/.venv/bin/crystal-runtime /usr/local/bin/crystal-runtime; \
       fi
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)"]
CMD ["uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
