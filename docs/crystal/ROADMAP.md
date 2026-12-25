# Crystal Roadmap

## Phase 1: Application foundation (separate application phase)

- Optional bounded `crystal` domain module in `backend/modules/crystal/` with
  feature-flag integration and project-scoped authorization.
- `GET /api/v1/crystal/status` and `GET /api/v1/crystal/overview` endpoints.
- Lazy-loaded Crystal dashboard shell in `frontend/src/features/crystal/`.

## Phase 2: Standalone computer vision runtime

**Status:** Foundation implemented; release smoke testing remains a deployment
responsibility.

Completed foundations:

- Independently managed `services/crystal-runtime` Python package and lockfile.
- Typed configuration, inference contracts, and standardized detection results.
- Local image acquisition and OpenCV validation, center-crop, resize, letterbox,
  and normalization preprocessing.
- Deterministic mock and CPU ONNX Runtime inference providers with lifecycle
  management.
- Explicit YOLOv8, YOLOv5, and NMS-free output handling, coordinate restoration,
  class-aware NMS, and explicit YOLO layout disambiguation.
- Sequential pipeline, structured logging, latency metrics, CLI, Dockerfile, and
  targeted synthetic tests.
- Architecture and usage documentation.

Acceptance check:

```bash
cd services/crystal-runtime
uv sync --frozen
uv run pytest
uv run crystal-runtime --image image.png --provider onnx --model detector.onnx \
  --output-format yolo_v8
```

A supported model must produce JSON detections on stdout without requiring
FastAPI, PostgreSQL, React, GPU hardware, or a downloaded test model during the
unit suite.

## Phase 3: Project-scoped model registry

**Status:** Implemented. Models and immutable versions have project tenancy,
artifact validation, storage metadata, and uploaded/ready/approved/rejected/
archived lifecycle states.

## Phase 4: Image-based inspection engine

**Status:** Implemented with focused unit and standalone-mock integration tests.

- Project-scoped inspection evidence and idempotent result persistence.
- Versioned backend-to-runtime contracts and explicit runtime failure handling.
- Five typed sequential rules: presence, absence, count, confidence, and maximum
  defects. Count and maximum-defect rules require explicit limits.
- Separate execution states and PASS, FAIL, REVIEW, and ERROR decisions.
- Dedicated `crystal-inference` Celery queue with bounded retry/requeue behavior,
  stale-lease recovery, and durable queued-row recovery after publish failures.
- Creation, status, result, and history endpoints with inference and end-to-end
  latency metadata plus Prometheus latency/outcome metrics.
- Deployment wiring for a Crystal consumer, standalone runtime CLI on worker
  images, and shared API/worker evidence storage. Frontend status/result polling
  is the notification mechanism; push delivery remains a later phase.

## Phase 5: Frontend inspection workspace

**Status:** Implemented as the functional MVP.

- Project-scoped overview, inspection, model registry, and history routes.
- Validated image upload and preview, approved-version selection, and sequential
  rule configuration.
- Asynchronous status polling, original evidence images, scaled detection
  overlays, defect/rule tables, and inference latency.
- Backend history filters and pagination, real-data overview metrics, responsive
  layouts, and loading/empty/error/permission states.
- Focused Vitest and Playwright coverage, including mobile and accessibility
  checks.

## Later phases

Production camera, model, dataset, training, industrial integration, advanced
vision and hardening implementations are present behind the standalone runtime
and project authorization boundaries. Hardware benchmarks and external industrial
failure recovery remain deployment-specific acceptance work.
