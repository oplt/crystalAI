"""Celery entrypoints for crystal model evaluation jobs."""

from __future__ import annotations

from typing import Any

from backend.modules.crystal.evaluation.schemas import (
    EvaluationArtifactLink,
    EvaluationReport,
    PromotionDecision,
    PromotionPolicy,
)
from backend.modules.crystal.evaluation.service import (
    evaluate_promotion_policy,
    run_evaluation,
)


def execute_evaluation_job(
    *,
    link_payload: dict[str, Any],
    inputs: dict[str, Any],
    policy_payload: dict[str, Any] | None = None,
    evidence_kind: str = "held_out_evaluation",
) -> dict[str, Any]:
    """Run one deterministic, artifact-linked evaluation job and optional promotion check."""
    link = EvaluationArtifactLink.model_validate(link_payload)
    report = run_evaluation(link=link, inputs=inputs, evidence_kind=evidence_kind)
    result: dict[str, Any] = {"report": report.model_dump(mode="json")}
    if policy_payload is not None:
        policy = PromotionPolicy.model_validate(policy_payload)
        result["promotion"] = evaluate_promotion_policy(report, policy).model_dump(mode="json")
    return result


def persist_evaluation_job_result(
    *,
    model_version_id: str,
    report_payload: dict[str, Any],
    promotion_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """Persist one completed evaluation report on its linked model version."""
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.crystal.evaluation import service as evaluation_service  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    report = EvaluationReport.model_validate(report_payload)
    promotion = (
        PromotionDecision.model_validate(promotion_payload)
        if promotion_payload is not None
        else None
    )

    async def persist() -> dict[str, Any]:
        async with SessionLocal() as db:
            await evaluation_service.record_model_version_evaluation(
                db,
                model_version_id=model_version_id,
                report=report,
                promotion=promotion,
            )
            return {"report_checksum": report.report_checksum, "promotion": promotion_payload}

    return run_async_in_sync_context(persist())


def execute_and_persist_evaluation_job(
    *,
    model_version_id: str,
    link_payload: dict[str, Any],
    inputs: dict[str, Any],
    policy_payload: dict[str, Any] | None = None,
    evidence_kind: str = "held_out_evaluation",
) -> dict[str, Any]:
    """Execute an evaluation job and durably record its promotion evidence."""
    outcome = execute_evaluation_job(
        link_payload=link_payload,
        inputs=inputs,
        policy_payload=policy_payload,
        evidence_kind=evidence_kind,
    )
    persisted = persist_evaluation_job_result(
        model_version_id=model_version_id,
        report_payload=outcome["report"],
        promotion_payload=outcome.get("promotion"),
    )
    return {"report": outcome["report"], "promotion": outcome.get("promotion"), **persisted}


async def queue_evaluation(
    *,
    model_version_id: str,
    link: EvaluationArtifactLink,
    inputs: dict[str, Any],
    policy: PromotionPolicy | None = None,
    evidence_kind: str = "held_out_evaluation",
) -> None:
    """Publish an evaluation job to the AI-batch queue for durable execution."""
    from backend.core.config import settings  # noqa: PLC0415
    from backend.workers.async_dispatch import dispatch_background_job, resolve_celery_task  # noqa: PLC0415

    payload = {
        "model_version_id": model_version_id,
        "link_payload": link.model_dump(mode="json"),
        "inputs": inputs,
        "policy_payload": policy.model_dump(mode="json") if policy else None,
        "evidence_kind": evidence_kind,
    }
    await dispatch_background_job(
        target=execute_and_persist_evaluation_job,
        kwargs=payload,
        celery_task=resolve_celery_task("run_crystal_evaluation_task"),
        celery_kwargs=payload,
        queue=settings.CELERY_AI_BATCH_QUEUE,
        job_name="crystal-evaluation",
    )
