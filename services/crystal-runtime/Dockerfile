FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Select the OCR languages baked into this OCR-capable edge image.
ARG OCR_LANGUAGES="eng"

# OpenCV and the confined RTSP decoder need these shared libraries/tools.
# OCR uses the system Tesseract engine with selected language data.
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libglib2.0-0 \
    libgomp1 \
    tesseract-ocr \
    $(for language in $OCR_LANGUAGES; do printf 'tesseract-ocr-%s ' "$language"; done) \
    && rm -rf /var/lib/apt/lists/*

# Create an unprivileged runtime user with writable spool/cache directories.
RUN useradd --create-home --uid 10001 --user-group crystal \
    && install -d -m 0750 -o 10001 -g 10001 \
        /var/lib/crystal-runtime/spool \
        /var/lib/crystal-runtime/cache

VOLUME ["/var/lib/crystal-runtime/spool", "/var/lib/crystal-runtime/cache"]

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /usr/local/bin/uv

# Install the locked production dependency set and the package.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --extra cpu

ENV CRYSTAL_RUNTIME_EVENT_BUFFER_DIR=/var/lib/crystal-runtime/spool \
    CRYSTAL_RUNTIME_CACHE_DIR=/var/lib/crystal-runtime/cache \
    TMPDIR=/var/lib/crystal-runtime/cache

USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/crystal-runtime"]
