from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from backend.modules.crystal.inspections.models import CrystalInspection, ExecutionStatus
from backend.modules.crystal.inspections.repository import InspectionRepository
from backend.modules.crystal.inspections.schemas import StageLineageError


class _Db:
    def __init__(self, status: str, attempt_count: int) -> None:
        self.status = status
        self.attempt_count = attempt_count
        self.added = False

    async def execute(self, _statement):
        row = (self.status, self.attempt_count)
        return SimpleNamespace(one_or_none=lambda: row)

    async def scalar(self, _statement):
        return None

    def add(self, _entity) -> None:
        self.added = True

    async def flush(self) -> None:
        return None

    async def refresh(self, _entity) -> None:
        return None


def _inspection() -> CrystalInspection:
    return CrystalInspection(
        id="inspection-1",
        model_version_id="version-1",
        model_checksum="model-checksum",
        image_storage_key="image-key",
        image_checksum="checksum",
        rules_json=[],
        execution_status=ExecutionStatus.RUNNING.value,
        attempt_count=1,
        created_by_id="user-1",
        created_at=datetime.now(UTC),
    )


def _measurement_stage(calibration_checksum: str) -> dict:
    return {
        "provider": "measurement",
        "model_version_id": "version-1",
        "model_version": "v1",
        "model_checksum": "model-checksum",
        "calibration_version_id": "calibration-v3",
        "calibration_checksum": calibration_checksum,
        "detections": [
            {
                "class_id": 0,
                "class_name": "measurement",
                "confidence": 1.0,
                "bbox": [0.0, 0.0, 10.0, 10.0],
                "measurements": {
                    "edge_length": 1.0,
                    "edge_length_uncertainty": 0.1,
                    "edge_length_coverage_probability": 0.95,
                },
            }
        ],
        "measurements": [
            {
                "method": "edge_length",
                "value": 1.0,
                "unit": "mm",
                "uncertainty": 0.1,
                "coverage_probability": 0.95,
                "points_px": [[0.0, 0.0], [10.0, 0.0]],
                "roi": [0.0, 0.0, 10.0, 10.0],
                "calibration_version_id": "calibration-v3",
                "calibration_version": "3",
                "calibration_checksum": calibration_checksum,
                "station_id": "station-1",
            }
        ],
    }


@pytest.mark.asyncio
async def test_stale_attempt_cannot_save_result() -> None:
    db = _Db(ExecutionStatus.QUEUED.value, 2)
    inspection = _inspection()
    repository = InspectionRepository(db)

    result = await repository.save_result(
        inspection=inspection,
        decision="PASS",
        detections_json=[],
        rule_results_json=[],
    )

    assert result is None
    assert not db.added
    assert inspection.decision is None


@pytest.mark.asyncio
async def test_current_attempt_can_save_result() -> None:
    db = _Db(ExecutionStatus.RUNNING.value, 1)
    inspection = _inspection()
    repository = InspectionRepository(db)

    stage = _measurement_stage("calibration-checksum")
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-1",
        "recipe_checksum": "recipe-checksum",
        "model_id": "model-1",
        "model_version": "v1",
        "model_version_id": "version-1",
        "model_checksum": "model-checksum",
        "attempt_generation": 1,
        "transforms": [],
        "stages": [
            {
                "provider": "measurement",
                "calibration": {
                    "calibration_version_id": "calibration-v3",
                    "calibration_checksum": "calibration-checksum",
                    "version": "3",
                },
                "request": {"name": "edge"},
            }
        ],
    }
    result = await repository.save_result(
        inspection=inspection,
        decision="PASS",
        detections_json=[],
        rule_results_json=[],
        stage_results_json=[stage],
        lineage_json={},
        stage_manifest=manifest,
    )

    assert db.added
    assert result.decision == "PASS"
    assert result.model_version_id == "version-1"
    assert result.model_checksum == "model-checksum"
    assert result.calibration_version_id == "calibration-v3"
    assert result.calibration_checksum == "calibration-checksum"
    assert result.stage_results_json[0]["model_version_id"] == "version-1"
    assert result.stage_results_json[0]["calibration_version_id"] == "calibration-v3"
    assert result.stage_results_json[0]["calibrations"][0]["version"] == "3"
    assert result.lineage_json["recipe_checksum"] == "recipe-checksum"
    assert result.lineage_json["attempt_generation"] == 1
    assert inspection.decision == "PASS"


@pytest.mark.asyncio
async def test_invalid_stage_lineage_cannot_persist_pass() -> None:
    db = _Db(ExecutionStatus.RUNNING.value, 1)
    inspection = _inspection()
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-1",
        "recipe_checksum": "recipe-checksum",
        "model_version": "v1",
        "model_version_id": "version-1",
        "model_checksum": "model-checksum",
        "attempt_generation": 1,
        "transforms": [],
        "stages": [
            {
                "provider": "measurement",
                "calibration": {
                    "calibration_version_id": "calibration-v3",
                    "calibration_checksum": "approved-checksum",
                },
                "request": {"name": "edge"},
            }
        ],
    }

    with pytest.raises(StageLineageError, match="calibration lineage"):
        await InspectionRepository(db).save_result(
            inspection=inspection,
            decision="PASS",
            detections_json=[],
            rule_results_json=[],
            stage_results_json=[_measurement_stage("different-checksum")],
            lineage_json={},
            stage_manifest=manifest,
        )

    assert not db.added
    assert inspection.decision is None


@pytest.mark.asyncio
async def test_error_attempt_can_save_empty_stage_evidence() -> None:
    db = _Db(ExecutionStatus.RUNNING.value, 1)
    inspection = _inspection()
    repository = InspectionRepository(db)
    manifest = {
        "contract_version": "1.0",
        "recipe_version_id": "recipe-1",
        "recipe_checksum": "recipe-checksum",
        "transforms": [],
        "stages": [{"provider": "ocr", "options": {}}],
    }

    result = await repository.save_result(
        inspection=inspection,
        decision="ERROR",
        detections_json=[],
        rule_results_json=[],
        stage_results_json=[],
        lineage_json={},
        stage_manifest=manifest,
    )

    assert result is not None
    assert result.decision == "ERROR"
    assert result.lineage_json["stages"] == []
    assert result.lineage_json["recipe_checksum"] == "recipe-checksum"
    assert result.attempt_generation == 1
