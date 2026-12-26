# Advanced Vision Tasks

- [x] **C1 — Calibration registry**
  - Acceptance: versioned station/camera/lens calibration records include geometry, uncertainty, approval, and checksum; invalid/mismatched records are rejected.
  - Verify: calibration unit tests and disposable PostgreSQL migration/persistence tests pass.
  - Files: `backend/modules/crystal/calibration/`, additive Alembic revision, calibration tests.

- [x] **M1 — Real measurement**
  - Acceptance: calibrated planar measurements return physical value, unit, uncertainty, and calibration lineage; invalid calibration/geometry returns `ERROR`.
  - Verify: fixed gold-image measurement tests and invalid-case tests pass.
  - Files: runtime measurement/calibration contracts, OpenCV measurement code, gold fixtures/tests.

- [x] **O1 — Real OCR**
  - Acceptance: Tesseract executes with bounded timeout and returns real text/confidence/engine metadata; low-confidence text cannot pass text rules; failures return `ERROR`.
  - Verify: real Tesseract gold-image and failure tests pass.
  - Files: runtime OCR adapter/config/contracts, gold fixtures/tests.

- [x] **A1 — Real anomaly and segmentation**
  - Acceptance: approved ONNX artifacts execute with explicit signatures and preprocessing/postprocessing; invalid artifacts/outputs return `ERROR` and lineage is retained.
  - Verify: real ONNX gold tests for valid, empty, corrupt, unsupported, and lineage cases pass.
  - Files: runtime anomaly/segmentation adapters, artifact contracts, test graphs/gold fixtures/tests.

- [x] **R1 — Runtime stage and artifact delivery**
  - Acceptance: validated stage manifests execute real providers with multiple approved artifacts; one-shot and continuous paths enforce checksum/lineage and never fall back to placeholders.
  - Verify: stage integration tests and continuous recipe tests pass.
  - Files: runtime pipeline/CLI/config/contracts, backend runtime artifact endpoint/client support, related tests.

- [ ] **P1 — Result lineage and recipe gates**
  - Acceptance: every advanced result stores explicit calibration/model lineage columns; create, publish, activate, and rollback revalidate stage eligibility; legacy results remain readable with null lineage.
  - Verify: result persistence and recipe transition integration tests pass; OpenAPI generation/check passes.
  - Files: inspection result models/schemas/repository/service, recipe validation/service, additive lineage-column migration, API artifacts/tests.

- [ ] **V1 — Final verification**
  - Acceptance: all affected focused tests and static checks pass, with remaining production-artifact blockers explicitly reported.
  - Verify: run the task-specific backend/runtime/PostgreSQL/Ruff/API/typecheck cohorts and review the final diff.
  - Files: no production files unless a regression requires a fix.
