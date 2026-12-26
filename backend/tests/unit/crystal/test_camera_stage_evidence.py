import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.crystal.cameras.schemas import RuntimeEventRequest
from backend.modules.crystal.cameras.service import CameraService, _result_values
from fastapi import HTTPException


def _event(*, rule_evaluation=None, stage_results=None, lineage=None) -> RuntimeEventRequest:
    result = {
        "model_id": "model-1",
        "model_version": "v1",
        "image_width": 8,
        "image_height": 4,
        "detections": [],
    }
    if rule_evaluation is not None:
        result["rule_evaluation"] = rule_evaluation
    if stage_results is not None:
        result["stage_results"] = stage_results
    if lineage is not None:
        result["lineage"] = lineage
    return RuntimeEventRequest.model_validate(
        {
            "event_id": "event-1",
            "frame_number": 1,
            "acquired_at": datetime.now(UTC),
            "result": result,
            "health": {
                "status": "running",
                "frames_acquired": 1,
                "frames_inferred": 1,
                "frames_dropped": 0,
                "missed_triggers": 0,
                "trigger_timeouts": 0,
                "fps": 1,
            },
        }
    )


def test_missing_camera_rule_evaluation_is_error_not_pass() -> None:
    values = _result_values(_event())

    assert values["decision"].value == "ERROR"
    assert values["error_message"]


@pytest.mark.asyncio
async def test_camera_does_not_persist_pass_without_rule_evidence() -> None:
    repo = SimpleNamespace(
        save_result=AsyncMock(return_value=SimpleNamespace()),
        mark_failed=AsyncMock(),
        mark_completed=AsyncMock(),
    )
    service = CameraService(AsyncMock(), inspection_repo=repo)
    inspection = SimpleNamespace(id="inspection-1", rules_json=[], attempt_count=1)

    await service._save_runtime_result(inspection, _event())

    assert repo.save_result.await_args.kwargs["decision"] == "ERROR"
    repo.mark_failed.assert_awaited_once()
    repo.mark_completed.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_camera_event_without_preview_is_rejected(monkeypatch) -> None:
    service = CameraService(AsyncMock())
    monkeypatch.setattr(service, "_load_event_inspection", AsyncMock(return_value=None))
    monkeypatch.setattr(
        service,
        "_event_context",
        AsyncMock(return_value=(SimpleNamespace(), None, SimpleNamespace(), None, None)),
    )

    with pytest.raises(HTTPException) as error:
        await service._prepare_event_inspection(SimpleNamespace(), _event(), None)

    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_camera_forwards_admitted_stage_manifest(monkeypatch) -> None:
    repo = SimpleNamespace(
        save_result=AsyncMock(return_value=SimpleNamespace()),
        mark_failed=AsyncMock(),
        mark_completed=AsyncMock(),
    )
    service = CameraService(AsyncMock(), inspection_repo=repo)
    inspection = SimpleNamespace(id="inspection-1", rules_json=[], attempt_count=1)
    manifest = {"stages": [{"provider": "ocr", "options": {}}]}
    builder = AsyncMock(return_value=manifest)
    stage_results = [
        {
            "provider": "ocr",
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "ocr",
                    "confidence": 0.9,
                    "bbox": [0.0, 0.0, 1.0, 1.0],
                    "text": "label",
                    "text_confidence": 0.9,
                }
            ],
            "ocr": [
                {
                    "text": "label",
                    "confidence": 0.9,
                    "engine": "tesseract",
                    "engine_version": "5.3.0",
                    "language": "eng",
                    "accepted": True,
                    "confidence_threshold": 0.5,
                }
            ],
        }
    ]
    lineage = {"stages": stage_results}
    monkeypatch.setattr(
        "backend.modules.crystal.cameras.service.build_recipe_stage_manifest", builder
    )
    event = _event(
        rule_evaluation={"decision": "PASS", "results": []},
        stage_results=stage_results,
        lineage=lineage,
    )

    await service._save_runtime_result(
        inspection,
        event,
        model_version=SimpleNamespace(),
        recipe_version=SimpleNamespace(),
    )

    builder.assert_awaited_once()
    saved = repo.save_result.await_args.kwargs
    assert saved["stage_manifest"] is manifest
    assert saved["stage_results_json"][0]["provider"] == "ocr"
    assert saved["stage_results_json"][0]["ocr"][0]["text"] == "label"
    assert saved["lineage_json"]["stages"][0]["provider"] == "ocr"


@pytest.mark.asyncio
async def test_camera_recipe_stages_require_manifest_context() -> None:
    repo = SimpleNamespace(
        save_result=AsyncMock(return_value=SimpleNamespace()),
        mark_failed=AsyncMock(),
        mark_completed=AsyncMock(),
    )
    service = CameraService(AsyncMock(), inspection_repo=repo)
    inspection = SimpleNamespace(
        id="inspection-1",
        rules_json=[],
        attempt_count=1,
        recipe_version_id="recipe-1",
    )
    recipe = SimpleNamespace(stages_json=[{"provider": "ocr", "options": {}}])

    with pytest.raises(HTTPException) as error:
        await service._save_runtime_result(
            inspection,
            _event(rule_evaluation={"decision": "PASS", "results": []}),
            model_version=None,
            recipe_version=recipe,
        )

    assert error.value.status_code == 409
    repo.save_result.assert_not_awaited()


@pytest.mark.asyncio
async def test_attached_inspection_preview_checksum_is_enforced(monkeypatch) -> None:
    service = CameraService(AsyncMock())
    inspection = SimpleNamespace(image_checksum=hashlib.sha256(b"different-image").hexdigest())
    monkeypatch.setattr(service, "_load_event_inspection", AsyncMock(return_value=inspection))
    monkeypatch.setattr(
        service,
        "_event_context",
        AsyncMock(return_value=(SimpleNamespace(), None, SimpleNamespace(), None, None)),
    )

    with pytest.raises(HTTPException) as error:
        await service._prepare_event_inspection(SimpleNamespace(), _event(), b"actual-image")

    assert error.value.status_code == 409
