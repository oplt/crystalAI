FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# OpenCV headless needs these shared libraries; create an unprivileged runtime user.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --user-group crystal

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /usr/local/bin/uv

# Install the locked production dependency set and the package.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/crystal-runtime"]
