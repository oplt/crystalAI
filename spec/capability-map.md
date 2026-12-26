# Capability Map: Advanced Vision Providers

Status: revised for approval with `docs/superpowers/specs/2026-12-26-advanced-vision-design.md`.

| Module id | Responsibility | Depends on |
|---|---|---|
| `calibration` | Versioned station/camera/lens geometry, uncertainty, approval, and checksum | — |
| `measurement` | Calibrated geometric measurement and uncertainty propagation | `calibration` |
| `ocr` | Real OCR engine execution and confidence handling | — |
| `anomaly-segmentation` | Approved ONNX artifact execution with explicit preprocessing/postprocessing | model registry/artifact delivery |
| `results-recipes` | Persist result lineage and gate recipe stages on task validation | all preceding modules |

Build order: `calibration` → `measurement`, `ocr`, `anomaly-segmentation` → `results-recipes`.

Module specifications are `SPEC-<module-id>.md` in this directory. Production recipe enablement remains blocked until the relevant module’s gold tests and approved artifacts/calibration pass.
