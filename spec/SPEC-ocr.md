# Spec: OCR — V1

## Objective
Replace the OCR placeholder with real Tesseract execution, bounded subprocess handling, engine metadata, and explicit confidence/empty-text behavior.

## Commands
- Runtime tests: `services/crystal-runtime/.venv/bin/python -m pytest services/crystal-runtime/tests/test_ocr.py services/crystal-runtime/tests/test_advanced_providers.py`
- Backend contract tests: `backend/.venv/bin/python -m pytest backend/tests/unit/crystal/inspections`
- Ruff: use the runtime Ruff configuration on changed files.

## Project Structure
- `services/crystal-runtime/src/crystal_runtime/providers/`: Tesseract adapter and OCR result contract.
- `tests/fixtures/crystal/`: versioned gold text images and reference text/confidence constraints.
- Runtime tests for engine execution, timeout, malformed output, confidence, and failure publication.

## Code Style
Invoke a fixed executable without a shell, with bounded input and timeout; parse structured OCR output rather than relying on placeholder text.
```python
completed = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
```

## Testing Strategy
Use real Tesseract gold images with known text. Test recognized text, low-confidence rejection/review behavior, empty output, corrupt images, engine failure, timeout, and engine/version lineage. Do not mock the engine in the gold integration path.

## Boundaries
- Always: bound execution and validate engine output/confidence.
- Ask first: new OCR dependencies, executable configuration, or production language data.
- Never: return placeholder text or turn engine failure into `PASS`.

## Success Criteria
OCR results contain real text, per-result confidence handling, engine/version metadata, and `ERROR` on execution or contract failure.

## Out of Scope (Deferred)
Custom OCR model training and non-Tesseract engine integrations.

## Open Questions
Confidence threshold defaults and language-pack requirements will be explicit in the implementation plan.
