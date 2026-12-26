# Implementation Plan: Advanced Vision Providers

Status: proposed for approval

## Decisions carried forward

- Use the existing backend and standalone runtime; do not add sidecar inference services.
- Add a versioned calibration registry with station/camera/lens scope, geometry, uncertainty, approval, and checksum.
- Use a pinhole/planar geometry contract for the initial measurement implementation, with explicit uncertainty propagation.
- Use real Tesseract execution for OCR and approved ONNX artifacts for anomaly/segmentation.
- Store explicit calibration and model lineage columns with each result, including calibration version/checksum and model version/checksum.
- Keep production recipe stages disabled until task-specific gold tests and approved artifacts/calibration pass.

## Dependency graph and order

1. `calibration`: schema, migration, validation, registry service/API, and tests.
2. `measurement`, `ocr`, and `anomaly-segmentation`: independent real adapters and gold fixtures; these can be implemented in parallel after calibration contracts exist.
3. Runtime stage manifest/execution and authenticated artifact delivery, including continuous recipes.
4. `results-recipes`: immutable result lineage, recipe revalidation, API/OpenAPI synchronization.
5. Focused backend/runtime integration and static validation.

## Implementation tasks

| Task | Scope | Verification checkpoint |
|---|---|---|
| C1 | Calibration models, schemas, migration, repository/service/API, and validation tests | Calibration unit tests and disposable PostgreSQL migration/persistence tests pass. |
| M1 | Measurement adapter, typed calibration snapshot, geometric conversion, uncertainty, gold fixtures/tests | Real gold-image measurement tests pass; invalid calibration produces `ERROR`. |
| O1 | Tesseract adapter, confidence/engine metadata, gold fixtures/tests | Real OCR gold tests pass; low confidence and engine failures cannot satisfy text rules. |
| A1 | Anomaly/segmentation adapters, explicit ONNX signatures, preprocessing/postprocessing, test graphs/gold fixtures | Real ONNX gold tests pass; corrupt/unsupported artifacts produce `ERROR`. |
| R1 | Runtime stage manifest, multiple artifact delivery, stage executor, continuous recipe support | Stage integration tests prove artifact checksum/lineage and no placeholder fallback. |
| P1 | Explicit result lineage columns/migration/API and recipe validation gates | Result lineage columns and all recipe transition tests pass; OpenAPI check passes. |
| V1 | Focused final validation and review | Relevant test cohorts, Ruff, API/type checks, and diff review are green. |

## Key design choices to confirm in this plan

- Result persistence will use additive nullable columns on `crystal_inspection_results`: `calibration_version_id`, `calibration_checksum`, `model_version_id`, and `model_checksum`. The calibration registry retains full geometry and uncertainty; legacy rows remain null.
- The runtime stage manifest will reference approved artifacts by version/checksum. One-shot inspection will materialize bounded temporary files; continuous runtime will fetch approved artifacts/calibration through an authenticated runtime endpoint and cache them by version.
- OCR will use Tesseract TSV output for confidence, a configurable executable/language/timeout, and a configurable confidence threshold. Low-confidence text will not satisfy text-validation rules; engine failure is `ERROR`.
- Anomaly will initially support one explicit float32 score tensor in `[0,1]`; segmentation will support one explicit float32 mask/probability tensor with declared spatial layout and thresholding. Unsupported signatures are rejected rather than inferred.
- Measurement will support calibrated planar point/edge distance in an ROI, with units and uncertainty; unsupported geometry is rejected.

## Risks and mitigations

- **Missing production models/calibration:** keep recipe gates closed and use clearly labeled test-only fixtures; never train or fabricate production artifacts implicitly.
- **Multiple artifact delivery:** validate checksums and bound manifest/download sizes; cache only by immutable version/checksum.
- **Calibration mismatch:** resolve station/camera/lens scope at execution and reject mismatches before inference.
- **OCR engine variability:** assert text and confidence constraints rather than brittle exact confidence values; record engine version.
- **Recipe bypass:** revalidate stored stages on create, publish, activate, and rollback, not only at API input.
- **Schema/API drift:** use additive migrations and run the required OpenAPI generation/check when contracts change.

## Verification

Run only affected cohorts: calibration/measurement/OCR/anomaly runtime tests, backend unit and disposable PostgreSQL integration tests, recipe safety tests, Ruff/format checks, and frontend API/type checks when schemas change. Do not run a repository-wide suite for these isolated changes.
