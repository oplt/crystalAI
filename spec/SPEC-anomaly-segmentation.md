# Spec: Anomaly and Segmentation — V1

## Objective
Replace anomaly and segmentation placeholders with separately validated adapters for approved ONNX artifacts, including explicit preprocessing, output signatures, postprocessing, and model lineage.

## Commands
- Runtime tests: `services/crystal-runtime/.venv/bin/python -m pytest services/crystal-runtime/tests/test_anomaly_segmentation.py services/crystal-runtime/tests/test_reference_models.py`
- Backend artifact tests: `backend/.venv/bin/python -m pytest backend/tests/unit/crystal/test_artifact_validation.py`
- Ruff: use the runtime/backend configurations on changed files.

## Project Structure
- `services/crystal-runtime/src/crystal_runtime/providers/`: anomaly and segmentation adapters.
- `services/crystal-runtime/src/crystal_runtime/preprocessing/` and `postprocessing/`: task-specific tensor/mask handling.
- `tests/fixtures/crystal/`: versioned gold images, test-only ONNX graphs, hashes, and reference outputs.
- Backend model-registry tests for approved artifact contracts and lineage.

## Code Style
Declare the expected artifact signature and reject unsupported layouts instead of guessing.
```python
if output_signature != expected_signature:
    raise UnsupportedModelFormatError(...)
```

## Testing Strategy
Execute real ONNX Runtime against small test graphs and fixed gold images. Cover valid anomaly scores/masks, empty masks, corrupt artifacts, invalid signatures, preprocessing mismatches, out-of-bounds outputs, and model version/checksum lineage. Production recipes require separately approved real artifacts.

## Boundaries
- Always: validate artifact approval/checksum and task-specific input/output contracts.
- Ask first: production model artifacts, new dependencies, or changes to supported signatures.
- Never: substitute heuristic anomaly/segmentation output for a missing model or turn failure into `PASS`.

## Success Criteria
Anomaly and segmentation results use approved artifacts, documented preprocessing/postprocessing, and persisted model version/checksum; invalid artifacts or outputs produce `ERROR`.

## Out of Scope (Deferred)
Model training, automatic artifact conversion, and unsupported raw multiscale/segmentation export guesses.

## Open Questions
Exact anomaly and mask tensor signatures will be fixed in the implementation plan and validated by the artifact registry.
