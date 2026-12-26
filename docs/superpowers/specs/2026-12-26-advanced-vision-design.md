# Advanced vision providers — proposed design

Status: revised for approval  
Date: 2026-12-26

## Intent

Replace the four placeholder advanced providers with independently validated production paths for dimensional measurement, OCR, anomaly detection, and instance segmentation. Every enabled path must have a real algorithm, explicit input/model/calibration contracts, task-specific gold-image tests, and persisted lineage. Placeholder or heuristic output must never become a production PASS.

## Current state and constraints

- `providers/advanced.py` contains only `_UnavailableProvider` implementations that raise `NotImplementedError`.
- Recipe creation, publication, activation, and rollback reject `anomaly`, `segmentation`, `measurement`, and `ocr` through `UNAVAILABLE_PROVIDERS`.
- `stages_json` is returned by the camera recipe endpoint but is not executed by the standalone runtime.
- The runtime accepts only `mock` and `onnx` providers and the inspection subprocess contract carries one model artifact.
- Station and camera configuration are free-form JSON; there is no calibration or lens-geometry entity.
- Inspection results persist detections and rule outcomes but no calibration/model snapshot.
- Tesseract 5.5 is available as a system executable. No Python OCR package or production anomaly/segmentation model artifacts are present.
- Existing uncommitted worktree changes must be preserved. No competing inference service or persistence framework is desired.

## Capability map

| Module id | Responsibility | Depends on |
|---|---|---|
| `calibration` | Versioned station/camera/lens geometry, calibration method, uncertainty, approval, and checksum | — |
| `measurement` | Calibrated pixel-to-physical measurement and uncertainty propagation | `calibration` |
| `ocr` | Real OCR engine execution, bounded execution, text confidence handling | — |
| `anomaly-segmentation` | Approved ONNX artifact execution with explicit preprocessing and output postprocessing | model registry/artifact delivery |
| `results-recipes` | Persist calibration/model lineage with each result and gate recipe stages on task validation | `calibration`, `measurement`, `ocr`, `anomaly-segmentation` |

Build order: `calibration` → `measurement`, `ocr`, `anomaly-segmentation` → `results-recipes`.

## Approaches considered

1. **Selected: extend the existing runtime with validated stages and a calibration registry.** Add a stage manifest and multiple artifact delivery to the existing subprocess boundary, explicit calibration records, and fail-closed recipe validation. This preserves the current deployment model and gives each task an independent contract.
2. **JSON-only calibration with phased rollout.** Store calibration in existing station/recipe JSON and enable measurement/OCR first. This is smaller but weakens lineage and leaves anomaly/segmentation incomplete.
3. **Separate advanced inference services.** Use sidecar OCR/model services for isolation. This adds competing infrastructure and deployment complexity contrary to the repository guidance.

## Proposed design

### 1. Calibration registry

Create versioned calibration records tied to a station and, when applicable, a camera and lens geometry. A record must include:

- stable calibration version and approval/status;
- station, camera, and lens identifiers or an explicit station-level scope;
- geometry required by the measurement algorithm (for example, pinhole intrinsics, distortion, pixel size, working distance, and units);
- calibration method and uncertainty model, including scale and covariance or an equivalent bounded uncertainty representation;
- source artifact checksum and creation metadata.

Measurement execution must reject missing, expired, unapproved, mismatched, or invalid calibration. Calibration identity and an immutable snapshot/checksum must be available to the runtime and result writer.

### 2. Runtime stage contract

Extend the existing runtime boundary rather than introducing sidecar services. A recipe stage will declare its provider, approved model/calibration versions, artifact references, and task-specific preprocessing/postprocessing options. The backend will validate and deliver the required artifacts and calibration snapshot to the runtime in a bounded manifest.

Each provider will have a separately validated adapter:

- **Measurement:** calibrated geometric measurement with units and uncertainty propagation; no pixel-only or uncalibrated result is accepted.
- **OCR:** real Tesseract execution with bounded timeout, engine/version metadata, confidence thresholds, and explicit handling of low-confidence or empty text.
- **Anomaly and segmentation:** approved ONNX artifacts with explicit input/output signatures, preprocessing, and postprocessing. Synthetic test graphs may be used only as test fixtures; they are not production models.

Provider failures, invalid artifacts, missing calibration, and invalid outputs produce `ERROR`; they never silently produce `PASS` or a heuristic result.

### 3. Result lineage

Persist explicit nullable columns on `crystal_inspection_results`: `calibration_version_id`, `calibration_checksum`, `model_version_id`, and `model_checksum`. The normalized calibration registry retains the full geometry and uncertainty; each result references the exact calibration version and checksum, as well as the model version and checksum. Add an Alembic migration and preserve backward-compatible handling for legacy results with null lineage columns.

### 4. Gold fixtures and recipe enablement

Add versioned, hashed gold-image fixtures and reference outputs for each task, including valid, invalid, low-confidence, and boundary cases. Tests must execute the real adapter or real test artifact, not a mock substituted for production behavior.

Recipe stages remain disabled until a task-specific validation manifest confirms:

- the required model/calibration versions are approved and lineage matches;
- gold tests pass with documented tolerances;
- invalid inputs and failure cases produce `ERROR` rather than a quality decision;
- create, publish, activate, and rollback all revalidate stored stage configuration.

Production recipe enablement requires real approved artifacts and calibration; test-only fixtures do not enable production recipes.

## Testing and validation strategy

- Unit tests for contracts, calibration validation, uncertainty propagation, OCR confidence handling, model signatures, and malformed outputs.
- Gold-image integration tests for measurement, OCR, anomaly, and segmentation with fixed inputs and reference results.
- Backend integration tests for result lineage persistence and all recipe enablement transitions.
- Focused Ruff, formatting, API contract, and relevant runtime/backend test cohorts; no repository-wide suite for isolated changes.

## Boundaries

- Always: test first for behavior changes, preserve existing work, fail closed on missing/invalid artifacts or calibration, and keep ERROR separate from FAIL/PASS.
- Ask first: database schema changes, new dependencies, production model artifacts, and enabling any recipe stage.
- Never: substitute mocks/heuristics for production algorithms, enable a stage solely because its placeholder was removed, or commit secrets/model artifacts without approval.

## Success criteria

- Each advanced provider has a real, separately tested implementation and explicit contracts.
- Measurement results include calibrated values, units, uncertainty, and calibration lineage.
- OCR results include real engine output and confidence handling.
- Anomaly/segmentation results use approved artifacts and documented preprocessing/postprocessing.
- Every advanced result stores calibration and model version lineage.
- Gold fixtures pass before any corresponding recipe stage can be enabled; invalid configurations remain blocked at every recipe transition.

## Open questions for design approval

1. Approve the normalized calibration registry plus the explicit result lineage columns and migration approach requested in the revision.
2. Confirm that production anomaly/segmentation stages remain disabled until real approved model artifacts are registered, while test-only gold graphs/fixtures are used for validation.
3. Confirm the pinhole/geometry calibration model as the initial measurement contract, or identify the geometry that must be supported instead.
