"""Evaluation evidence persistence and promotion-policy approval gating."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.evaluation import service as evaluation_service
from backend.modules.crystal.evaluation.schemas import (
    EvaluationArtifactLink,
    EvaluationReport,
    PromotionDecision,
    PromotionPolicy,
)
from backend.modules.crystal.model_registry import service as registry_service
from backend.workers.crystal import evaluation as worker_evaluation
from fastapi import HTTPException

MODEL_CHECKSUM = "a" * 64
DATASET_CHECKSUM = "b" * 64


def _link(*, model_checksum: str = MODEL_CHECKSUM) -> EvaluationArtifactLink:
    return EvaluationArtifactLink(
        model_version_id="version-1",
        model_checksum=model_checksum,
        dataset_version_id="dataset-version-1",
        dataset_checksum=DATASET_CHECKSUM,
        task_type="detection",
        seed=42,
    )


def _report(*, model_checksum: str = MODEL_CHECKSUM, evidence: str = "held_out_evaluation"):
    return evaluation_service.run_evaluation(
        link=_link(model_checksum=model_checksum),
        inputs={
            "gt_boxes": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
            "pred_boxes": [
                {"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2, "score": 0.9}
            ],
            "ground_truth_pass": [True, False],
            "predicted_pass": [True, False],
        },
        evidence_kind=evidence,
    )


def _version(*, status: str = "ready", provenance: dict | None = None):
    return SimpleNamespace(
        id="version-1",
        status=status,
        checksum=MODEL_CHECKSUM,
        provenance_json=provenance if provenance is not None else {},
    )


def _db(*, dataset_linked: bool = True):
    return SimpleNamespace(
        scalar=AsyncMock(return_value=dataset_linked),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )


def _install_record(monkeypatch, entity, *, dataset_linked: bool = True):
    monkeypatch.setattr(evaluation_service, "workspace_get", AsyncMock(return_value=entity))
    return _db(dataset_linked=dataset_linked)


@pytest.mark.asyncio
async def test_record_persists_checksum_bound_evidence(monkeypatch):
    entity = _version()
    db = _install_record(monkeypatch, entity)
    report = _report()
    promotion = PromotionDecision(approved=True, reasons=[])

    recorded = await evaluation_service.record_model_version_evaluation(
        db,
        model_version_id="version-1",
        report=report,
        promotion=promotion,
    )

    assert recorded["promotion"]["approved"] is True
    assert (
        entity.provenance_json["evaluation"]["report"]["report_checksum"] == report.report_checksum
    )
    assert db.commit.await_count == 1
    stored = evaluation_service.stored_evaluation(entity)
    assert stored is not None
    stored_report, stored_promotion = stored
    assert stored_report.report_checksum == report.report_checksum
    assert stored_promotion.approved is True
    assert evaluation_service.evaluation_summary(entity)["evaluation_promotion_approved"] is True


@pytest.mark.asyncio
async def test_record_rejects_artifact_checksum_mismatch(monkeypatch):
    entity = _version()
    db = _install_record(monkeypatch, entity)

    with pytest.raises(HTTPException) as error:
        await evaluation_service.record_model_version_evaluation(
            db,
            model_version_id="version-1",
            report=_report(model_checksum="c" * 64),
        )

    assert error.value.status_code == 409
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_rejects_unlinked_dataset_version(monkeypatch):
    entity = _version()
    db = _install_record(monkeypatch, entity, dataset_linked=False)
    report = _report()

    with pytest.raises(HTTPException) as error:
        await evaluation_service.record_model_version_evaluation(
            db,
            model_version_id="version-1",
            report=report,
        )

    assert error.value.status_code == 409
    assert "dataset linkage" in error.value.detail
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_rejects_terminal_model_versions(monkeypatch):
    entity = _version(status="rejected")
    db = _install_record(monkeypatch, entity)

    with pytest.raises(HTTPException) as error:
        await evaluation_service.record_model_version_evaluation(
            db,
            model_version_id="version-1",
            report=_report(),
        )

    assert error.value.status_code == 409
    db.commit.assert_not_awaited()


def test_approval_gate_is_inactive_without_configured_policy(monkeypatch):
    monkeypatch.setattr(
        evaluation_service,
        "settings",
        SimpleNamespace(CRYSTAL_MODEL_APPROVAL_REQUIRES_EVALUATION=False),
    )
    evaluation_service.require_evaluation_for_approval(_version())


def test_approval_gate_requires_recorded_held_out_evaluation(monkeypatch):
    monkeypatch.setattr(
        evaluation_service,
        "settings",
        SimpleNamespace(CRYSTAL_MODEL_APPROVAL_REQUIRES_EVALUATION=True),
    )

    with pytest.raises(HTTPException) as missing:
        evaluation_service.require_evaluation_for_approval(_version())
    assert "held-out evaluation" in missing.value.detail

    fixture_entity = _version(
        provenance={
            "evaluation": {
                "report": _report(evidence="software_test_fixture").model_dump(mode="json"),
                "promotion": PromotionDecision(approved=True).model_dump(mode="json"),
                "recorded_at": "2026-12-26T00:00:00+00:00",
            }
        }
    )
    with pytest.raises(HTTPException) as fixture_error:
        evaluation_service.require_evaluation_for_approval(fixture_entity)
    assert "software test fixture" in fixture_error.value.detail

    stale_entity = _version(
        provenance={
            "evaluation": {
                "report": _report(model_checksum="d" * 64).model_dump(mode="json"),
                "promotion": PromotionDecision(approved=True).model_dump(mode="json"),
                "recorded_at": "2026-12-26T00:00:00+00:00",
            }
        }
    )
    with pytest.raises(HTTPException) as stale:
        evaluation_service.require_evaluation_for_approval(stale_entity)
    assert "artifact checksum" in stale.value.detail

    approved_entity = _version(
        provenance={
            "evaluation": {
                "report": _report().model_dump(mode="json"),
                "promotion": PromotionDecision(approved=True).model_dump(mode="json"),
                "recorded_at": "2026-12-26T00:00:00+00:00",
            }
        }
    )
    evaluation_service.require_evaluation_for_approval(approved_entity)

    failed_entity = _version(
        provenance={
            "evaluation": {
                "report": _report().model_dump(mode="json"),
                "promotion": PromotionDecision(
                    approved=False, reasons=["Metric 'detection.ap50' below minimum."]
                ).model_dump(mode="json"),
                "recorded_at": "2026-12-26T00:00:00+00:00",
            }
        }
    )
    with pytest.raises(HTTPException) as failed:
        evaluation_service.require_evaluation_for_approval(failed_entity)
    assert "promotion policy" in failed.value.detail


@pytest.mark.asyncio
async def test_registry_approval_enforces_evaluation_gate(monkeypatch):
    monkeypatch.setattr(
        evaluation_service,
        "settings",
        SimpleNamespace(CRYSTAL_MODEL_APPROVAL_REQUIRES_EVALUATION=True),
    )
    monkeypatch.setattr(
        registry_service,
        "settings",
        SimpleNamespace(
            CRYSTAL_MODEL_APPROVAL_REQUIRES_EVALUATION=True,
            CRYSTAL_MODEL_VALIDATION_LEASE_SECONDS=60,
        ),
    )

    async def update_status(_db, current, **values):
        for key, value in values.items():
            setattr(current, key, value)
        return current

    monkeypatch.setattr(registry_service, "_update_version_status", update_status)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    bare = _version(status="ready")
    monkeypatch.setattr(registry_service, "_get_authorized_version", AsyncMock(return_value=bare))
    with pytest.raises(HTTPException) as blocked:
        await registry_service.approve_model_version(db, user_id="user", version_id="version-1")
    assert blocked.value.status_code == 409
    db.commit.assert_not_awaited()

    evidenced = _version(
        status="ready",
        provenance={
            "evaluation": {
                "report": _report().model_dump(mode="json"),
                "promotion": PromotionDecision(approved=True).model_dump(mode="json"),
                "recorded_at": "2026-12-26T00:00:00+00:00",
            }
        },
    )
    monkeypatch.setattr(
        registry_service, "_get_authorized_version", AsyncMock(return_value=evidenced)
    )
    approved = await registry_service.approve_model_version(
        db, user_id="user", version_id="version-1"
    )
    assert approved.status == "approved"


def test_promotion_policy_rejects_missing_metric_thresholds():
    policy = PromotionPolicy(min_anomaly_image_auroc=0.9)
    decision = evaluation_service.evaluate_promotion_policy(_report(), policy)
    assert decision.approved is False
    assert any("anomaly.image_auroc" in reason for reason in decision.reasons)


def test_worker_execute_and_persist_records_promotion(monkeypatch):
    captured: dict = {}

    def fake_persist(**kwargs):
        captured.update(kwargs)
        return {"report_checksum": "recorded", "promotion": kwargs["promotion_payload"]}

    monkeypatch.setattr(worker_evaluation, "persist_evaluation_job_result", fake_persist)

    link_payload = _link().model_dump(mode="json")
    inputs = {
        "gt_boxes": [{"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2}],
        "pred_boxes": [
            {"class_id": 0, "x": 0.5, "y": 0.5, "width": 0.2, "height": 0.2, "score": 0.9}
        ],
    }
    policy_payload = PromotionPolicy(
        expected_model_checksum=MODEL_CHECKSUM,
        expected_dataset_checksum=DATASET_CHECKSUM,
        min_detection_ap50=0.5,
    ).model_dump(mode="json")

    result = worker_evaluation.execute_and_persist_evaluation_job(
        model_version_id="version-1",
        link_payload=link_payload,
        inputs=inputs,
        policy_payload=policy_payload,
    )

    assert captured["model_version_id"] == "version-1"
    assert captured["promotion_payload"]["approved"] is True
    assert result["report"]["link"]["model_version_id"] == "version-1"
    assert result["promotion"]["approved"] is True

    outcome = worker_evaluation.execute_evaluation_job(
        link_payload=link_payload,
        inputs=inputs,
        policy_payload=policy_payload,
    )
    assert outcome["promotion"]["approved"] is True
    assert EvaluationReport.model_validate(outcome["report"]).link.model_checksum == MODEL_CHECKSUM
