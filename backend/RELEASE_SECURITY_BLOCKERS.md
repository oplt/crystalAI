# Security release blocker (2026-12-26)

## Pillow CVE-2026-137940

The locked `pillow==13.0.0` is affected by [GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9). A crafted mode-I TIFF can crash a process when `ImageMath` divides or takes a modulo by `-1`. The current GitHub advisory lists affected versions through 13.0.0 and no patched version. `pip-audit --strict` likewise reports no available fix, so the audit remains a release gate failure.

Do not pass untrusted images to Pillow `ImageMath` division or modulo. The repository has no direct `ImageMath` call, but the optional PDF/OCR and isolated training dependency graphs install Pillow. Keep affected profiles out of production release until the advisory identifies a patched version, the lockfiles are updated, the exported dependency audits pass, and the profiles are rebuilt. Do not ignore or suppress this advisory in the audit.

## AI batch training image

The enabled Compose `worker-ai-batch` image uses a separate locked environment
from the API/worker. The container validation workflow builds that exact target;
a successful build is packaging evidence only, not a representative training
run or clearance of the Pillow blocker above.

Local validation built the `worker-ai-batch` image and imported its locked
`torch==2.16.0+cpu` and `ultralytics==8.4.261` packages successfully. The
backend inference-worker image with runtime and OCR enabled also built and
reported ONNX, OCR, spool, and cache capabilities available under its non-root
user. These are packaging/capability smoke checks only; they do not exercise
GPU inference or perform a representative training run.
