"""Industrial delivery state against a disposable PostgreSQL schema."""

import asyncio
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.modules.crystal.integrations import service
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.models import CrystalWorkspaceMember
from backend.modules.identity.models import User
from fastapi import HTTPException
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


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
        db.add(
            CrystalIndustrialIntegration(
                id="integration",
                name="test",
                protocol="mqtt",
                endpoint="mqtts://example.test",
                created_by_id="user",
            )
        )
        await db.flush()
        db.add(
            CrystalIndustrialTrigger(
                id="trigger",
                integration_id="integration",
                sequence_id="1",
                inspection_id="inspection",
            )
        )
        await db.flush()
        db.add(
            CrystalIndustrialDelivery(
                id="delivery",
                trigger_id="trigger",
                delivery_key="1",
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
