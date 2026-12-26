# Spec: Results and Recipes — V1

## Objective
Persist calibration and model version lineage with every advanced result and enable recipe stages only after task-specific gold validation and approved artifact/calibration checks.

## Commands
- Backend integration: `backend/.venv/bin/python -m pytest backend/tests/integration/crystal/test_inspection_accuracy.py backend/tests/unit/crystal/test_advanced_provider_safety.py`
- Frontend contract sync when schemas change: `npm --prefix frontend run api:generate:all` and `npm --prefix frontend run api:check`
- Backend/frontend type and lint checks for changed files.

## Project Structure
- `backend/modules/crystal/inspections/`: result lineage models, schemas, repository, and service persistence.
- `backend/modules/crystal/recipes/`: validated stage manifests and create/publish/activate/rollback gates.
- `backend/alembic/versions/`: additive lineage migration.
- `services/crystal-runtime/src/crystal_runtime/pipeline/`: validated stage execution and result lineage propagation.
- Gold fixture manifests and backend/runtime integration tests.

## Code Style
Keep lineage immutable and explicit at the persistence and runtime boundaries; revalidate stored stage configuration at every enablement transition.
```python
result.calibration_version_id = calibration.id
result.calibration_checksum = calibration.checksum
result.model_version_id = model.id
result.model_checksum = model.checksum
```

## Testing Strategy
Integration-test explicit lineage columns, legacy-result compatibility with null columns, missing/mismatched lineage, gold-test gating, and every recipe transition. Verify invalid stages cannot be enabled and runtime failure remains `ERROR`.

## Boundaries
- Always: preserve tenant isolation, immutable lineage, and fail-closed recipe validation.
- Ask first: database migration, OpenAPI changes, production artifacts, and recipe enablement.
- Never: enable a provider merely because its placeholder was removed or persist results without required lineage.

## Success Criteria
Every advanced result stores calibration and model version/checksum; all recipe transitions require the relevant gold validation and approved artifacts/calibration; invalid configurations remain blocked.

## Out of Scope (Deferred)
Automatic production recipe enablement, sidecar services, and training new production models.

## Open Questions
The explicit result columns are `calibration_version_id`, `calibration_checksum`, `model_version_id`, and `model_checksum`; the stage-manifest API shape will be settled in the implementation plan.
