"""Authentication, duplicate ingestion, storage latency and evidence retention."""

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import httpx
import pytest
from backend.core.db.dependencies import get_db
from backend.core.observability import prometheus_metrics
from backend.modules.crystal import operational_metrics
from backend.modules.crystal.cameras import router
from backend.modules.crystal.cameras.models import CrystalCamera, CrystalCameraEvent
from backend.modules.crystal.cameras.schemas import RuntimeEventRequest, RuntimeHeartbeatRequest
from backend.modules.crystal.cameras.service import CameraService, hash_runtime_token
from backend.modules.crystal.inspections import service as inspections
from backend.modules.crystal.inspections.models import CrystalInspection, CrystalInspectionResult
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.recipes.models import CrystalRecipeVersion
from backend.tests.integration.crystal.conftest import JPEG
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import func, select


def payload(identity="event", captured=None):
    return {
        "event_id": identity,
        "frame_number": 1,
        "acquired_at": (captured or datetime.now(UTC)).isoformat(),
        "result": {
            "model_id": "model",
            "model_version": "v1",
            "image_width": 8,
            "image_height": 4,
            "detections": [],
            "rule_evaluation": {"decision": "PASS", "results": []},
        },
        "health": {
            "status": "running",
            "frames_acquired": 1,
            "frames_inferred": 1,
            "frames_dropped": 0,
            "missed_triggers": 0,
            "trigger_timeouts": 0,
            "fps": 1,
        },
        "preview_base64": base64.b64encode(JPEG.read_bytes()).decode(),
    }


def app(sessions, storage, monkeypatch):
    application = FastAPI()
    application.include_router(router.router)

    async def database():
        async with sessions() as db:
            yield db

    application.dependency_overrides[get_db] = database
    monkeypatch.setattr(router, "CameraService", lambda db: CameraService(db, storage=storage))
    return application


@pytest.mark.asyncio
@pytest.mark.parametrize("authorization", [None, "Bearer invalid", "Basic runtime-token"])
async def test_machine_events_require_a_camera_bearer(
    camera_database, camera_storage, monkeypatch, authorization
):
    application = app(camera_database, camera_storage, monkeypatch)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        response = await client.post(
            "/cameras/runtime/events",
            json=payload(),
            headers={"Authorization": authorization} if authorization else {},
        )
        assert response.status_code == 401
    assert camera_storage.objects == {}


@pytest.mark.asyncio
async def test_event_retries_and_changed_payload_conflicts(
    camera_database, camera_storage, monkeypatch
):
    application = app(camera_database, camera_storage, monkeypatch)
    body = payload()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer runtime-token"},
    ) as client:
        first = await client.post("/cameras/runtime/events", json=body)
        assert first.status_code == 200, first.text
        duplicate = await client.post("/cameras/runtime/events", json=body)
        assert duplicate.json() == {
            "status": "duplicate",
            "inspection_id": first.json()["inspection_id"],
        }
        body["frame_number"] = 2
        assert (await client.post("/cameras/runtime/events", json=body)).status_code == 409
    async with camera_database() as db:
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 1
        assert await db.scalar(select(func.count()).select_from(CrystalCameraEvent)) == 1


@pytest.mark.asyncio
async def test_camera_ingestion_persists_admitted_typed_stage_lineage(
    camera_database, camera_storage
):
    async with camera_database() as db:
        camera = await db.get(CrystalCamera, "camera")
        recipe_version = await db.get(CrystalRecipeVersion, "recipe-version")
        recipe_version.stages_json = [{"provider": "ocr", "options": {}}]
        recipe_version.checksum_version = 1
        await db.flush()
        await CameraService(db).heartbeat(
            camera,
            RuntimeHeartbeatRequest.model_validate(
                {
                    "status": "running",
                    "metrics": {
                        **payload()["health"],
                        "engine_capabilities": {
                            "ocr": {
                                "name": "ocr",
                                "available": True,
                                "version": "5.3.0",
                            },
                            "measurement": {
                                "name": "measurement",
                                "available": True,
                                "version": "builtin",
                            },
                        },
                    },
                }
            ),
        )
        stage = {
            "provider": "ocr",
            "model_version_id": "model-version",
            "model_version": "v1",
            "model_checksum": "a" * 64,
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "ocr",
                    "label": "ocr",
                    "confidence": 0.9,
                    "bbox": [0.0, 0.0, 8.0, 4.0],
                    "text": "part-42",
                    "text_confidence": 0.9,
                }
            ],
            "ocr": [
                {
                    "text": "part-42",
                    "confidence": 0.9,
                    "engine_version": "5.3.0",
                    "language": "eng",
                    "accepted": True,
                    "confidence_threshold": 0.6,
                }
            ],
        }
        body = payload("stage-evidence")
        body["result"]["stage_results"] = [stage]
        body["result"]["lineage"] = {"stages": [stage]}
        event = RuntimeEventRequest.model_validate(body)

        response = await CameraService(db, storage=camera_storage).ingest_event(camera, event)

        stored = await db.get(CrystalInspectionResult, response.inspection_id)
        assert stored is not None
        assert stored.stage_results_json[0]["ocr"][0]["text"] == "part-42"
        assert stored.lineage_json["stages"][0]["model_checksum"] == "a" * 64
        assert stored.contract_version == "1.0"
        assert stored.attempt_generation == 1


@pytest.mark.asyncio
async def test_preview_rotation_retains_immutable_inspection_evidence(
    camera_database, camera_storage
):
    async with camera_database() as db:
        service = CameraService(db, storage=camera_storage)
        camera = await db.get(CrystalCamera, "camera")
        first = await service.ingest_event(
            camera, RuntimeEventRequest.model_validate(payload("first"))
        )
        old_preview = camera.preview_storage_key
        inspection = await db.get(CrystalInspection, first.inspection_id)
        evidence = inspection.image_storage_key
        assert evidence != old_preview
        await service.ingest_event(camera, RuntimeEventRequest.model_validate(payload("next")))
        assert old_preview not in camera_storage.objects
        assert camera_storage.objects[evidence] == JPEG.read_bytes()
        assert (
            await inspections.InspectionService(db, storage=camera_storage).get_evidence(
                user_id="user", inspection_id=inspection.id
            )
        )[1] == JPEG.read_bytes()


@pytest.mark.asyncio
async def test_replayed_events_do_not_refresh_heartbeat_or_replace_newer_preview(
    camera_database, camera_storage
):
    async with camera_database() as db:
        service = CameraService(db, storage=camera_storage)
        camera = await db.get(CrystalCamera, "camera")
        camera.last_heartbeat_at = datetime.now(UTC) - timedelta(days=1)
        await db.commit()
        await service.ingest_event(camera, RuntimeEventRequest.model_validate(payload("current")))
        preview = camera.preview_storage_key
        await service.ingest_event(
            camera,
            RuntimeEventRequest.model_validate(
                payload("old", datetime.now(UTC) - timedelta(days=2))
            ),
        )
        assert camera.preview_storage_key == preview
        health = await service.get_health(camera)
        assert health.stale and health.status == "offline"
        assert health.latest_frame_number == 1
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 2


@pytest.mark.asyncio
async def test_camera_ingestion_exports_distinct_execution_latency_metrics(
    camera_database, camera_storage
):
    def sample(name, labels=None):
        return REGISTRY.get_sample_value(name, labels or {}) or 0.0

    body = payload("phase9-metrics")
    body["result"].update(
        {
            "inference_latency_ms": 25,
            "end_to_end_latency_ms": 80,
        }
    )
    before = {
        "inference_count": sample("crystal_inspection_inference_duration_seconds_count"),
        "inference_sum": sample("crystal_inspection_inference_duration_seconds_sum"),
        "end_to_end_count": sample("crystal_inspection_end_to_end_duration_seconds_count"),
        "end_to_end_sum": sample("crystal_inspection_end_to_end_duration_seconds_sum"),
    }

    async with camera_database() as db:
        camera = await db.get(CrystalCamera, "camera")
        await CameraService(db, storage=camera_storage).ingest_event(
            camera, RuntimeEventRequest.model_validate(body)
        )

    assert sample("crystal_inspection_inference_duration_seconds_count") == (
        before["inference_count"] + 1
    )
    assert sample("crystal_inspection_end_to_end_duration_seconds_count") == (
        before["end_to_end_count"] + 1
    )
    assert (
        sample("crystal_inspection_inference_duration_seconds_sum") - before["inference_sum"]
        >= 0.025
    )
    assert (
        sample("crystal_inspection_end_to_end_duration_seconds_sum") - before["end_to_end_sum"]
        >= 0.08
    )


@pytest.mark.asyncio
async def test_slow_storage_does_not_block_heartbeat(camera_database, camera_storage, monkeypatch):
    application = app(camera_database, camera_storage, monkeypatch)
    camera_storage.release.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer runtime-token"},
    ) as client:
        pending = asyncio.create_task(client.post("/cameras/runtime/events", json=payload()))
        try:
            await asyncio.wait_for(camera_storage.entered.wait(), 2)
            heartbeat = await asyncio.wait_for(
                client.post(
                    "/cameras/runtime/heartbeat",
                    json={"status": "running", "metrics": payload()["health"]},
                ),
                1,
            )
            assert heartbeat.status_code == 200
        finally:
            camera_storage.release.set()
        assert (await asyncio.wait_for(pending, 2)).status_code == 200


@pytest.mark.asyncio
async def test_camera_token_cannot_attach_another_station_inspection(
    camera_database, camera_storage, monkeypatch
):
    async with camera_database() as db:
        db.add(
            CrystalInspection(
                id="foreign",
                station_id="other-station",
                model_version_id="model-version",
                image_storage_key="foreign",
                image_checksum="checksum",
                created_by_id="other",
            )
        )
        await db.commit()
    application = app(camera_database, camera_storage, monkeypatch)
    body = payload()
    body["inspection_id"] = "foreign"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer runtime-token"},
    ) as client:
        assert (await client.post("/cameras/runtime/events", json=body)).status_code == 404
    assert camera_storage.objects == {}


@pytest.mark.asyncio
async def test_two_simultaneous_identical_events_create_one_inspection(
    camera_database, camera_storage, monkeypatch
):
    application = app(camera_database, camera_storage, monkeypatch)
    body = payload()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer runtime-token"},
    ) as client:
        responses = await asyncio.wait_for(
            asyncio.gather(
                client.post("/cameras/runtime/events", json=body),
                client.post("/cameras/runtime/events", json=body),
            ),
            3,
        )
        assert all(response.status_code == 200 for response in responses)
        assert {response.json()["status"] for response in responses} == {"accepted", "duplicate"}
        assert len({response.json()["inspection_id"] for response in responses}) == 1
    assert len(camera_storage.objects) == 2  # one preview and one immutable evidence object


@pytest.mark.asyncio
async def test_revoked_runtime_cannot_finish_an_inflight_event(
    camera_database, camera_storage, monkeypatch
):
    application = app(camera_database, camera_storage, monkeypatch)
    camera_storage.release.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer runtime-token"},
    ) as client:
        pending = asyncio.create_task(client.post("/cameras/runtime/events", json=payload()))
        try:
            await asyncio.wait_for(camera_storage.entered.wait(), 2)
            async with camera_database() as db:
                (await db.get(CrystalCamera, "camera")).token_hash = hash_runtime_token(
                    "replacement-token"
                )
                await db.commit()
        finally:
            camera_storage.release.set()
        assert (await asyncio.wait_for(pending, 2)).status_code == 401
    assert camera_storage.objects == {}
    async with camera_database() as db:
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 0


@pytest.mark.asyncio
async def test_concurrent_heartbeats_do_not_double_count_capture_deltas(
    camera_database, monkeypatch
):
    missed = Mock()
    heartbeats = Mock()
    fps = Mock()
    monkeypatch.setattr(prometheus_metrics, "crystal_camera_missed_triggers_total", missed)
    monkeypatch.setattr(prometheus_metrics, "crystal_camera_heartbeats_total", heartbeats)
    monkeypatch.setattr(prometheus_metrics, "crystal_camera_fps_observed", fps)
    monkeypatch.setattr(operational_metrics, "observe_runtime_health", lambda *_args: None)
    body = payload("heartbeat")
    body["health"]["frames_acquired"] = 0
    body["health"]["frames_inferred"] = 0
    body["health"]["missed_triggers"] = 1
    request = RuntimeHeartbeatRequest.model_validate(
        {"status": "running", "metrics": body["health"]}
    )

    async with camera_database() as first_db, camera_database() as second_db:
        first = await first_db.get(CrystalCamera, "camera")
        second = await second_db.get(CrystalCamera, "camera")

        await asyncio.gather(
            CameraService(first_db).heartbeat(first, request),
            CameraService(second_db).heartbeat(second, request),
        )

    assert missed.inc.call_count == 1
    assert missed.inc.call_args.args == (1,)
    assert heartbeats.inc.call_count == 2


@pytest.mark.asyncio
async def test_retention_removes_expired_evidence_but_preserves_results(
    camera_database, camera_storage, monkeypatch
):
    monkeypatch.setattr(inspections, "ObjectStorage", lambda: camera_storage)
    async with camera_database() as db:
        service = CameraService(db, storage=camera_storage)
        camera = await db.get(CrystalCamera, "camera")
        response = await service.ingest_event(camera, RuntimeEventRequest.model_validate(payload()))
        inspection = await db.get(CrystalInspection, response.inspection_id)
        key = inspection.image_storage_key
        inspection.created_at = datetime.now(UTC) - timedelta(days=2)
        await db.commit()
        assert await inspections.cleanup_expired_evidence(db, user_id="user", retention_days=1) == 1
        assert key not in camera_storage.objects
        assert inspection.decision == "PASS" and inspection.evidence_deleted_at is not None
        with pytest.raises(inspections.HTTPException) as error:
            await inspections.InspectionService(db, storage=camera_storage).get_evidence(
                user_id="user", inspection_id=inspection.id
            )
        assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_retention_preserves_evidence_until_delivery_is_acknowledged(
    camera_database, camera_storage, monkeypatch
):
    monkeypatch.setattr(inspections, "ObjectStorage", lambda: camera_storage)
    old = datetime.now(UTC) - timedelta(days=2)
    async with camera_database() as db:
        inspection = CrystalInspection(
            id="retention-inspection",
            model_version_id="model-version",
            station_id="station",
            image_storage_key="retention-image",
            image_checksum="a" * 64,
            original_filename="frame.jpg",
            image_content_type="image/jpeg",
            created_by_id="user",
            created_at=old,
            execution_status="COMPLETED",
            decision="PASS",
        )
        integration = CrystalIndustrialIntegration(
            id="retention-integration",
            name="retention-fixture",
            protocol="mqtt",
            endpoint="mqtt://broker.local:1883",
            node_mappings_json={},
            handshake_json={},
            timeout_settings_json={},
            created_by_id="user",
        )
        trigger = CrystalIndustrialTrigger(
            id="retention-trigger",
            integration_id=integration.id,
            inspection_id=inspection.id,
            sequence_id="retention-sequence",
        )
        delivery = CrystalIndustrialDelivery(
            id="retention-delivery",
            trigger_id=trigger.id,
            delivery_key="retention-delivery-key",
            payload_json={"sequence_id": trigger.sequence_id},
            status="pending",
            created_at=old,
        )
        db.add(inspection)
        db.add(integration)
        await db.flush()
        db.add(trigger)
        await db.flush()
        db.add(delivery)
        await db.flush()
        camera_storage.objects[inspection.image_storage_key] = b"evidence"
        await db.commit()

        assert await inspections.cleanup_expired_evidence(db, user_id="user", retention_days=1) == 0
        assert inspection.image_storage_key in camera_storage.objects
        assert inspection.evidence_deleted_at is None

        delivery.status = "acknowledged"
        delivery.acknowledged_at = datetime.now(UTC)
        await db.commit()

        assert await inspections.cleanup_expired_evidence(db, user_id="user", retention_days=1) == 1
        assert inspection.image_storage_key not in camera_storage.objects
        assert inspection.evidence_deleted_at is not None


@pytest.mark.asyncio
async def test_retention_commits_each_item_before_a_later_storage_failure(
    camera_database, camera_storage, monkeypatch
):
    monkeypatch.setattr(inspections, "ObjectStorage", lambda: camera_storage)
    old = datetime.now(UTC) - timedelta(days=2)
    first_key = "retention-first-image"
    second_key = "retention-second-image"
    original_delete = inspections._storage_delete

    async def fail_second_delete(storage, key):
        if key == second_key:
            raise RuntimeError("injected retention storage failure")
        await original_delete(storage, key)

    monkeypatch.setattr(inspections, "_storage_delete", fail_second_delete)
    async with camera_database() as db:
        first = CrystalInspection(
            id="retention-first",
            model_version_id="model-version",
            station_id="station",
            image_storage_key=first_key,
            image_checksum="a" * 64,
            original_filename="first.jpg",
            image_content_type="image/jpeg",
            created_by_id="user",
            created_at=old,
            execution_status="COMPLETED",
            decision="PASS",
        )
        second = CrystalInspection(
            id="retention-second",
            model_version_id="model-version",
            station_id="station",
            image_storage_key=second_key,
            image_checksum="b" * 64,
            original_filename="second.jpg",
            image_content_type="image/jpeg",
            created_by_id="user",
            created_at=old,
            execution_status="COMPLETED",
            decision="PASS",
        )
        db.add_all([first, second])
        camera_storage.objects[first_key] = b"first"
        camera_storage.objects[second_key] = b"second"
        await db.commit()

        with pytest.raises(RuntimeError, match="injected retention storage failure"):
            await inspections.cleanup_expired_evidence(db, user_id="user", retention_days=1)

    async with camera_database() as db:
        first = await db.get(CrystalInspection, "retention-first")
        second = await db.get(CrystalInspection, "retention-second")
        assert first.evidence_deleted_at is not None
        assert second.evidence_deleted_at is None
    assert first_key not in camera_storage.objects
    assert camera_storage.objects[second_key] == b"second"


@pytest.mark.asyncio
async def test_latest_result_uses_capture_time_across_frame_counter_reset(
    camera_database, camera_storage
):
    async with camera_database() as db:
        service = CameraService(db, storage=camera_storage)
        camera = await db.get(CrystalCamera, "camera")
        old = payload("old", datetime.now(UTC) - timedelta(seconds=1))
        old["frame_number"] = 999
        await service.ingest_event(camera, RuntimeEventRequest.model_validate(old))
        await service.ingest_event(camera, RuntimeEventRequest.model_validate(payload("new")))
        assert (await service.get_health(camera)).latest_frame_number == 1
