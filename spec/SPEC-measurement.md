# Spec: Measurement — V1

## Objective
Replace the measurement placeholder with a real calibrated geometric algorithm that returns physical values, units, uncertainty, and calibration lineage.

## Commands
- Runtime tests: `services/crystal-runtime/.venv/bin/python -m pytest services/crystal-runtime/tests`
- Backend contract tests: `backend/.venv/bin/python -m pytest backend/tests/unit/crystal/inspections`
- Ruff: use each project’s configured Ruff binary on changed files.

## Project Structure
- `services/crystal-runtime/src/crystal_runtime/providers/`: measurement adapter and calibration snapshot contract.
- `services/crystal-runtime/src/crystal_runtime/postprocessing/`: measurement conversion and uncertainty handling where appropriate.
- `tests/fixtures/crystal/`: versioned gold images, calibration fixtures, manifests, and reference measurements.
- Runtime/backend tests for valid, invalid, and boundary cases.

## Code Style
Keep calibration geometry typed and deterministic; use OpenCV/NumPy for the real geometric computation and never return an uncalibrated pixel value as a physical measurement.
```python
measurement = calibrate_distance(points_px, calibration, roi)
```

## Testing Strategy
Use fixed gold images with known target geometry and reference distances. Test uncertainty propagation, units, ROI boundaries, missing/mismatched calibration, invalid geometry, and malformed detections. Gold fixtures are test-only and do not enable production recipes by themselves.

## Boundaries
- Always: require approved matching calibration and propagate uncertainty.
- Ask first: changes to the initial pinhole/geometry contract or new dependencies.
- Never: substitute heuristic measurements for missing calibration or hide uncertainty.

## Success Criteria
Measurement results contain physical value, unit, uncertainty, and calibration version/checksum; invalid calibration or geometry produces `ERROR`, never `PASS`.

## Out of Scope (Deferred)
Non-planar/multi-view reconstruction and automated calibration target training.

## Open Questions
The exact ROI/point-selection contract will be fixed in the implementation plan using the gold fixtures.
