# Crystal Architecture

## Overview

Crystal is an industrial AI quality inspection platform. It is structured as a
modular monolith for the control plane (`backend/modules/crystal` and
`frontend/src/features/crystal`) paired with an independent, standalone computer
vision inference runtime (`services/crystal-runtime`).

## Phase 1: Application foundation (separate application phase)

- Optional bounded `crystal` domain module in `backend/modules/crystal/` with
  feature-flag integration and project-scoped authorization.
- `GET /api/v1/crystal/status` and `GET /api/v1/crystal/overview` endpoints.
- Lazy-loaded Crystal dashboard shell in `frontend/src/features/crystal/`.

These application concerns remain outside the standalone runtime boundary.

## Phase 2: Standalone computer vision runtime

**Status:** Foundation implemented under `services/crystal-runtime`.

### Context and decision

Crystal needs deterministic image inference without coupling the numerical
runtime to FastAPI, PostgreSQL, or React. The runtime is therefore an
independently versioned Python package with its own `pyproject.toml`, lockfile,
tests, CLI, and container image. Runtime settings use the `CRYSTAL_RUNTIME_*`
environment prefix.

The package uses a `src/crystal_runtime` layout. Its public boundaries are:

| Boundary | Responsibility |
| --- | --- |
| `config.py`, `contracts.py` | Typed settings, model metadata, frames, tensors, detections, and latency |
| `acquisition/` | Image source protocol and local OpenCV image adapter |
| `preprocessing/` | Validation, center-crop/resize/letterbox, normalization, and NCHW tensors |
| `inference/` | `load`/`predict`/`close` provider protocol, deterministic mock, CPU ONNX Runtime |
| `postprocessing/` | Output decoding, coordinate restoration, class-aware NMS, and detection results |
| `pipeline/` | Sequential acquisition → preprocessing → inference → postprocessing executor |
| `cli.py` | Image/model arguments, structured logging, and JSON result output |

The older `providers` import path remains a compatibility export; new code should
use `inference`.

### Processing contract

1. Acquire and validate a non-empty image and its source metadata.
2. Convert to RGB, center-crop, resize or letterbox, normalize, and produce NCHW `float32` data.
3. Run the configured provider. The ONNX adapter explicitly selects CPU execution.
4. Decode only the documented YOLOv8, YOLOv5, or NMS-free output formats.
5. Restore `[x1, y1, x2, y2]` boxes to original image pixels and apply NMS where
   required.
6. Return structured detections, model version, image dimensions, and stage
   latency measurements.

Supported output layouts and model metadata options are documented in
`services/crystal-runtime/README.md`. YOLO layout auto-detection uses class
metadata when available and rejects ambiguous shapes; unsupported formats fail
explicitly instead of being silently misdecoded.

### Isolation and tradeoffs

- **Standalone package:** avoids backend database imports and frontend coupling;
  the cost is a separate dependency environment and deployment artifact.
- **CPU ONNX Runtime:** provides a small production inference path without
  PyTorch/CUDA in the main backend. GPU execution remains a later optional
  runtime concern.
- **Explicit output metadata:** makes model compatibility visible and testable;
  models outside the listed formats require an adapter rather than silent
  misinterpretation.
- **Synthetic tests:** mock providers and fake ONNX sessions keep tests fast and
  hardware-independent; a real ONNX CLI smoke test is still useful for release
  validation.

### Explicit non-goals

This phase does not implement live cameras, training, PLC integration, frontend
changes, or direct database access. Those integrations must define their own
boundaries rather than weakening this package's isolation.

## Phase 4: Image-based inspection engine

**Status:** Implemented in the backend control plane with deterministic mock
integration coverage.

The inspection service combines project-scoped evidence records, approved model
versions, the standalone runtime subprocess contract, and a dedicated Celery
queue. The backend does not import OpenCV, ONNX Runtime, or other heavy vision
dependencies; inference remains behind `SubprocessRuntimeClient`.

Inspection execution and quality decisions are separate states. Retryable
runtime failures return the job to `QUEUED` with bounded backoff, while terminal
failures become `FAILED` with an `ERROR` decision and are never converted to
`PASS`. Results are persisted idempotently in `crystal_inspection_results`, with
legacy flat columns synchronized for existing callers.

The HTTP surface supports multipart creation, status, result, and paginated
history endpoints. Evidence metadata includes the original filename, content
type, size, storage key, and SHA-256 checksum. Object storage uses the existing
`ObjectStorage` API, with a configured local fallback for development.

### Execution recovery, notification, and deployment

- A maintenance Celery beat task (run by the Compose `beat` service and the
  development `beat` process) scans stale `QUEUED` dispatches and stale
  `RUNNING` leases. Interrupted attempts are requeued within the bounded attempt
  budget; exhausted attempts become `FAILED/ERROR`. The inspection row is the
  durable dispatch record, so a broker publish failure does not lose the job.
- Frontend clients notify themselves by polling the inspection status and result
  endpoints. No push/WebSocket channel is part of this phase.
- Prometheus exports `crystal_inspection_inference_duration_seconds`,
  `crystal_inspection_end_to_end_duration_seconds`, and terminal outcome counts.
- Compose runs `worker-crystal-inference` (and `worker-all` when selected) on the
  `crystal-inference` queue. Those images include the standalone `crystal-runtime`
  CLI on `PATH`; the API image does not import or require vision dependencies.
- API and worker containers share `crystal_storage` at `/app/var/storage` for the
  local fallback. Set `STORAGE_BUCKET` and start the `storage` profile to use the
  existing MinIO/S3-compatible service instead. Host development syncs the
  standalone runtime environment and uses its CLI explicitly.

## Phase 5: Frontend inspection workspace

**Status:** Implemented as the functional computer-vision MVP.

The React workspace provides overview, new-inspection, model-registry, and
history routes. It uploads validated images with local previews, selects only
approved model versions, submits sequential rules, polls active jobs until a
terminal state, and renders persisted decisions, defects, rule outcomes, and
latency. Overview metrics are computed from inspection records rather than
hardcoded values.

`GET /api/v1/crystal/inspections/{inspection_id}/evidence` returns the original
image through the same project authorization and storage adapters as inspection
execution. It is private, authenticated evidence delivery, not a public storage
URL. History accepts optional `status` and `decision` filters before applying
offset pagination. Detection overlays use original-image xyxy coordinates and
scale them to the rendered image on both axes.

The frontend uses generated OpenAPI response types, TanStack Query, shared
layout/form/table primitives, and the canonical design tokens. Focused Vitest
coverage and Playwright browser coverage exercise submission, result rendering,
filtering, responsive containment, and accessibility.
