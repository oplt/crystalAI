"""Industrial delivery state against a disposable PostgreSQL schema."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.modules.crystal.inspections import service as inspection_service_module
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    CrystalInspectionDispatchOutbox,
    CrystalInspectionResult,
)
from backend.modules.crystal.inspections.runtime import RuntimeInferenceResponse
from backend.modules.crystal.inspections.service import InspectionService, persist_runtime_result
from backend.modules.crystal.integrations import delivery as delivery_state
from backend.modules.crystal.integrations import service
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.integrations.repository import delivery_key_for
from backend.modules.crystal.integrations.schemas import (
    IndustrialBrokerAckRequest,
    IndustrialDownstreamAckRequest,
)
from backend.modules.crystal.model_registry.models import CrystalModel, CrystalModelVersion
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipe,
    CrystalRecipeVersion,
)
from backend.modules.crystal.stations.models import CrystalStation
from backend.modules.identity.models import User
from fastapi import HTTPException
from sqlalchemy import MetaData, func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

PNG = b"\x89PNG\r\n\x1a\ninspection-test"
logger = logging.getLogger(__name__)


class _Storage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}


def _patch_storage(monkeypatch, storage: _Storage) -> None:
    async def put(_storage, key, content, *, content_type):
        del _storage, content_type
        storage.objects[key] = content

    async def delete(_storage, key):
        del _storage
        storage.objects.pop(key, None)

    monkeypatch.setattr(inspection_service_module, "_storage_put", put)
    monkeypatch.setattr(inspection_service_module, "_storage_delete", delete)


async def _trigger(db, *, sequence_id: str, content: bytes = PNG):
    return await service.trigger_inspection(
        db,
        user_id="user",
        integration_id="integration",
        sequence_id=sequence_id,
        product_id="product-1",
        batch_id="batch-1",
        filename="part.png",
        content=content,
        content_type="image/png",
    )


@pytest_asyncio.fixture
async def sessions():
    url = os.environ.get("CRYSTAL_CAMERA_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set CRYSTAL_CAMERA_TEST_DATABASE_URL to disposable PostgreSQL")
    schema = f"industrial_test_{uuid4().hex}"
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    metadata = MetaData()
    for model in (
        User,
        CrystalWorkspaceMember,
        CrystalStation,
        CrystalModel,
        CrystalModelVersion,
        CrystalRecipe,
        CrystalRecipeVersion,
        CrystalDeployment,
        CrystalInspection,
        CrystalInspectionResult,
        CrystalInspectionDispatchOutbox,
        CrystalIndustrialIntegration,
        CrystalIndustrialTrigger,
        CrystalIndustrialDelivery,
    ):
        model.__table__.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id="user", email="industrial@example.test", password_hash="test-only"))  # noqa: S106
        await db.flush()
        db.add(CrystalWorkspaceMember(user_id="user", role="owner"))
        db.add(CrystalStation(id="station", name="fixture", created_by_id="user"))
        db.add(CrystalModel(id="model", name="fixture", created_by_id="user"))
        db.add(CrystalRecipe(id="recipe", name="fixture", status="published", created_by_id="user"))
        db.add(
            CrystalIndustrialIntegration(
                id="integration",
                name="test",
                protocol="mqtt",
                endpoint="mqtts://example.test",
                station_id="station",
                node_mappings_json={
                    "trigger_topic": "factory/trigger",
                    "result_topic": "factory/result",
                    "heartbeat_topic": "factory/heartbeat",
                    "ack_topic": "factory/ack",
                },
                timeout_settings_json={"trigger_expiry_seconds": 300},
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalModelVersion(
                id="model-version",
                model_id="model",
                version="v1",
                storage_key="artifact",
                checksum="a" * 64,
                status="approved",
                metadata_json={"provider": "mock"},
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalRecipeVersion(
                id="recipe-version",
                recipe_id="recipe",
                model_version_id="model-version",
                version="v1",
                status="published",
                checksum="b" * 64,
                rules_json=[],
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalDeployment(
                id="deployment",
                station_id="station",
                recipe_version_id="recipe-version",
                activated_by_id="user",
            )
        )
        db.add(
            CrystalIndustrialTrigger(
                id="trigger",
                integration_id="integration",
                sequence_id="1",
                inspection_id="inspection",
                product_id="product-a",
                request_fingerprint="a" * 64,
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        await db.flush()
        db.add(
            CrystalIndustrialDelivery(
                id="delivery",
                trigger_id="trigger",
                delivery_key=delivery_key_for("integration", "1"),
                payload_json={"status": "queued"},
            )
        )
        await db.commit()
    try:
        yield factory
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


@pytest.mark.asyncio
async def test_replay_and_acknowledgement_track_actual_delivery(sessions):
    async with sessions() as db:
        await service.record_inspection_result(
            db, inspection_id="inspection", status="completed", decision="PASS"
        )
        await db.commit()

    async def replay():
        async with sessions() as db:
            return await service.replay_deliveries(db, user_id="user", integration_id="integration")

    await asyncio.gather(replay(), replay())
    async with sessions() as db:
        delivery = await db.get(CrystalIndustrialDelivery, "delivery")
        assert delivery.status == "pending"
        assert delivery.attempt_count == 0
        assert delivery.broker_acked_at is None
        assert delivery.acknowledged_at is None
        with pytest.raises(HTTPException) as error:
            await service.acknowledge_delivery(db, user_id="user", delivery_id="delivery")
        assert error.value.status_code == 409
        await db.rollback()
        delivery = await db.get(CrystalIndustrialDelivery, "delivery")
        delivery.status = "delivered"
        await db.commit()
        ack = await service.acknowledge_delivery(db, user_id="user", delivery_id="delivery")
        acknowledged_at = ack.acknowledged_at
        ack = await service.acknowledge_delivery(db, user_id="user", delivery_id="delivery")
        assert ack.acknowledged_at == acknowledged_at
        await service.record_inspection_result(
            db, inspection_id="inspection", status="completed", decision="PASS"
        )
        assert ack.status == "acknowledged"


@pytest.mark.asyncio
async def test_trigger_transaction_is_visible_before_immediate_worker_completion(
    sessions, monkeypatch
):
    storage = _Storage()
    _patch_storage(monkeypatch, storage)

    async def immediate_worker(inspection_id: str) -> None:
        async with sessions() as worker_db:
            inspection = await worker_db.get(CrystalInspection, inspection_id)
            trigger = await worker_db.scalar(
                select(CrystalIndustrialTrigger).where(
                    CrystalIndustrialTrigger.inspection_id == inspection_id
                )
            )
            assert inspection is not None
            assert trigger is not None
            delivery = await worker_db.scalar(
                select(CrystalIndustrialDelivery).where(
                    CrystalIndustrialDelivery.trigger_id == trigger.id
                )
            )
            outbox = await worker_db.scalar(
                select(CrystalInspectionDispatchOutbox).where(
                    CrystalInspectionDispatchOutbox.inspection_id == inspection_id
                )
            )
            assert delivery is not None and delivery.payload_json["status"] == "queued"
            assert outbox is not None and outbox.status == "pending"
            await persist_runtime_result(
                worker_db,
                inspection,
                RuntimeInferenceResponse(
                    inspection_id=inspection_id,
                    model_version_id="model-version",
                    model_version="v1",
                    rule_evaluation={"decision": "PASS", "results": []},
                ),
            )

    monkeypatch.setattr(inspection_service_module, "_publish_inspection", immediate_worker)
    async with sessions() as db:
        trigger, inspection = await _trigger(db, sequence_id="immediate")

    assert inspection is not None
    assert trigger.status == "completed"
    async with sessions() as db:
        stored_trigger = await db.get(CrystalIndustrialTrigger, trigger.id)
        stored_inspection = await db.get(CrystalInspection, inspection.id)
        result = await db.get(CrystalInspectionResult, inspection.id)
        delivery = await db.scalar(
            select(CrystalIndustrialDelivery).where(
                CrystalIndustrialDelivery.trigger_id == trigger.id
            )
        )
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection.id
            )
        )
        assert stored_trigger.status == "completed"
        assert stored_inspection.execution_status == "COMPLETED"
        assert result.decision == "PASS"
        assert delivery.payload_json["result"] == "PASS"
        assert delivery.payload_json["decision"] == "PASS"
        assert delivery.payload_json["event_id"]
        assert delivery.payload_json["issued_at"]
        assert delivery.payload_json["inspection_id"] == inspection.id
        assert delivery.status == "pending"
        assert outbox.status == "published"


@pytest.mark.asyncio
async def test_storage_outage_commits_no_trigger_or_inspection(sessions, monkeypatch):
    _patch_storage(monkeypatch, _Storage())
    async with sessions() as db:

        async def fail_put(_storage, _key, _content, **_kwargs):
            raise OSError("injected storage outage")

        monkeypatch.setattr(inspection_service_module, "_storage_put", fail_put)
        with pytest.raises(OSError, match="storage outage"):
            await _trigger(db, sequence_id="storage-outage")
        await db.rollback()

        # The fixture seeds one trigger and one delivery; no new rows may appear.
        assert await db.scalar(select(func.count()).select_from(CrystalIndustrialTrigger)) == 1
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 0
        assert await db.scalar(select(func.count()).select_from(CrystalIndustrialDelivery)) == 1


@pytest.mark.asyncio
async def test_trigger_crash_before_commit_rolls_back_rows_and_cleans_evidence(
    sessions, monkeypatch
):
    storage = _Storage()
    _patch_storage(monkeypatch, storage)
    async with sessions() as db:
        original_commit = db.commit

        async def fail_before_commit() -> None:
            raise RuntimeError("simulated process failure before commit")

        monkeypatch.setattr(db, "commit", fail_before_commit)
        with pytest.raises(RuntimeError, match="before commit"):
            await _trigger(db, sequence_id="before-commit")
        monkeypatch.setattr(db, "commit", original_commit)
        assert await db.scalar(select(func.count()).select_from(CrystalIndustrialTrigger)) == 1
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 0
        assert (
            await db.scalar(select(func.count()).select_from(CrystalInspectionDispatchOutbox)) == 0
        )
    assert storage.objects == {}


@pytest.mark.asyncio
async def test_trigger_crash_after_commit_leaves_replayable_dispatch_event(sessions, monkeypatch):
    storage = _Storage()
    _patch_storage(monkeypatch, storage)
    original_dispatch = InspectionService.dispatch_inspection_outbox

    async def crash_before_publish(_service, **_kwargs) -> int:
        raise RuntimeError("simulated crash after commit")

    monkeypatch.setattr(InspectionService, "dispatch_inspection_outbox", crash_before_publish)
    async with sessions() as db:
        with pytest.raises(RuntimeError, match="after commit"):
            await _trigger(db, sequence_id="after-commit")

    async with sessions() as db:
        trigger = await db.scalar(
            select(CrystalIndustrialTrigger).where(
                CrystalIndustrialTrigger.integration_id == "integration",
                CrystalIndustrialTrigger.sequence_id == "after-commit",
            )
        )
        inspection = await db.get(CrystalInspection, trigger.inspection_id)
        delivery = await db.scalar(
            select(CrystalIndustrialDelivery).where(
                CrystalIndustrialDelivery.trigger_id == trigger.id
            )
        )
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection.id
            )
        )
        assert inspection is not None
        assert delivery.payload_json["status"] == "queued"
        assert outbox.status == "pending"

    monkeypatch.setattr(InspectionService, "dispatch_inspection_outbox", original_dispatch)
    monkeypatch.setattr(inspection_service_module, "_publish_inspection", AsyncMock())
    async with sessions() as db:
        assert await InspectionService(db).dispatch_inspection_outbox(limit=10) == 1
    async with sessions() as db:
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection.id
            )
        )
        assert outbox.status == "published"


@pytest.mark.asyncio
async def test_duplicate_sequence_fingerprint_and_concurrent_insert_are_idempotent(
    sessions, monkeypatch
):
    storage = _Storage()
    _patch_storage(monkeypatch, storage)
    publish = AsyncMock()
    monkeypatch.setattr(inspection_service_module, "_publish_inspection", publish)

    async def submit():
        async with sessions() as db:
            return await _trigger(db, sequence_id="duplicate")

    first, second = await asyncio.gather(submit(), submit())
    assert first[0].id == second[0].id
    assert first[1].id == second[1].id
    assert publish.await_count == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(CrystalIndustrialTrigger)) == 2
        assert await db.scalar(select(func.count()).select_from(CrystalInspection)) == 1
        assert await db.scalar(select(func.count()).select_from(CrystalIndustrialDelivery)) == 2
        assert (
            await db.scalar(select(func.count()).select_from(CrystalInspectionDispatchOutbox)) == 1
        )
        with pytest.raises(HTTPException) as error:
            await _trigger(db, sequence_id="duplicate", content=PNG + b"-different")
        assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_broker_outage_keeps_inspection_dispatch_pending_for_retry(sessions, monkeypatch):
    storage = _Storage()
    _patch_storage(monkeypatch, storage)
    publish = AsyncMock(side_effect=ConnectionError("broker unavailable"))
    monkeypatch.setattr(inspection_service_module, "_publish_inspection", publish)

    async with sessions() as db:
        trigger, inspection = await _trigger(db, sequence_id="broker-outage")
    assert trigger.inspection_id == inspection.id
    async with sessions() as db:
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection.id
            )
        )
        delivery = await db.scalar(
            select(CrystalIndustrialDelivery).where(
                CrystalIndustrialDelivery.trigger_id == trigger.id
            )
        )
        assert outbox.status == "pending" and outbox.attempts == 1
        assert delivery.payload_json["status"] == "queued"
        outbox.available_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()

    monkeypatch.setattr(inspection_service_module, "_publish_inspection", AsyncMock())
    async with sessions() as db:
        assert await InspectionService(db).dispatch_inspection_outbox(limit=10) == 1
    async with sessions() as db:
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == inspection.id
            )
        )
        assert outbox.status == "published" and outbox.attempts == 2


@pytest.mark.asyncio
async def test_runtime_broker_ack_precedes_downstream_ack(sessions):
    async with sessions() as db:
        await service.record_inspection_result(
            db, inspection_id="inspection", status="completed", decision="PASS"
        )
        await db.commit()

    async with sessions() as db:
        delivery = await db.get(CrystalIndustrialDelivery, "delivery")
        assert delivery.status == "pending"
        pending = await service.runtime_pending_deliveries(db, station_id="station")
        assert [item.id for item in pending] == ["delivery"]
        assert pending[0].sequence_id == "1"
        assert pending[0].product_id == "product-a"
        assert pending[0].result_topic == "factory/result"
        assert pending[0].payload_json["decision"] == "PASS"
        assert pending[0].payload_json["event_id"]

        wrong = IndustrialDownstreamAckRequest(sequence_id="999")
        with pytest.raises(HTTPException) as error:
            await service.runtime_acknowledge(
                db, user_id="user", station_id="station", payload=wrong
            )
        assert error.value.status_code == 409

        delivered = await service.runtime_broker_ack(
            db,
            user_id="user",
            station_id="station",
            delivery_id="delivery",
            payload=IndustrialBrokerAckRequest(broker_message_id="mid-1"),
        )
        assert delivered.status == "delivered"
        assert delivered.broker_message_id == "mid-1"
        assert delivered.broker_acked_at is not None
        assert delivered.acknowledged_at is None
        repeated = await service.runtime_broker_ack(
            db,
            user_id="user",
            station_id="station",
            delivery_id="delivery",
            payload=IndustrialBrokerAckRequest(broker_message_id="mid-1"),
        )
        assert repeated.status == "delivered"
        with pytest.raises(HTTPException) as mismatched_broker_ack:
            await service.runtime_broker_ack(
                db,
                user_id="user",
                station_id="station",
                delivery_id="delivery",
                payload=IndustrialBrokerAckRequest(broker_message_id="mid-other"),
            )
        assert mismatched_broker_ack.value.status_code == 409

        mismatched = IndustrialDownstreamAckRequest(sequence_id="1", product_id="product-b")
        with pytest.raises(HTTPException) as product_error:
            await service.runtime_acknowledge(
                db, user_id="user", station_id="station", payload=mismatched
            )
        assert product_error.value.status_code == 409

        acknowledged = await service.runtime_acknowledge(
            db,
            user_id="user",
            station_id="station",
            payload=IndustrialDownstreamAckRequest(sequence_id="1"),
        )
        assert acknowledged.status == "acknowledged"
        assert acknowledged.acknowledged_at is not None


@pytest.mark.asyncio
async def test_expired_duplicate_returns_original_outcome_without_new_inspection(sessions):
    async with sessions() as db:
        trigger = await db.get(CrystalIndustrialTrigger, "trigger")
        trigger.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()

    repo_holder = {}
    async with sessions() as db:
        trigger = await db.get(CrystalIndustrialTrigger, "trigger")
        from backend.modules.crystal.integrations.repository import (  # noqa: PLC0415
            IndustrialRepository,
        )

        repo_holder["repo"] = IndustrialRepository(db)
        resolved, _inspection = await service._resolve_trigger_duplicate(
            db,
            repo_holder["repo"],
            trigger,
            request_fingerprint=trigger.request_fingerprint,
        )
        assert resolved.inspection_id == "inspection"
        inspection_count = await db.scalar(select(func.count()).select_from(CrystalInspection))
        assert inspection_count == 0
        outbox = await db.scalar(
            select(CrystalInspectionDispatchOutbox).where(
                CrystalInspectionDispatchOutbox.inspection_id == "inspection"
            )
        )
        assert outbox is None
        assert delivery_state.trigger_is_expired(resolved)


@pytest.mark.asyncio
async def test_delivery_failures_are_fenced_retried_and_manually_replayable(sessions):
    async with sessions() as db:
        await service.record_inspection_result(
            db, inspection_id="inspection", status="completed", decision="PASS"
        )
        delivery = await db.get(CrystalIndustrialDelivery, "delivery")
        delivery.attempt_count = delivery_state.MAX_DELIVERY_ATTEMPTS - 1
        await db.commit()

    async with sessions() as db:
        delivery = await service.runtime_delivery_failure(
            db,
            user_id="user",
            station_id="station",
            delivery_id="delivery",
            error_type="TimeoutError",
            attempt_number=delivery_state.MAX_DELIVERY_ATTEMPTS,
        )
        assert delivery.status == "failed"
        assert delivery.attempt_count == delivery_state.MAX_DELIVERY_ATTEMPTS

        duplicate = await service.runtime_delivery_failure(
            db,
            user_id="user",
            station_id="station",
            delivery_id="delivery",
            error_type="TimeoutError",
            attempt_number=delivery_state.MAX_DELIVERY_ATTEMPTS,
        )
        assert duplicate.attempt_count == delivery_state.MAX_DELIVERY_ATTEMPTS

        replayed = await service.replay_deliveries(db, user_id="user", integration_id="integration")
        assert [item.id for item in replayed] == ["delivery"]
        assert replayed[0].status == "pending"
        assert replayed[0].attempt_count == 0
        assert replayed[0].next_attempt_at is not None


@pytest.mark.asyncio
async def test_phase9_product_trigger_to_durable_acknowledged_trace(sessions, monkeypatch):
    _patch_storage(monkeypatch, _Storage())
    monkeypatch.setattr(inspection_service_module, "_publish_inspection", AsyncMock())
    trace_id = "phase9-durable-trace-001"
    sequence_id = "phase9-trace-sequence"
    async with sessions() as db:
        trigger, inspection = await _trigger(db, sequence_id=sequence_id, content=PNG)
        trigger_id = trigger.id
        inspection_id = inspection.id
        product_id = trigger.product_id
        await db.commit()

    async with sessions() as db:
        inspection = await db.get(CrystalInspection, inspection_id)
        await persist_runtime_result(
            db,
            inspection,
            RuntimeInferenceResponse(
                inspection_id=inspection_id,
                model_version_id="model-version",
                model_version="v1",
                inference_latency_ms=12,
                runtime_latency_ms=30,
                rule_evaluation={"decision": "PASS", "results": []},
            ),
        )
        delivery = await db.scalar(
            select(CrystalIndustrialDelivery).where(
                CrystalIndustrialDelivery.trigger_id == trigger_id
            )
        )
        assert delivery is not None and delivery.status == "pending"
        delivery_id = delivery.id
        pending = await service.runtime_pending_deliveries(db, station_id="station")
        assert [item.id for item in pending] == [delivery_id]
        assert pending[0].payload_json["inspection_id"] == inspection_id
        assert pending[0].payload_json["product_id"] == product_id

        from backend.modules.crystal.integrations.repository import (  # noqa: PLC0415
            IndustrialRepository,
        )

        class TracePublisher:
            def publish_result(self, *, topic, qos, payload):
                assert topic == "factory/result"
                assert qos == 1
                assert b"phase9-trace-sequence" in payload
                return delivery_state.BrokerAcknowledgement(
                    broker_message_id="phase9-broker-message",
                    acknowledged_at=datetime.now(UTC),
                )

        repo = IndustrialRepository(db)
        integration = await repo.get_integration("integration")
        assert integration is not None
        assert (
            await delivery_state.publish_pending_results(
                db,
                repo,
                integration,
                TracePublisher(),
                result_topic="factory/result",
                publish_qos=1,
            )
            == 1
        )
        await db.commit()
        delivered = await db.get(CrystalIndustrialDelivery, delivery_id)
        assert delivered.status == "delivered"
        assert delivered.acknowledged_at is None
        acknowledged = await service.runtime_acknowledge(
            db,
            user_id="user",
            station_id="station",
            payload=IndustrialDownstreamAckRequest(sequence_id=sequence_id, product_id=product_id),
        )
        assert acknowledged.status == "acknowledged"
        assert acknowledged.broker_acked_at is not None
        assert acknowledged.acknowledged_at is not None
        logger.info(
            "phase9_durable_trace %s",
            {
                "trace_id": trace_id,
                "product_id": product_id,
                "sequence_id": sequence_id,
                "inspection_id": inspection_id,
                "delivery_id": delivery_id,
                "broker_message_id": acknowledged.broker_message_id,
                "status": acknowledged.status,
            },
        )
