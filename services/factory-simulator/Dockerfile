FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN useradd --create-home --uid 10001 --user-group crystal
COPY --from=uv /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

RUN mkdir -m 700 /replay && chown crystal:crystal /replay
COPY scenarios /app/scenarios

USER 10001:10001
EXPOSE 4840
CMD ["/app/.venv/bin/factory-simulator"]
