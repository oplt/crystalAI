"""Focused Step 7 camera runtime contract tests."""

import base64
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.core.observability import prometheus_metrics
from backend.modules.crystal.cameras import service
from backend.modules.crystal.cameras.schemas import RuntimeEventRequest, RuntimeHeartbeatRequest
from backend.modules.crystal.cameras.service import (
    CameraService,
    decode_preview,
    event_payload_hash,
    hash_runtime_token,
)
from fastapi import HTTPException

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg-payload" + b"\xff\xd9"


def _camera():
    return SimpleNamespace(
        id="camera-1",
        project_id="project-1",
        station_id="station-1",
        created_by_id="user-1",
        status="active",
        health_json={},
        preview_storage_key=None,
        last_heartbeat_at=None,
    )


def _event_dict(**overrides):
    value = {
        "event_id": "event-1",
        "frame_number": 1,
        "acquired_at": "2026-01-01T00:00:00Z",
        "inspection_id": "inspection-1",
        "result": {
            "model_id": "model-1",
            "model_version": "v1",
            "image_width": 640,
            "image_height": 480,
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "cap",
                    "confidence": 0.95,
                    "bbox": [1.0, 2.0, 30.0, 40.0],
                }
            ],
            "inference_latency_ms": 12.5,
            "end_to_end_latency_ms": 20.0,
            "rule_evaluation": {"decision": "PASS", "results": []},
        },
        "health": {
            "frames_acquired": 2,
            "frames_inferred": 1,
            "frames_dropped": 1,
            "missed_triggers": 0,
            "trigger_timeouts": 0,
            "fps": 30.0,
            "status": "active",
        },
    }
    value.update(overrides)
    return value


class _Audit:
    def __init__(self, _db):
        pass

    async def log(self, *_args, **_kwargs):
        return None


class _RegistrationDB:
    def __init__(self):
        self.station = SimpleNamespace(id="station-1", project_id="project-1")
        self.added = []
        self.commits = 0

    async def get(self, model, entity_id):
        if model.__name__ == "CrystalStation" and entity_id == self.station.id:
            return self.station
        return None

    def add(self, entity):
        self.added.append(entity)

    async def flush(self):
        for entity in self.added:
            if getattr(entity, "id", None) is None:
                entity.id = "camera-1"

    async def commit(self):
        self.commits += 1

    async def refresh(self, _entity):
        return None

    async def rollback(self):
        return None


class _CameraRepo:
    def __init__(self, camera=None, event=None):
        self.camera = camera
        self.event = event

    async def get_by_token_hash(self, _token_hash):
        return self.camera

    async def get_event(self, _camera_id, _event_id, **_kwargs):
        return self.event


class _TransactionDB:
    def __init__(self):
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, entity):
        self.added.append(entity)

    async def flush(self):
        return None

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def get(self, model, entity_id):
        if model.__name__ == "CrystalModelVersion" and entity_id == "model-version-1":
            return SimpleNamespace(
                id="model-version-1",
                model_id="model-1",
                version="v1",
                status="approved",
                storage_key="model-key",
                checksum="model-checksum",
                metadata_json={},
                model=SimpleNamespace(id="model-1", project_id="project-1"),
            )
        if model.__name__ == "CrystalModel" and entity_id == "model-1":
            return SimpleNamespace(id="model-1", project_id="project-1")
        return None


class _InspectionRepo:
    def __init__(self, inspection):
        self.inspection = inspection
        self.saved = None

    async def get_by_id(self, _inspection_id):
        return self.inspection

    async def save_result(self, **values):
        self.saved = values
        return SimpleNamespace(inspection_id=self.inspection.id, **values)

    async def mark_completed(self, inspection, **values):
        inspection.execution_status = "COMPLETED"
        for key, value in values.items():
            setattr(inspection, key, value)
        return inspection

    async def mark_failed(self, inspection, **values):
        inspection.execution_status = "FAILED"
        inspection.decision = "ERROR"
        for key, value in values.items():
            setattr(inspection, key, value)
        return inspection


def _inspection():
    return SimpleNamespace(
        id="inspection-1",
        project_id="project-1",
        model_version_id="model-version-1",
        station_id="station-1",
        recipe_version_id=None,
        deployment_id=None,
        execution_status="RUNNING",
        decision=None,
        attempt_count=1,
        image_storage_key="existing.jpg",
        image_checksum="existing-checksum",
        created_by_id="user-1",
    )


@pytest.mark.asyncio
async def test_registration_returns_raw_token_but_persists_only_its_hash(monkeypatch) -> None:

    monkeypatch.setattr(service, "authorize_project", AsyncMock())
    monkeypatch.setattr(service, "AuditRepository", _Audit)
    db = _RegistrationDB()

    camera, token = await service.CameraService(db).register_runtime(
        user_id="user-1",
        project_id="project-1",
        station_id="station-1",
        name="Line 1",
        source_type="mp4",
        source_config={"path": "line-1.mp4"},
    )

    assert camera.id == "camera-1"
    assert camera.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert token not in repr(camera.__dict__)
    assert db.commits == 1


@pytest.mark.asyncio
async def test_runtime_authentication_uses_the_registered_token_hash() -> None:

    raw_token = "one-time-runtime-token"  # noqa: S105 - test-only bearer token
    camera = _camera()
    camera.token_hash = hash_runtime_token(raw_token)
    service = CameraService(_TransactionDB(), repo=_CameraRepo(camera=camera))

    assert await service.authenticate_runtime(raw_token) is camera
    with pytest.raises(HTTPException) as exc_info:
        await service.authenticate_runtime("wrong-token")
    assert exc_info.value.status_code == 401


def test_preview_decoder_enforces_jpeg_signature_and_size() -> None:

    encoded = base64.b64encode(JPEG).decode("ascii")
    assert decode_preview(encoded, max_bytes=len(JPEG)) == JPEG

    with pytest.raises(HTTPException) as exc_info:
        decode_preview(base64.b64encode(b"not-a-jpeg").decode("ascii"), max_bytes=1024)
    assert exc_info.value.status_code == 400

    with pytest.raises(HTTPException) as exc_info:
        decode_preview(encoded, max_bytes=len(JPEG) - 1)
    assert exc_info.value.status_code == 413


@pytest.mark.asyncio
async def test_event_id_replay_is_idempotent_but_payload_reuse_conflicts() -> None:

    event = RuntimeEventRequest.model_validate(_event_dict())
    existing = SimpleNamespace(payload_hash=event_payload_hash(event), inspection_id="inspection-1")
    db = _TransactionDB()
    service = CameraService(db, repo=_CameraRepo(event=existing))

    response = await service.ingest_event(_camera(), event)
    assert response.status == "duplicate"
    assert response.inspection_id == "inspection-1"
    assert db.commits == 0

    changed = RuntimeEventRequest.model_validate(_event_dict(frame_number=2))
    with pytest.raises(HTTPException) as exc_info:
        await service.ingest_event(_camera(), changed)
    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_event_persists_existing_inspection_result_without_a_celery_dispatch(
    monkeypatch,
) -> None:

    inspection = _inspection()
    repo = _InspectionRepo(inspection)
    db = _TransactionDB()
    queue = AsyncMock(side_effect=AssertionError("Celery must not be used"))
    monkeypatch.setattr(
        "backend.workers.crystal.batch_inference.queue_inspection", queue, raising=False
    )
    service = CameraService(
        db,
        repo=_CameraRepo(),
        inspection_repo=repo,
    )
    event = RuntimeEventRequest.model_validate(_event_dict())

    response = await service.ingest_event(_camera(), event)

    assert response.status == "accepted"
    assert response.inspection_id == "inspection-1"
    assert inspection.execution_status == "COMPLETED"
    assert repo.saved["decision"] == "PASS"
    assert repo.saved["detections_json"][0]["bbox"] == [1.0, 2.0, 30.0, 40.0]
    assert any(getattr(entity, "inspection_id", None) == "inspection-1" for entity in db.added)
    assert db.commits == 1
    queue.assert_not_awaited()


def test_event_rule_evaluation_must_match_its_decision() -> None:
    payload = _event_dict()
    payload["result"]["rule_evaluation"] = {
        "decision": "PASS",
        "results": [
            {
                "rule_type": "object_presence",
                "passed": False,
                "decision_on_fail": "FAIL",
            }
        ],
    }

    with pytest.raises(ValueError, match="inconsistent"):
        RuntimeEventRequest.model_validate(payload)


@pytest.mark.asyncio
async def test_event_with_preview_creates_inspection_without_dispatch(monkeypatch) -> None:
    class Storage:
        def __init__(self):
            self.puts = []

        async def put_bytes(self, key, content, *, content_type):
            self.puts.append((key, content, content_type))

    class NewInspectionRepo(_InspectionRepo):
        def __init__(self):
            super().__init__(_inspection())
            self.created = None

        async def create(self, **values):
            self.created = values
            self.inspection = SimpleNamespace(
                id="inspection-new", execution_status="QUEUED", decision=None, **values
            )
            return self.inspection

    class EventDB(_TransactionDB):
        async def get(self, model, entity_id):
            if model.__name__ == "CrystalRecipeVersion" and entity_id == "recipe-version-1":
                return SimpleNamespace(
                    id="recipe-version-1",
                    recipe_id="recipe-1",
                    model_version_id="model-version-1",
                    version="recipe-v1",
                    status="published",
                    rules_json=[],
                    preprocessing_json={},
                    regions_of_interest_json=[],
                    timeout_settings_json={},
                    evidence_retention_json={},
                    checksum="recipe-checksum",
                )
            if model.__name__ == "CrystalRecipe" and entity_id == "recipe-1":
                return SimpleNamespace(id="recipe-1", project_id="project-1")
            return await super().get(model, entity_id)

    storage = Storage()
    repo = NewInspectionRepo()
    db = EventDB()
    queue = AsyncMock(side_effect=AssertionError("Celery must not be used"))
    monkeypatch.setattr(
        "backend.workers.crystal.batch_inference.queue_inspection", queue, raising=False
    )
    service = CameraService(db, repo=_CameraRepo(), storage=storage, inspection_repo=repo)
    payload = _event_dict(
        inspection_id=None,
        model_version_id="model-version-1",
        recipe_version_id="recipe-version-1",
        preview_base64=base64.b64encode(JPEG).decode("ascii"),
    )
    event = RuntimeEventRequest.model_validate(payload)

    response = await service.ingest_event(_camera(), event)

    assert response.status == "accepted"
    assert response.inspection_id == "inspection-new"
    assert len(storage.puts) == 1
    assert repo.created["image_storage_key"] == storage.puts[0][0]
    assert repo.created["model_version_id"] == "model-version-1"
    assert repo.created["recipe_version_id"] == "recipe-version-1"
    assert repo.saved["decision"] == "PASS"
    assert db.commits == 1
    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_recipe_resolution_follows_station_deployment_recipe_and_approved_model() -> None:
    class RecipeDB(_TransactionDB):
        def __init__(self):
            super().__init__()
            self.station = SimpleNamespace(id="station-1", project_id="project-1")
            self.deployment = SimpleNamespace(
                id="deployment-1", recipe_version_id="recipe-version-1"
            )
            self.recipe_version = SimpleNamespace(
                id="recipe-version-1",
                recipe_id="recipe-1",
                model_version_id="model-version-1",
                version="recipe-v1",
                status="published",
                rules_json=[{"rule_type": "object_presence"}],
                preprocessing_json={"resize": "letterbox"},
                regions_of_interest_json=[{"x": 1}],
                timeout_settings_json={"timeout_ms": 1000},
                evidence_retention_json={"days": 7},
                checksum="recipe-checksum",
            )

        async def get(self, model, entity_id):
            values = {
                ("CrystalStation", "station-1"): self.station,
                ("CrystalRecipeVersion", "recipe-version-1"): self.recipe_version,
                ("CrystalRecipe", "recipe-1"): SimpleNamespace(
                    id="recipe-1", project_id="project-1"
                ),
                ("CrystalModelVersion", "model-version-1"): SimpleNamespace(
                    id="model-version-1",
                    model_id="model-1",
                    version="v1",
                    status="approved",
                ),
                ("CrystalModel", "model-1"): SimpleNamespace(id="model-1", project_id="project-1"),
            }
            return values.get((model.__name__, entity_id))

        async def execute(self, _statement):
            return SimpleNamespace(scalar_one_or_none=lambda: self.deployment)

    response = await CameraService(RecipeDB()).get_recipe(_camera())

    assert response.camera_id == "camera-1"
    assert response.station_id == "station-1"
    assert response.deployment_id == "deployment-1"
    assert response.recipe_version_id == "recipe-version-1"
    assert response.model_version_id == "model-version-1"
    assert response.recipe_version == "recipe-v1"
    assert response.model_version == "v1"
    assert response.checksum == "recipe-checksum"
    assert response.preprocessing == {"resize": "letterbox"}
    assert response.regions_of_interest == [{"x": 1}]
    assert response.timeout_settings == {"timeout_ms": 1000}
    assert response.evidence_retention == {"days": 7}


@pytest.mark.asyncio
async def test_heartbeat_exports_bounded_health_metric_deltas(monkeypatch) -> None:
    metric_names = (
        "crystal_camera_frames_acquired_total",
        "crystal_camera_frames_inferred_total",
        "crystal_camera_frames_dropped_total",
        "crystal_camera_missed_triggers_total",
        "crystal_camera_trigger_timeouts_total",
        "crystal_camera_heartbeats_total",
    )
    metrics = {name: Mock() for name in metric_names}
    fps = Mock()
    for name, metric in metrics.items():
        monkeypatch.setattr(prometheus_metrics, name, metric, raising=False)
    monkeypatch.setattr(prometheus_metrics, "crystal_camera_fps_observed", fps, raising=False)
    camera = _camera()
    camera.health_json = {
        "frames_acquired": 5,
        "frames_inferred": 4,
        "frames_dropped": 1,
        "missed_triggers": 0,
        "trigger_timeouts": 0,
        "fps": 20.0,
        "status": "active",
    }
    payload = RuntimeHeartbeatRequest.model_validate(
        {
            "status": "active",
            "metrics": {
                "frames_acquired": 7,
                "frames_inferred": 6,
                "frames_dropped": 2,
                "missed_triggers": 1,
                "trigger_timeouts": 0,
                "fps": 30.0,
                "status": "active",
            },
        }
    )

    await CameraService(_TransactionDB()).heartbeat(camera, payload)

    metrics["crystal_camera_frames_acquired_total"].inc.assert_called_once_with(2)
    metrics["crystal_camera_frames_inferred_total"].inc.assert_called_once_with(2)
    metrics["crystal_camera_frames_dropped_total"].inc.assert_called_once_with(1)
    metrics["crystal_camera_missed_triggers_total"].inc.assert_called_once_with(1)
    metrics["crystal_camera_trigger_timeouts_total"].inc.assert_not_called()
    metrics["crystal_camera_heartbeats_total"].inc.assert_called_once_with()
    fps.observe.assert_called_once_with(30.0)


@pytest.mark.asyncio
async def test_preview_event_without_resolvable_model_is_rejected() -> None:
    storage = SimpleNamespace(put_bytes=AsyncMock())
    service = CameraService(_TransactionDB(), repo=_CameraRepo(), storage=storage)
    service._active_recipe = AsyncMock(return_value=None)
    service._find_model_by_result = AsyncMock(return_value=None)
    event = RuntimeEventRequest.model_validate(
        _event_dict(
            inspection_id=None,
            preview_base64=base64.b64encode(JPEG).decode("ascii"),
        )
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.ingest_event(_camera(), event)

    assert exc_info.value.status_code == 409
    storage.put_bytes.assert_not_awaited()


@pytest.mark.asyncio
async def test_preview_storage_failure_rolls_back_event_ingestion() -> None:
    storage = SimpleNamespace(put_bytes=AsyncMock(side_effect=RuntimeError("storage down")))
    db = _TransactionDB()
    service = CameraService(
        db,
        repo=_CameraRepo(),
        storage=storage,
        inspection_repo=_InspectionRepo(_inspection()),
    )
    event = RuntimeEventRequest.model_validate(
        _event_dict(preview_base64=base64.b64encode(JPEG).decode("ascii"))
    )

    with pytest.raises(RuntimeError, match="storage down"):
        await service.ingest_event(_camera(), event)

    assert db.rollbacks == 1
    assert db.commits == 0
    assert not db.added


def test_event_rule_evaluation_allows_runtime_error_without_rule_results() -> None:
    payload = _event_dict()
    payload["result"]["rule_evaluation"] = {"decision": "ERROR", "results": []}
    payload["result"]["error_message"] = "runtime failed"

    event = RuntimeEventRequest.model_validate(payload)

    assert event.result.rule_evaluation.decision == "ERROR"


@pytest.mark.asyncio
async def test_error_event_persists_failed_inspection_result() -> None:
    inspection = _inspection()
    repo = _InspectionRepo(inspection)
    db = _TransactionDB()
    service = CameraService(db, repo=_CameraRepo(), inspection_repo=repo)
    payload = _event_dict()
    payload["result"]["rule_evaluation"] = {"decision": "ERROR", "results": []}
    payload["result"]["error_message"] = "runtime failed"
    event = RuntimeEventRequest.model_validate(payload)

    response = await service.ingest_event(_camera(), event)

    assert response.status == "accepted"
    assert inspection.execution_status == "FAILED"
    assert inspection.decision == "ERROR"
    assert repo.saved["decision"] == "ERROR"
    assert db.commits == 1


@pytest.mark.asyncio
async def test_health_includes_latest_persisted_detection_result() -> None:
    event = RuntimeEventRequest.model_validate(_event_dict())
    latest = SimpleNamespace(
        result_json=event.result.model_dump(mode="json"),
        frame_number=event.frame_number,
    )

    class Repo(_CameraRepo):
        async def get_latest_event(self, _camera_id):
            return latest

    response = await CameraService(_TransactionDB(), repo=Repo()).get_health(_camera())

    assert response.latest_frame_number == 1
    assert response.latest_result is not None
    assert response.latest_result.detections[0].class_name == "cap"
