"""Celery entrypoints for crystal model evaluation jobs."""

from __future__ import annotations

from typing import Any

from backend.modules.crystal.evaluation.schemas import (
    EvaluationArtifactLink,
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
