FROM ghcr.io/astral-sh/uv:0.13.9 AS uv

# ---------------------------------------------------------------------------
# Stage 1: Build the isolated PyTorch / Ultralytics / ONNX training venv.
# Keep torch strictly inside /opt/crystal-training/.venv, never in backend/.venv.
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS trainer-builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/crystal-training/.venv
WORKDIR /opt/crystal-training
COPY services/crystal-training/pyproject.toml services/crystal-training/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# ---------------------------------------------------------------------------
# Stage 2: Preinstall approved base weights so training never needs implicit
# internet downloads at job execution time.
# ---------------------------------------------------------------------------
FROM trainer-builder AS trainer-weights
ARG PREINSTALL_WEIGHTS="yolo11n.pt"
ENV CRYSTAL_TRAINING_WEIGHTS_DIR=/opt/crystal-training/weights \
    XDG_CACHE_HOME=/opt/crystal-training/cache \
    HF_HOME=/opt/crystal-training/cache/huggingface \
    TORCH_HOME=/opt/crystal-training/cache/torch \
    ULTRALYTICS_CONFIG_DIR=/tmp/ultralytics
RUN mkdir -p "${CRYSTAL_TRAINING_WEIGHTS_DIR}" "${ULTRALYTICS_CONFIG_DIR}" \
    && /opt/crystal-training/.venv/bin/python -c "\
import os, pathlib, shutil; \
from ultralytics import YOLO; \
target = pathlib.Path(os.environ['CRYSTAL_TRAINING_WEIGHTS_DIR']); \
approved = [w.strip() for w in '${PREINSTALL_WEIGHTS}'.split() if w.strip()]; \
assert approved, 'PREINSTALL_WEIGHTS must list at least one approved base weight'; \
[shutil.copy2(str(m.ckpt_path), target / w) for w in approved for m in [YOLO(str(target / w))] if pathlib.Path(str(m.ckpt_path)).resolve() != (target / w).resolve()]; \
missing = [w for w in approved if not (target / w).is_file() or (target / w).stat().st_size == 0]; \
assert not missing, f'Missing preinstalled weights: {missing}'" \
    && chmod -R a+rX "${CRYSTAL_TRAINING_WEIGHTS_DIR}"
RUN /opt/crystal-training/.venv/bin/python -c "from anomalib.models import EfficientAd, Patchcore; from pathlib import Path; Patchcore(); EfficientAd().prepare_pretrained_model(); Path('/opt/crystal-training/cache/anomalib-models-ready').touch()" \
    && chmod -R a+rX /opt/crystal-training/cache

# ---------------------------------------------------------------------------
# Stage 3: Standalone trainer image (useful for isolated batch execution or
# direct verification of the locked training stack).
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS trainer
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/crystal-training/.venv/bin:$PATH" \
    CRYSTAL_TRAINING_PYTHON=/opt/crystal-training/.venv/bin/python \
    CRYSTAL_TRAINING_WEIGHTS_DIR=/opt/crystal-training/weights \
    XDG_CACHE_HOME=/opt/crystal-training/cache \
    HF_HOME=/opt/crystal-training/cache/huggingface \
    TORCH_HOME=/opt/crystal-training/cache/torch \
    YOLO_OFFLINE=true \
    ULTRALYTICS_OFFLINE=true \
    ULTRALYTICS_AUTOUPDATE=false \
    ULTRALYTICS_CONFIG_DIR=/tmp/ultralytics
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 crystalai \
    && useradd --uid 10001 --gid 10001 --create-home crystalai
COPY --from=trainer-builder /opt/crystal-training/.venv /opt/crystal-training/.venv
COPY --from=trainer-weights /opt/crystal-training/weights /opt/crystal-training/weights
COPY --from=trainer-weights /opt/crystal-training/cache /opt/crystal-training/cache
USER 10001:10001
WORKDIR /opt/crystal-training
ENTRYPOINT ["/opt/crystal-training/.venv/bin/python"]

# ---------------------------------------------------------------------------
# Stage 4: Build the backend Celery worker venv (NO torch).
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS backend-builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
ARG UV_EXTRAS=""
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project $UV_EXTRAS

# ---------------------------------------------------------------------------
# Stage 5: Celery worker-ai-batch image combining:
#   - /app/backend/.venv/bin/python (Celery worker; NO torch)
#   - /opt/crystal-training/.venv/bin/python (isolated trainer subprocess)
#   - /opt/crystal-training/weights (read-only preinstalled approved weights)
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS worker-ai-batch
WORKDIR /app
ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH" \
    LOG_TO_FILE=false \
    LOG_TO_CONSOLE=true \
    LOG_FORMAT=json \
    CRYSTAL_TRAINING_PYTHON=/opt/crystal-training/.venv/bin/python \
    CRYSTAL_TRAINING_WEIGHTS_DIR=/opt/crystal-training/weights \
    XDG_CACHE_HOME=/opt/crystal-training/cache \
    HF_HOME=/opt/crystal-training/cache/huggingface \
    TORCH_HOME=/opt/crystal-training/cache/torch \
    YOLO_OFFLINE=true \
    ULTRALYTICS_OFFLINE=true \
    ULTRALYTICS_AUTOUPDATE=false \
    ULTRALYTICS_CONFIG_DIR=/tmp/ultralytics
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=backend-builder /app/backend/.venv /app/backend/.venv
COPY --from=trainer-builder /opt/crystal-training/.venv /opt/crystal-training/.venv
COPY --from=trainer-weights /opt/crystal-training/weights /opt/crystal-training/weights
COPY --from=trainer-weights /opt/crystal-training/cache /opt/crystal-training/cache
COPY backend /app/backend
COPY services/crystal-training/exporters /app/services/crystal-training/exporters
COPY services/crystal-training/scripts /app/services/crystal-training/scripts
RUN groupadd --gid 10001 crystalai \
    && useradd --uid 10001 --gid 10001 --create-home crystalai \
    && chown 10001:10001 /app
USER 10001:10001
CMD ["python", "-m", "backend.workers.run_worker", "--profile", "ai-batch"]
