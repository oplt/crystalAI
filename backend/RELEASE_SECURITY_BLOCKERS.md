# Security release blocker (2026-12-26)

## Pillow CVE-2026-137940

The locked `pillow==13.0.0` is affected by [GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9). A crafted mode-I TIFF can crash a process when `ImageMath` divides or takes a modulo by `-1`. The advisory names 13.1.0 as patched, but PyPI does not publish 13.1.0 as of 2026-12-26. `pip-audit --strict` therefore has no available fix and remains a release gate failure.

Do not pass untrusted images to Pillow `ImageMath` division or modulo. The repository has no direct `ImageMath` call, but the optional PDF/OCR dependency graph installs Pillow and third-party paths may use it. Keep the affected OCR/PDF and training profiles out of production release until Pillow 13.1.0 or a verified patched release is available, the lockfile is updated, the full exported dependency audit passes, and those profiles are rebuilt. Do not ignore or suppress this advisory in the audit.

## AI batch training image

The enabled Compose `worker-ai-batch` image builds, but a probe inside the image reports both `torch` and `ultralytics` absent. `backend/modules/crystal/training/local_trainer.py` requires both for local training. The profile therefore cannot be released for local training. Add a locked training dependency profile and install it in that image, then rebuild the exact Compose target and run a representative training job before enabling it. An image build alone does not clear this blocker.
