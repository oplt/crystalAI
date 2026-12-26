# Spec: Calibration — V1

## Objective
Provide versioned, approved calibration records tied to station, camera, and lens geometry, including uncertainty and checksum lineage for measurement and result persistence.

## Commands
- Backend tests: `backend/.venv/bin/python -m pytest backend/tests/unit/crystal backend/tests/integration/crystal`
- Lint: `backend/.venv/bin/ruff check <changed-paths>`
- Disposable PostgreSQL integration: use the repository’s isolated PostgreSQL test setup.

## Project Structure
- `backend/modules/crystal/calibration/`: models, schemas, repository, service, and routes following existing module conventions.
- `backend/alembic/versions/`: additive migration for calibration records.
- `backend/tests/unit/crystal/` and `backend/tests/integration/crystal/`: validation and persistence tests.

## Code Style
Use typed Pydantic schemas and async SQLAlchemy repositories; keep geometry and uncertainty explicit rather than hiding them in untyped JSON.
```python
class CalibrationGeometry(BaseModel):
    pixel_size_mm: float = Field(gt=0)
    working_distance_mm: float = Field(gt=0)
```

## Testing Strategy
Unit-test scope, geometry, uncertainty, approval, and checksum validation. Integration-test immutable versions, station/camera/lens matching, migration, and explicit result lineage column references.

## Boundaries
- Always: validate ownership/tenancy, preserve immutable versions, and fail closed on invalid calibration.
- Ask first: database schema, new dependencies, and production calibration data.
- Never: accept uncalibrated measurement or silently substitute another station/camera/lens geometry.

## Success Criteria
Approved calibration versions carry station/camera/lens scope, geometry, uncertainty, and checksum; measurement and result code can resolve the exact version without ambiguity.

## Out of Scope (Deferred)
Arbitrary non-pinhole geometries and automatic calibration training are deferred.

## Open Questions
Exact route shapes and persistence column layout are settled in the implementation plan.
