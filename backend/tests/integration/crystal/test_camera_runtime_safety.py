"""Authentication, duplicate ingestion, storage latency and evidence retention."""

import asyncio
import base64
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from backend.core.db.dependencies import get_db
from backend.modules.crystal.cameras import router
from backend.modules.crystal.cameras.models import CrystalCamera, CrystalCameraEvent
from backend.modules.crystal.cameras.schemas import RuntimeEventRequest
from backend.modules.crystal.cameras.service import CameraService, hash_runtime_token
from backend.modules.crystal.inspections import service as inspections
from backend.modules.crystal.inspections.models import CrystalInspection
from backend.tests.integration.crystal.conftest import JPEG
from fastapi import FastAPI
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
