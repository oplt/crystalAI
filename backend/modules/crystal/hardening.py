import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.config import settings


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    status: str
    detail: str
    eligible_for_production: bool = False


def production_readiness() -> dict[str, Any]:
    """Return truthful, hardware-independent production-readiness evidence.

    Code presence is tracked separately from production eligibility; no hardware,
    GPU, or external industrial PLC is assumed ready merely because code exists.
    """
    trainer_python = (getattr(settings, "CRYSTAL_TRAINING_PYTHON", "") or "").strip()
    weights_dir = (getattr(settings, "CRYSTAL_TRAINING_WEIGHTS_DIR", "") or "").strip()
    trainer_ready = bool(
        trainer_python
        and Path(trainer_python).is_file()
        and os.access(trainer_python, os.X_OK)
        and weights_dir
        and Path(weights_dir).is_dir()
    )

    checks = [
        ReadinessCheck(
            "tenant_authorization",
            "implemented",
            "Explicit owner/editor/viewer membership controls the shared Crystal workspace.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "runtime_authentication",
            "implemented",
            "Runtime cameras use hashed bearer credentials.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "image_validation",
            "implemented",
            "Extension, MIME type, signatures and size are bounded.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "model_validation",
            "implemented",
            "ONNX artifacts use isolated validation and approval states.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "queue_recovery",
            "implemented",
            "Stale leases and queued inspections are recovered.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "traceability",
            "implemented",
            "Inspection records persist model, recipe, station and deployment versions.",
            eligible_for_production=True,
        ),
        ReadinessCheck(
            "evidence_retention",
            "configured" if settings.CRYSTAL_EVIDENCE_RETENTION_DAYS else "missing",
            f"{settings.CRYSTAL_EVIDENCE_RETENTION_DAYS} day default retention.",
            eligible_for_production=bool(settings.CRYSTAL_EVIDENCE_RETENTION_DAYS),
        ),
        ReadinessCheck(
            "training_isolation",
            "configured" if trainer_ready else "unvalidated",
            (
                "Trainer interpreter and weights exist on the API host; "
                "ai-batch worker execution is unverified."
                if trainer_ready
                else (
                    "CRYSTAL_TRAINING_PYTHON and/or CRYSTAL_TRAINING_WEIGHTS_DIR "
                    "are not configured."
                )
            ),
            eligible_for_production=False,
        ),
        ReadinessCheck(
            "analytics_aggregates",
            "implemented",
            (
                "Server-side operational yield excludes review/error/pending and is backed by "
                "composite workspace/station/created_at indexes; production query plans on "
                "real volumes remain to be reviewed."
            ),
            eligible_for_production=False,
        ),
        ReadinessCheck(
            "robotics_simulation",
            "unvalidated",
            (
                "Simulation routes and persistence exist; physical picking and localization "
                "require validation."
            ),
            eligible_for_production=False,
        ),
        ReadinessCheck(
            "hardware_benchmarks",
            "unvalidated",
            "Run the Crystal benchmark script on target hardware.",
            eligible_for_production=False,
        ),
        ReadinessCheck(
            "gpu_profile",
            "unvalidated",
            "No production GPU or industrial PLC has been assumed.",
            eligible_for_production=False,
        ),
        ReadinessCheck(
            "offline_buffer_replay",
            "implemented",
            "Runtime events and industrial deliveries persist durable replay state.",
            eligible_for_production=True,
        ),
    ]
    failing = [item.name for item in checks if item.status in {"missing", "error"}]
    unvalidated = [
        item.name
        for item in checks
        if not item.eligible_for_production and item.name not in failing
    ]
    eligible = not failing and not unvalidated
    return {
        "status": "hardened" if eligible else "unvalidated",
        "eligible_for_production": eligible,
        "checks": [item.__dict__ for item in checks],
        "failing": failing,
        "unvalidated": unvalidated,
    }
