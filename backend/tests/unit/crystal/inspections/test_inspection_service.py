"""Inspection execution state, persistence, and retry tests."""

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


IMAGE = b"\x89PNG\r\n\x1a\n" + b"image"
VALID_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
MODEL = b"onnx-model"


def _inspection() -> SimpleNamespace:
    import hashlib

    return SimpleNamespace(
        id="inspection-1",
        project_id="project-1",
        model_version_id="version-1",
        model_version="v1",
        created_by_id="user-1",
        status="QUEUED",
        decision=None,
        attempt_count=0,
        max_attempts=2,
        rules_json=[{"type": "object_presence", "class_name": "cap"}],
        image_storage_key="image-key",
        image_checksum=hashlib.sha256(IMAGE).hexdigest(),
        image_content_type="image/png",
        model_storage_key="model-key",
        model_checksum=hashlib.sha256(MODEL).hexdigest(),
        runtime_metadata_json={"provider": "mock"},
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        started_at=None,
        completed_at=None,
        error_code=None,
        error_message=None,
        inference_latency_ms=None,
        end_to_end_latency_ms=None,
    )


class _Repo:
    def __init__(self, inspection: SimpleNamespace) -> None:
        self.inspection = inspection
        self.result = None

    async def get_by_id(self, inspection_id: str):
        return self.inspection if inspection_id == self.inspection.id else None

    async def claim(self, inspection_id: str):
        if self.inspection.status != "QUEUED":
            return None
        self.inspection.status = "RUNNING"
        self.inspection.attempt_count += 1
        self.inspection.started_at = datetime.now(UTC)
        return self.inspection

    async def get_result(self, inspection_id: str):
        return self.result

    async def save_result(self, **values):
        self.result = SimpleNamespace(inspection_id=self.inspection.id, **values)
        return self.result

    async def mark_completed(self, inspection, **values):
        inspection.status = "COMPLETED"
        for key, value in values.items():
            setattr(inspection, key, value)
        inspection.completed_at = datetime.now(UTC)
        return inspection

    async def mark_retry(self, inspection, **values):
        inspection.status = "QUEUED"
        inspection.decision = None
        inspection.completed_at = None
        for key, value in values.items():
            setattr(inspection, key, value)
        return inspection

    async def mark_failed(self, inspection, **values):
        inspection.status = "FAILED"
        inspection.decision = "ERROR"
        inspection.completed_at = datetime.now(UTC)
        for key, value in values.items():
            setattr(inspection, key, value)
        return inspection


class _Storage:
    async def get_bytes(self, key: str) -> bytes:
        return {"image-key": IMAGE, "model-key": MODEL}[key]


class _ValidStorage(_Storage):
    async def get_bytes(self, key: str) -> bytes:
        if key == "image-key":
            return VALID_PNG
        return await super().get_bytes(key)


class _Runtime:
    def __init__(self, error: Exception | None = None, *, evaluation=None) -> None:
        self.error = error
        self.evaluation = evaluation
        self.request = None

    async def infer(self, request, *, image_bytes: bytes, model_bytes: bytes | None):
        self.request = request
        if self.error is not None:
            raise self.error
        from backend.modules.crystal.inspections.runtime import RuntimeInferenceResponse

        evaluation = self.evaluation
        if evaluation is None:
            evaluation = {
                "decision": "PASS",
                "results": [
                    {
                        "rule_type": rule.get("rule_type", rule.get("type")),
                        "passed": True,
                        "message": "ok",
                    }
                    for rule in request.rules
                ],
            }
        return RuntimeInferenceResponse.model_validate(
            {
                "contract_version": "1.0",
                "inspection_id": request.inspection_id,
                "model_version_id": request.model_version_id,
                "model_version": request.model_version,
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "cap",
                        "confidence": 0.95,
                        "bbox": [1.0, 2.0, 3.0, 4.0],
                    }
                ],
                "inference_latency_ms": 12.5,
                "runtime_latency_ms": 20.0,
                "rule_evaluation": evaluation,
            }
        )


def _service(monkeypatch, repo: _Repo, runtime: _Runtime, storage=None):
    from backend.modules.crystal.inspections import service as inspection_service

    monkeypatch.setattr(inspection_service, "authorize_project", AsyncMock())
    monkeypatch.setattr(
        inspection_service.registry_repository,
        "get_version",
        AsyncMock(
            return_value=SimpleNamespace(
                id="version-1",
                status="approved",
                storage_key="model-key",
                checksum=_inspection().model_checksum,
                metadata_json={"provider": "mock"},
                model=SimpleNamespace(project_id="project-1"),
            )
        ),
    )
    db = Mock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return inspection_service.InspectionService(
        db, repo=repo, storage=storage or _Storage(), runtime_client=runtime
    )


@pytest.mark.asyncio
async def test_get_evidence_returns_authorized_image(monkeypatch) -> None:
    inspection = _inspection()
    service = _service(monkeypatch, _Repo(inspection), _Runtime())

    entity, content = await service.get_evidence(user_id="user-1", inspection_id=inspection.id)

    assert entity is inspection
    assert content == IMAGE


@pytest.mark.asyncio
async def test_successful_execution_persists_result_and_metrics(monkeypatch) -> None:
    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime()
    service = _service(monkeypatch, repo, runtime)

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "COMPLETED"
    assert inspection.decision == "PASS"
    assert inspection.inference_latency_ms == 12.5
    assert inspection.end_to_end_latency_ms >= 0
    assert repo.result is not None
    assert runtime.request.contract_version == "1.0"
    assert runtime.request.rules == inspection.rules_json


@pytest.mark.asyncio
async def test_execution_exports_latency_metrics(monkeypatch) -> None:
    from backend.core.observability import prometheus_metrics

    inference = Mock()
    end_to_end = Mock()
    monkeypatch.setattr(
        prometheus_metrics,
        "crystal_inspection_inference_duration_seconds",
        inference,
        raising=False,
    )
    monkeypatch.setattr(
        prometheus_metrics,
        "crystal_inspection_end_to_end_duration_seconds",
        end_to_end,
        raising=False,
    )
    inspection = _inspection()
    repo = _Repo(inspection)
    service = _service(monkeypatch, repo, _Runtime())

    await service.execute_inspection(inspection.id)

    inference.observe.assert_called_once_with(0.0125)
    end_to_end.observe.assert_called_once()


@pytest.mark.asyncio
async def test_metrics_failure_does_not_change_execution_outcome(monkeypatch) -> None:
    from backend.core.observability import prometheus_metrics

    monkeypatch.setattr(
        prometheus_metrics,
        "crystal_inspection_inference_duration_seconds",
        SimpleNamespace(observe=Mock(side_effect=RuntimeError("metrics unavailable"))),
        raising=False,
    )
    inspection = _inspection()
    repo = _Repo(inspection)
    service = _service(monkeypatch, repo, _Runtime())

    await service.execute_inspection(inspection.id)

    assert inspection.status == "COMPLETED"
    assert inspection.decision == "PASS"


@pytest.mark.asyncio
async def test_end_to_end_latency_includes_queue_time(monkeypatch) -> None:
    from datetime import timedelta

    inspection = _inspection()
    inspection.created_at = datetime.now(UTC) - timedelta(seconds=10)
    repo = _Repo(inspection)
    service = _service(monkeypatch, repo, _Runtime())

    await service.execute_inspection(inspection.id)

    assert inspection.end_to_end_latency_ms >= 9_000


@pytest.mark.asyncio
async def test_retryable_failure_is_bounded_and_never_passes(monkeypatch) -> None:
    from backend.modules.crystal.inspections.runtime import RuntimeContractError

    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime(RuntimeContractError("RUNTIME_TIMEOUT", "timeout", retryable=True))
    service = _service(monkeypatch, repo, runtime)

    first = await service.execute_inspection(inspection.id)
    assert first.retry_delay_seconds is not None
    assert inspection.status == "QUEUED"
    assert inspection.decision is None
    assert repo.result is None

    second = await service.execute_inspection(inspection.id)
    assert second.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert repo.result is None


@pytest.mark.asyncio
async def test_runtime_error_response_is_persisted_as_error_result(monkeypatch) -> None:
    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime(evaluation={"decision": "ERROR", "results": []})
    service = _service(monkeypatch, repo, runtime)

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert outcome.result is not None
    assert outcome.result.decision == "ERROR"


@pytest.mark.asyncio
async def test_recovery_requeues_stale_running_inspection(monkeypatch) -> None:
    from backend.workers.crystal import batch_inference

    class RecoveryRepo:
        def __init__(self, inspection) -> None:
            self.inspection = inspection

        async def list_recoverable(self, *, stale_before, limit):
            return [self.inspection]

        async def requeue(self, inspection, **values):
            inspection.status = "QUEUED"
            inspection.started_at = None
            for key, value in values.items():
                setattr(inspection, key, value)
            return inspection

        async def mark_failed(self, inspection, **values):
            inspection.status = "FAILED"
            inspection.decision = "ERROR"
            for key, value in values.items():
                setattr(inspection, key, value)
            return inspection

    inspection = _inspection()
    inspection.status = "RUNNING"
    inspection.attempt_count = 1
    repo = RecoveryRepo(inspection)
    service = _service(monkeypatch, repo, _Runtime())
    queue = AsyncMock()
    monkeypatch.setattr(batch_inference, "queue_inspection", queue)

    recovered = await service.recover_inspections()

    assert recovered == 1
    assert inspection.status == "QUEUED"
    assert inspection.error_code == "WORKER_LOST"
    queue.assert_awaited_once_with(inspection_id=inspection.id)


@pytest.mark.asyncio
async def test_recovery_fails_exhausted_stale_attempt(monkeypatch) -> None:
    from backend.workers.crystal import batch_inference

    class RecoveryRepo:
        def __init__(self, inspection) -> None:
            self.inspection = inspection

        async def list_recoverable(self, *, stale_before, limit):
            return [self.inspection]

        async def requeue(self, inspection, **values):
            raise AssertionError("exhausted attempts must not be requeued")

        async def mark_failed(self, inspection, **values):
            inspection.status = "FAILED"
            inspection.decision = "ERROR"
            for key, value in values.items():
                setattr(inspection, key, value)
            return inspection

    inspection = _inspection()
    inspection.status = "RUNNING"
    inspection.attempt_count = inspection.max_attempts
    repo = RecoveryRepo(inspection)
    service = _service(monkeypatch, repo, _Runtime())
    queue = AsyncMock()
    monkeypatch.setattr(batch_inference, "queue_inspection", queue)

    recovered = await service.recover_inspections()

    assert recovered == 0
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert inspection.error_code == "RETRY_EXHAUSTED"
    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_non_retryable_runtime_failure_is_terminal_error(monkeypatch) -> None:
    from backend.modules.crystal.inspections.runtime import RuntimeContractError

    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime(RuntimeContractError("RUNTIME_CONTRACT_INVALID", "bad response"))
    service = _service(monkeypatch, repo, runtime)

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert inspection.error_code == "RUNTIME_CONTRACT_INVALID"


@pytest.mark.asyncio
async def test_standalone_mock_runtime_executes_rules_and_persists(monkeypatch) -> None:
    from backend.modules.crystal.inspections.runtime import SubprocessRuntimeClient

    monkeypatch.setattr(
        "backend.modules.crystal.inspections.service.settings.CRYSTAL_ALLOW_MOCK_INFERENCE",
        True,
    )
    inspection = _inspection()
    inspection.image_checksum = hashlib.sha256(VALID_PNG).hexdigest()
    inspection.rules_json = [{"type": "object_presence", "class_name": "class_0"}]
    repo = _Repo(inspection)
    runtime_path = (
        Path(__file__).resolve().parents[5]
        / "services/crystal-runtime/.venv/bin/crystal-runtime"
    )
    runtime = SubprocessRuntimeClient(command=[str(runtime_path)])
    service = _service(monkeypatch, repo, runtime, storage=_ValidStorage())

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "COMPLETED"
    assert inspection.decision == "PASS"
    assert repo.result is not None
    assert repo.result.rule_results_json[0]["passed"] is True


@pytest.mark.asyncio
async def test_create_inspection_stores_valid_image_and_enqueues(monkeypatch) -> None:
    from backend.workers.crystal import batch_inference

    class CreateRepo:
        def __init__(self) -> None:
            self.values = None

        async def get_by_idempotency_key(self, project_id, idempotency_key):
            return None

        async def create(self, **values):
            self.values = values
            return SimpleNamespace(id="inspection-1")

    class WriteStorage:
        def __init__(self) -> None:
            self.key = None
            self.content = None

        async def put_bytes(self, key, content, content_type):
            self.key = key
            self.content = content

    repo = CreateRepo()
    storage = WriteStorage()
    service = _service(monkeypatch, repo, _Runtime(), storage=storage)
    queue = AsyncMock()
    monkeypatch.setattr(batch_inference, "queue_inspection", queue)

    entity = await service.create_inspection(
        user_id="user-1",
        project_id="project-1",
        model_version_id="version-1",
        filename="evidence.png",
        content=VALID_PNG,
        content_type="image/png",
        rules=[{"type": "object_presence", "class_name": "class_0"}],
    )

    assert entity.id == "inspection-1"
    assert storage.key.startswith("crystal/inspections/project-1/")
    assert storage.content == VALID_PNG
    assert repo.values["image_checksum"] == hashlib.sha256(VALID_PNG).hexdigest()
    queue.assert_awaited_once_with(inspection_id="inspection-1")
    from backend.modules.crystal.inspections import service as inspection_service

    inspection_service.authorize_project.assert_awaited_once_with(
        service.db, "user-1", "project-1", editor=True
    )


@pytest.mark.asyncio
async def test_blank_idempotency_key_is_not_persisted(monkeypatch) -> None:
    from backend.workers.crystal import batch_inference

    class CreateRepo:
        def __init__(self) -> None:
            self.values = None

        async def get_by_idempotency_key(self, project_id, idempotency_key):
            raise AssertionError("blank keys must not be looked up")

        async def create(self, **values):
            self.values = values
            return SimpleNamespace(id="inspection-1", status="QUEUED")

    class WriteStorage:
        async def put_bytes(self, key, content, content_type):
            return None

    repo = CreateRepo()
    service = _service(monkeypatch, repo, _Runtime(), storage=WriteStorage())
    monkeypatch.setattr(batch_inference, "queue_inspection", AsyncMock())

    await service.create_inspection(
        user_id="user-1",
        project_id="project-1",
        model_version_id="version-1",
        filename="evidence.png",
        content=VALID_PNG,
        content_type="image/png",
        rules=[],
        idempotency_key="   ",
    )

    assert repo.values["idempotency_key"] is None


@pytest.mark.asyncio
async def test_idempotency_race_returns_existing_and_cleans_up_upload(monkeypatch) -> None:
    from sqlalchemy.exc import IntegrityError

    from backend.workers.crystal import batch_inference

    existing = SimpleNamespace(id="existing", status="COMPLETED")

    class RaceRepo:
        def __init__(self) -> None:
            self.lookups = 0

        async def get_by_idempotency_key(self, project_id, idempotency_key):
            self.lookups += 1
            return None if self.lookups == 1 else existing

        async def create(self, **values):
            raise IntegrityError("insert", {}, Exception("duplicate"))

    class WriteStorage:
        def __init__(self) -> None:
            self.delete_object = AsyncMock()

        async def put_bytes(self, key, content, content_type):
            return None

    storage = WriteStorage()
    service = _service(monkeypatch, RaceRepo(), _Runtime(), storage=storage)
    monkeypatch.setattr(batch_inference, "queue_inspection", AsyncMock())

    result = await service.create_inspection(
        user_id="user-1",
        project_id="project-1",
        model_version_id="version-1",
        filename="evidence.png",
        content=VALID_PNG,
        content_type="image/png",
        rules=[],
        idempotency_key="same-key",
    )

    assert result is existing
    storage.delete_object.assert_awaited_once()


@pytest.mark.asyncio
async def test_idempotent_replay_requeues_queued_inspection(monkeypatch) -> None:
    from backend.workers.crystal import batch_inference

    existing = SimpleNamespace(id="existing", status="QUEUED")

    class ReplayRepo:
        async def get_by_idempotency_key(self, project_id, idempotency_key):
            return existing

    service = _service(monkeypatch, ReplayRepo(), _Runtime())
    queue = AsyncMock()
    monkeypatch.setattr(batch_inference, "queue_inspection", queue)

    result = await service.create_inspection(
        user_id="user-1",
        project_id="project-1",
        model_version_id="version-1",
        filename="evidence.png",
        content=VALID_PNG,
        content_type="image/png",
        rules=[],
        idempotency_key="same-key",
    )

    assert result is existing
    queue.assert_awaited_once_with(inspection_id="existing")


@pytest.mark.asyncio
async def test_failed_inspection_exposes_error_result(monkeypatch) -> None:
    inspection = _inspection()
    inspection.status = "FAILED"
    inspection.decision = "ERROR"
    repo = _Repo(inspection)
    service = _service(monkeypatch, repo, _Runtime())

    _, result = await service.get_result(
        user_id="user-1", inspection_id=inspection.id
    )

    assert result is not None
    assert result.decision == "ERROR"


@pytest.mark.asyncio
async def test_execute_inspection_revalidates_creator_editor_access(monkeypatch) -> None:
    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime()
    service = _service(monkeypatch, repo, runtime)

    await service.execute_inspection(inspection.id)

    from backend.modules.crystal.inspections import service as inspection_service

    inspection_service.authorize_project.assert_awaited_once_with(
        service.db, "user-1", "project-1", editor=True
    )


@pytest.mark.asyncio
async def test_execute_inspection_denied_creator_access_fails_without_inference(
    monkeypatch,
) -> None:
    from backend.modules.crystal.inspections import service as inspection_service
    from backend.modules.projects.errors import ProjectError, ProjectErrorCode

    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime()
    service = _service(monkeypatch, repo, runtime)
    inspection_service.authorize_project.side_effect = ProjectError(
        ProjectErrorCode.EDITOR_REQUIRED
    )

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert inspection.error_code == "editor_required"
    assert runtime.request is None


@pytest.mark.asyncio
async def test_missing_rule_outcomes_are_terminal_contract_errors(monkeypatch) -> None:
    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime(evaluation={"decision": "PASS", "results": []})
    service = _service(monkeypatch, repo, runtime)

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert inspection.error_code == "RUNTIME_CONTRACT_INVALID"
    assert repo.result is None


@pytest.mark.asyncio
async def test_inconsistent_rule_decision_is_terminal_contract_error(monkeypatch) -> None:
    inspection = _inspection()
    repo = _Repo(inspection)
    runtime = _Runtime(
        evaluation={
            "decision": "PASS",
            "results": [
                {
                    "rule_type": "object_presence",
                    "passed": False,
                    "decision_on_fail": "FAIL",
                    "message": "missing",
                }
            ],
        }
    )
    service = _service(monkeypatch, repo, runtime)

    outcome = await service.execute_inspection(inspection.id)

    assert outcome.retry_delay_seconds is None
    assert inspection.status == "FAILED"
    assert inspection.decision == "ERROR"
    assert inspection.error_code == "RUNTIME_CONTRACT_INVALID"
    assert repo.result is None
