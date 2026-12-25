from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.modules.crystal.inspections.models import CrystalInspection, ExecutionStatus
from backend.modules.crystal.inspections.repository import InspectionRepository


class _Db:
    def __init__(self, status: str, attempt_count: int) -> None:
        self.status = status
        self.attempt_count = attempt_count
        self.added = False

    async def execute(self, _statement):
        row = (self.status, self.attempt_count)
        return SimpleNamespace(one_or_none=lambda: row)

    async def get(self, _model, _inspection_id):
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
        project_id="project-1",
        model_version_id="version-1",
        image_storage_key="image-key",
        image_checksum="checksum",
        rules_json=[],
        execution_status=ExecutionStatus.RUNNING.value,
        attempt_count=1,
        created_by_id="user-1",
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_stale_attempt_cannot_save_result() -> None:
    db = _Db(ExecutionStatus.QUEUED.value, 2)
    inspection = _inspection()
    repository = InspectionRepository(db)

    await repository.save_result(
        inspection=inspection,
        decision="PASS",
        detections_json=[],
        rule_results_json=[],
    )

    assert not db.added
    assert inspection.decision is None


@pytest.mark.asyncio
async def test_current_attempt_can_save_result() -> None:
    db = _Db(ExecutionStatus.RUNNING.value, 1)
    inspection = _inspection()
    repository = InspectionRepository(db)

    result = await repository.save_result(
        inspection=inspection,
        decision="PASS",
        detections_json=[],
        rule_results_json=[],
    )

    assert db.added
    assert result.decision == "PASS"
    assert inspection.decision == "PASS"
