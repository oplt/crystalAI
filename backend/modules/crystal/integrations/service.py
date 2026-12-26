import inspect
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.integrations.adapters import MqttAdapter, OpcUaAdapter, get_adapter
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
    IndustrialConnectionStatus,
    IndustrialDeliveryStatus,
)
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.recipes.models import (
    CrystalDeployment,
    CrystalRecipeVersion,
    DeploymentStatus,
)
from backend.modules.crystal.relations import require_station
from backend.modules.crystal.repository import workspace_get, workspace_select
from backend.modules.integrations.credentials import IntegrationSecretCipher

MAX_TIMEOUT_MS = 300_000


async def list_integrations(
    db: AsyncSession, *, user_id: str
) -> list[CrystalIndustrialIntegration]:
    await authorize_crystal_operator(db, user_id)
    stmt = workspace_select(CrystalIndustrialIntegration).order_by(
        CrystalIndustrialIntegration.created_at.desc()
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_integration(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalIndustrialIntegration, integration_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Industrial integration not found.")
    return entity


async def create_integration(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    name: str,
    protocol: str,
    endpoint: str,
    node_mappings: dict,
    handshake: dict,
    timeout_settings: dict,
    credentials: dict,
    certificate_pem: str | None,
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    await require_station(db, station_id)
    timeout_ms = timeout_settings.get("timeout_ms")
    if timeout_ms is not None and (
        not isinstance(timeout_ms, (int, float)) or timeout_ms <= 0 or timeout_ms > MAX_TIMEOUT_MS
    ):
        raise HTTPException(status_code=422, detail="timeout_ms must be between 1 and 300000.")
    cipher = IntegrationSecretCipher()
    entity = CrystalIndustrialIntegration(
        station_id=station_id,
        name=name,
        protocol=protocol,
        endpoint=endpoint,
        node_mappings_json=node_mappings,
        handshake_json=handshake,
        timeout_settings_json=timeout_settings,
        encrypted_credentials=cipher.encrypt(credentials) if credentials else None,
        certificate_pem=certificate_pem,
        created_by_id=user_id,
    )
    db.add(entity)
    try:
        await db.flush()
        await AuditRepository(db).log(
            "crystal.integration.created",
            user_id=user_id,
            resource_type="crystal_industrial_integration",
            resource_id=entity.id,
        )
        await db.commit()
        await db.refresh(entity)
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Industrial integration '{name}' already exists."
        ) from exc


async def update_integration(
    db: AsyncSession, *, user_id: str, integration_id: str, changes: dict
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_integration(db, user_id=user_id, integration_id=integration_id)
    await require_station(db, changes.get("station_id"))
    cipher = IntegrationSecretCipher()
    for key, value in changes.items():
        if value is None:
            continue
        if key == "node_mappings":
            entity.node_mappings_json = value
        elif key == "handshake":
            entity.handshake_json = value
        elif key == "timeout_settings":
            entity.timeout_settings_json = value
        elif key == "credentials":
            entity.encrypted_credentials = cipher.encrypt(value) if value else None
        else:
            setattr(entity, key, value)
    await db.flush()
    await AuditRepository(db).log(
        "crystal.integration.updated",
        user_id=user_id,
        resource_type="crystal_industrial_integration",
        resource_id=entity.id,
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def test_integration(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_integration(db, user_id=user_id, integration_id=integration_id)
    credentials = {}
    if entity.encrypted_credentials:
        credentials = IntegrationSecretCipher().decrypt(entity.encrypted_credentials)
    adapter = get_adapter(entity.protocol)
    check = (
        adapter.validate_configuration
        if isinstance(adapter, (OpcUaAdapter, MqttAdapter))
        else adapter.test_connection
    )
    result = check(
        endpoint=entity.endpoint,
        node_mappings=entity.node_mappings_json,
        handshake=entity.handshake_json,
        credentials=credentials,
        certificate_pem=entity.certificate_pem,
    )
    if inspect.isawaitable(result):
        result = await result
    entity.last_tested_at = datetime.now(UTC)
    entity.last_heartbeat_at = datetime.now(UTC) if result.connected and result.heartbeat else None
    entity.status = (
        IndustrialConnectionStatus.CONNECTED.value
        if result.connected
        else IndustrialConnectionStatus.CONFIG_VALID.value
        if result.configuration_valid
        else IndustrialConnectionStatus.ERROR.value
    )
    entity.last_error = None if result.connected or result.configuration_valid else result.message
    await db.flush()
    await AuditRepository(db).log(
        "crystal.integration.tested",
        user_id=user_id,
        resource_type="crystal_industrial_integration",
        resource_id=entity.id,
        metadata={"connected": result.connected},
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def heartbeat(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_integration(db, user_id=user_id, integration_id=integration_id)
    if entity.protocol in {"opcua", "mqtt"}:
        raise HTTPException(
            status_code=501,
            detail="Live OPC UA/MQTT heartbeat verification is not implemented.",
        )
    if entity.status != IndustrialConnectionStatus.ERROR.value:
        entity.status = IndustrialConnectionStatus.CONNECTED.value
    entity.last_heartbeat_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(entity)
    return entity


async def trigger_inspection(  # noqa: PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    integration_id: str,
    sequence_id: str,
    product_id: str | None,
    batch_id: str | None,
    filename: str,
    content: bytes,
    content_type: str,
) -> tuple[CrystalIndustrialTrigger, object]:
    await authorize_crystal_operator(db, user_id, editor=True)
    integration = await get_integration(db, user_id=user_id, integration_id=integration_id)
    existing = (
        await db.execute(
            workspace_select(CrystalIndustrialTrigger).where(
                CrystalIndustrialTrigger.integration_id == integration_id,
                CrystalIndustrialTrigger.sequence_id == sequence_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, None

    deployment = None
    if integration.station_id:
        deployment = (
            await db.execute(
                workspace_select(CrystalDeployment)
                .where(
                    CrystalDeployment.station_id == integration.station_id,
                    CrystalDeployment.status == DeploymentStatus.ACTIVE.value,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
    if deployment is None:
        trigger = CrystalIndustrialTrigger(
            integration_id=integration_id,
            sequence_id=sequence_id,
            product_id=product_id,
            batch_id=batch_id,
            payload_json={"filename": filename},
            status="error",
            error_message="No active deployment is configured for the integration station.",
        )
        db.add(trigger)
        await db.commit()
        await db.refresh(trigger)
        return trigger, None

    version = await workspace_get(db, CrystalRecipeVersion, deployment.recipe_version_id)
    if version is None:
        raise HTTPException(status_code=409, detail="Active recipe version is unavailable.")
    trigger = CrystalIndustrialTrigger(
        integration_id=integration_id,
        sequence_id=sequence_id,
        product_id=product_id,
        batch_id=batch_id,
        payload_json={"filename": filename},
        status="received",
    )
    db.add(trigger)
    await db.flush()

    inspection = await InspectionService(db).create_inspection(
        user_id=user_id,
        model_version_id=version.model_version_id,
        filename=filename,
        content=content,
        content_type=content_type,
        rules=version.rules_json,
        idempotency_key=f"industrial:{integration_id}:{sequence_id}",
        station_id=integration.station_id,
        recipe_version_id=version.id,
        deployment_id=deployment.id,
        product_id=product_id,
        batch_id=batch_id,
        industrial_sequence_id=sequence_id,
    )
    trigger.inspection_id = inspection.id
    trigger.status = "inspection_queued"
    delivery_payload = {
        "sequence_id": sequence_id,
        "product_id": product_id,
        "batch_id": batch_id,
        "inspection_id": inspection.id,
        "status": "queued",
        "ready": True,
        "busy": True,
        "result": None,
        "ack_required": True,
    }
    delivery = CrystalIndustrialDelivery(
        trigger_id=trigger.id,
        delivery_key=f"{integration_id}:{sequence_id}",
        payload_json=delivery_payload,
    )
    db.add(delivery)
    await db.commit()
    await db.refresh(trigger)
    return trigger, inspection


async def acknowledge_delivery(
    db: AsyncSession, *, user_id: str, delivery_id: str
) -> CrystalIndustrialDelivery:
    await authorize_crystal_operator(db, user_id, editor=True)
    delivery = await db.scalar(
        workspace_select(CrystalIndustrialDelivery)
        .where(CrystalIndustrialDelivery.id == delivery_id)
        .with_for_update()
    )
    if delivery is None:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    trigger = await workspace_get(db, CrystalIndustrialTrigger, delivery.trigger_id)
    if trigger is None:
        raise HTTPException(status_code=404, detail="Industrial trigger not found.")
    integration = await workspace_get(db, CrystalIndustrialIntegration, trigger.integration_id)
    if integration is None:
        raise HTTPException(status_code=404, detail="Industrial integration not found.")
    if delivery.status == IndustrialDeliveryStatus.ACKNOWLEDGED.value:
        return delivery
    if delivery.status != IndustrialDeliveryStatus.DELIVERED.value:
        raise HTTPException(status_code=409, detail="Delivery has not been sent.")
    delivery.status = IndustrialDeliveryStatus.ACKNOWLEDGED.value
    delivery.acknowledged_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def replay_deliveries(
    db: AsyncSession, *, user_id: str, integration_id: str, limit: int = 100
) -> list[CrystalIndustrialDelivery]:
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    stmt = (
        workspace_select(CrystalIndustrialDelivery)
        .join(
            CrystalIndustrialTrigger,
            CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
        )
        .where(
            CrystalIndustrialTrigger.integration_id == integration_id,
            CrystalIndustrialDelivery.status.in_(
                {
                    IndustrialDeliveryStatus.PENDING.value,
                    IndustrialDeliveryStatus.FAILED.value,
                }
            ),
        )
        .order_by(CrystalIndustrialDelivery.created_at.asc())
        .limit(limit)
        .with_for_update(of=CrystalIndustrialDelivery)
    )
    items = list((await db.execute(stmt)).scalars().all())
    for item in items:
        item.status = IndustrialDeliveryStatus.PENDING.value
        item.next_attempt_at = datetime.now(UTC)
    await db.commit()
    return items


async def list_triggers(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> list[CrystalIndustrialTrigger]:
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    stmt = (
        workspace_select(CrystalIndustrialTrigger)
        .where(CrystalIndustrialTrigger.integration_id == integration_id)
        .order_by(CrystalIndustrialTrigger.created_at.desc())
        .limit(100)
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_deliveries(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> list[CrystalIndustrialDelivery]:
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    stmt = (
        workspace_select(CrystalIndustrialDelivery)
        .join(
            CrystalIndustrialTrigger,
            CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
        )
        .where(CrystalIndustrialTrigger.integration_id == integration_id)
        .order_by(CrystalIndustrialDelivery.created_at.desc())
        .limit(100)
    )
    return list((await db.execute(stmt)).scalars().all())


async def record_inspection_result(
    db: AsyncSession,
    *,
    inspection_id: str,
    status: str,
    decision: str | None,
    error_message: str | None = None,
) -> None:
    trigger_result = await db.execute(
        workspace_select(CrystalIndustrialTrigger).where(
            CrystalIndustrialTrigger.inspection_id == inspection_id
        )
    )
    trigger = trigger_result.scalar_one_or_none()
    if inspect.isawaitable(trigger):
        trigger = await trigger
    if not isinstance(trigger, CrystalIndustrialTrigger):
        return
    delivery_result = await db.execute(
        workspace_select(CrystalIndustrialDelivery)
        .where(CrystalIndustrialDelivery.trigger_id == trigger.id)
        .with_for_update()
    )
    delivery = delivery_result.scalar_one_or_none()
    if inspect.isawaitable(delivery):
        delivery = await delivery
    if not isinstance(delivery, CrystalIndustrialDelivery):
        return
    payload = dict(delivery.payload_json)
    payload.update(
        {
            "status": status,
            "ready": True,
            "busy": False,
            "result": decision,
            "error": error_message,
            "ack_required": True,
        }
    )
    if payload == delivery.payload_json:
        return
    delivery.payload_json = payload
    delivery.status = IndustrialDeliveryStatus.PENDING.value
    delivery.delivered_at = None
    delivery.acknowledged_at = None
    await db.flush()
