from dataclasses import dataclass
from typing import Any

from backend.core.config import settings


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    status: str
    detail: str


def production_readiness() -> dict[str, Any]:
    """Return truthful, hardware-independent production-readiness evidence.

    No hardware or external industrial connection is assumed ready merely
    because application code is installed.
    """
    checks = [
        ReadinessCheck(
            "tenant_authorization",
            "implemented",
            "Explicit owner/editor/viewer membership controls the shared Crystal workspace.",
        ),
        ReadinessCheck(
            "runtime_authentication",
            "implemented",
            "Runtime cameras use hashed bearer credentials.",
        ),
        ReadinessCheck(
            "image_validation",
            "implemented",
            "Extension, MIME type, signatures and size are bounded.",
        ),
        ReadinessCheck(
            "model_validation",
            "implemented",
            "ONNX artifacts use isolated validation and approval states.",
        ),
        ReadinessCheck(
            "queue_recovery", "implemented", "Stale leases and queued inspections are recovered."
        ),
        ReadinessCheck(
            "traceability",
            "implemented",
            "Inspection records persist model, recipe, station and deployment versions.",
        ),
        ReadinessCheck(
            "evidence_retention",
            "configured" if settings.CRYSTAL_EVIDENCE_RETENTION_DAYS else "missing",
            f"{settings.CRYSTAL_EVIDENCE_RETENTION_DAYS} day default retention.",
        ),
        ReadinessCheck(
            "hardware_benchmarks",
            "unvalidated",
            "Run the Crystal benchmark script on target hardware.",
        ),
        ReadinessCheck(
            "gpu_profile", "unvalidated", "No production GPU or industrial PLC has been assumed."
        ),
        ReadinessCheck(
            "offline_buffer_replay",
            "implemented",
            "Runtime events and industrial deliveries persist durable replay state.",
        ),
    ]
    failing = [item.name for item in checks if item.status in {"missing", "error"}]
    unvalidated = [item.name for item in checks if item.status == "unvalidated"]
    return {
        "status": "unvalidated" if unvalidated or failing else "hardened",
        "checks": [item.__dict__ for item in checks],
        "failing": failing,
        "unvalidated": unvalidated,
    }
