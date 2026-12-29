"""Industrial integration use cases: configuration, triggers and durable results."""

import base64
import binascii
import hashlib
import inspect
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.core.config import settings
from backend.modules.crystal.inspections.models import (
    CrystalInspection,
    ExecutionStatus,
    InspectionDecision,
)
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.integrations import delivery as delivery_state
from backend.modules.crystal.integrations.adapters import (
    MqttAdapter,
    OpcUaAdapter,
    get_adapter,
    mqtt_allowed_hosts,
)
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialIntegration,
    CrystalIndustrialTrigger,
    IndustrialConnectionStatus,
    IndustrialDeliveryStatus,
)
from backend.modules.crystal.integrations.repository import (
    IndustrialRepository,
    delivery_key_for,
)
from backend.modules.crystal.integrations.schemas import (
    IndustrialBrokerAckRequest,
    IndustrialConnectionReportRequest,
    IndustrialDownstreamAckRequest,
    IndustrialPendingDelivery,
    IndustrialRuntimeConfigResponse,
    IndustrialRuntimeTriggerRequest,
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
RUNTIME_DELIVERY_LIMIT = 100


@dataclass(frozen=True)
class _TriggerRequest:
    integration_id: str
    sequence_id: str
    product_id: str | None
    batch_id: str | None
    filename: str
    content: bytes
    content_type: str
    issued_at: datetime | None = None
    expires_at: datetime | None = None
    camera_id: str | None = None
    captured_at: datetime | None = None
    acquisition_started_at: datetime | None = None
    acquisition_ended_at: datetime | None = None
    frame_number: int | None = None
    source_generation: int | None = None


@dataclass(frozen=True)
class _ActiveTriggerContext:
    integration: CrystalIndustrialIntegration
    deployment: CrystalDeployment
    version: CrystalRecipeVersion


def _repo(db: AsyncSession) -> IndustrialRepository:
    return IndustrialRepository(db)


def _trigger_request_fingerprint(request: _TriggerRequest) -> str:
    canonical = {
        "integration_id": request.integration_id,
        "sequence_id": request.sequence_id,
        "product_id": request.product_id,
        "batch_id": request.batch_id,
        "filename": request.filename,
        "content_type": request.content_type.split(";", 1)[0].strip().lower(),
        "content_sha256": hashlib.sha256(request.content).hexdigest(),
        "camera_id": request.camera_id,
        "captured_at": request.captured_at.isoformat() if request.captured_at else None,
        "acquisition_started_at": (
            request.acquisition_started_at.isoformat() if request.acquisition_started_at else None
        ),
        "acquisition_ended_at": (
            request.acquisition_ended_at.isoformat() if request.acquisition_ended_at else None
        ),
        "frame_number": request.frame_number,
        "source_generation": request.source_generation,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def _ensure_trigger_delivery(
    repo: IndustrialRepository,
    trigger: CrystalIndustrialTrigger,
    inspection: Any = None,
    *,
    reset_pending: bool = True,
) -> CrystalIndustrialDelivery:
    payload = delivery_state.build_delivery_payload(trigger, inspection)
    return await repo.ensure_delivery(trigger, payload, reset_pending=reset_pending)


def _capture_payload_json(request: _TriggerRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "filename": request.filename,
        "content_type": request.content_type,
    }
    if request.camera_id is not None:
        payload["capture"] = {
            "camera_id": request.camera_id,
            "captured_at": request.captured_at.isoformat() if request.captured_at else None,
            "acquisition_started_at": (
                request.acquisition_started_at.isoformat()
                if request.acquisition_started_at
                else None
            ),
            "acquisition_ended_at": (
                request.acquisition_ended_at.isoformat() if request.acquisition_ended_at else None
            ),
            "frame_number": request.frame_number,
            "source_generation": request.source_generation,
        }
    return payload


async def _resolve_trigger_duplicate(
    db: AsyncSession,
    repo: IndustrialRepository,
    trigger: CrystalIndustrialTrigger,
    *,
    request_fingerprint: str,
) -> tuple[CrystalIndustrialTrigger, Any]:
    if trigger.request_fingerprint is None or trigger.request_fingerprint != request_fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Sequence ID was already used with a different request payload.",
        )
    inspection = (
        await workspace_get(db, CrystalInspection, trigger.inspection_id)
        if trigger.inspection_id is not None
        else None
    )
    await _ensure_trigger_delivery(repo, trigger, inspection, reset_pending=False)
    if inspection is not None and inspection.execution_status == ExecutionStatus.QUEUED.value:
        await InspectionService(db).repo.ensure_dispatch_event(inspection.id)
    await db.commit()
    if inspection is not None and inspection.execution_status == ExecutionStatus.QUEUED.value:
        await InspectionService(db).dispatch_inspection_outbox(inspection_id=inspection.id)
    return trigger, inspection


async def _persist_unconfigured_trigger(
    db: AsyncSession,
    repo: IndustrialRepository,
    integration_id: str,
    request: _TriggerRequest,
    fingerprint: str,
) -> tuple[CrystalIndustrialTrigger, None]:
    trigger = None
    try:
        trigger = await repo.create_trigger(
            integration_id=integration_id,
            sequence_id=request.sequence_id,
            product_id=request.product_id,
            batch_id=request.batch_id,
            request_fingerprint=fingerprint,
            issued_at=request.issued_at,
            expires_at=request.expires_at,
            payload_json=_capture_payload_json(request),
            status="error",
            error_message="No active deployment is configured for the integration station.",
        )
        await _ensure_trigger_delivery(repo, trigger)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await repo.find_sequence_trigger(
            integration_id=integration_id, sequence_id=request.sequence_id
        )
        if existing is not None:
            return await _resolve_trigger_duplicate(
                db, repo, existing, request_fingerprint=fingerprint
            )
        raise
    await db.refresh(trigger)
    return trigger, None


async def _persist_trigger_inspection(
    db: AsyncSession,
    repo: IndustrialRepository,
    *,
    user_id: str,
    context: _ActiveTriggerContext,
    request: _TriggerRequest,
    fingerprint: str,
) -> tuple[CrystalIndustrialTrigger, Any]:
    integration = context.integration
    integration_id = integration.id
    deployment = context.deployment
    version = context.version
    inspection_service = InspectionService(db)
    evidence_key: str | None = None
    trigger: CrystalIndustrialTrigger
    try:
        trigger = await repo.create_trigger(
            integration_id=integration.id,
            sequence_id=request.sequence_id,
            product_id=request.product_id,
            batch_id=request.batch_id,
            request_fingerprint=fingerprint,
            issued_at=request.issued_at,
            expires_at=request.expires_at,
            payload_json=_capture_payload_json(request),
            status="received",
        )
        inspection, evidence_key = await inspection_service.create_inspection_in_transaction(
            user_id=user_id,
            model_version_id=version.model_version_id,
            filename=request.filename,
            content=request.content,
            content_type=request.content_type,
            rules=version.rules_json,
            idempotency_key=f"industrial:{integration_id}:{request.sequence_id}",
            station_id=integration.station_id,
            recipe_version_id=version.id,
            deployment_id=deployment.id,
            product_id=request.product_id,
            batch_id=request.batch_id,
            industrial_sequence_id=request.sequence_id,
        )
        await inspection_service.repo.ensure_dispatch_event(inspection.id)
        trigger.inspection_id = inspection.id
        trigger.status = "inspection_queued"
        await _ensure_trigger_delivery(repo, trigger, inspection)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        await inspection_service.discard_uncommitted_upload(evidence_key)
        existing = await repo.find_sequence_trigger(
            integration_id=integration_id, sequence_id=request.sequence_id
        )
        if existing is not None:
            return await _resolve_trigger_duplicate(
                db, repo, existing, request_fingerprint=fingerprint
            )
        raise
    except Exception:
        await db.rollback()
        existing = await repo.find_sequence_trigger(
            integration_id=integration_id, sequence_id=request.sequence_id
        )
        if existing is not None and existing.request_fingerprint == fingerprint:
            stored_inspection = (
                await workspace_get(db, CrystalInspection, existing.inspection_id)
                if existing.inspection_id is not None
                else None
            )
            if evidence_key is not None and (
                stored_inspection is None or stored_inspection.image_storage_key != evidence_key
            ):
                await inspection_service.discard_uncommitted_upload(evidence_key)
            return await _resolve_trigger_duplicate(
                db, repo, existing, request_fingerprint=fingerprint
            )
        await inspection_service.discard_uncommitted_upload(evidence_key)
        raise
    except BaseException:
        await db.rollback()
        await inspection_service.discard_uncommitted_upload(evidence_key)
        raise
    if trigger is None:
        raise RuntimeError("Inspection trigger was not persisted.")
    await db.refresh(trigger)
    await inspection_service.dispatch_inspection_outbox(inspection_id=inspection.id)
    await db.refresh(trigger)
    await db.refresh(inspection)
    return trigger, inspection


async def _trigger_context(
    db: AsyncSession, integration: CrystalIndustrialIntegration
) -> tuple[CrystalDeployment | None, CrystalRecipeVersion | None]:
    deployment = (
        await db.scalar(_deployment_statement(integration.station_id))
        if integration.station_id
        else None
    )
    if deployment is None:
        return None, None
    version = await workspace_get(db, CrystalRecipeVersion, deployment.recipe_version_id)
    return deployment, version


def _deployment_statement(station_id: str):
    return (
        workspace_select(CrystalDeployment)
        .where(
            CrystalDeployment.station_id == station_id,
            CrystalDeployment.status == DeploymentStatus.ACTIVE.value,
        )
        .with_for_update()
    )


async def _station_integration(
    _db: AsyncSession, repo: IndustrialRepository, *, station_id: str | None, protocol: str
) -> CrystalIndustrialIntegration:
    integration = await repo.find_station_integration(station_id=station_id, protocol=protocol)
    if integration is None:
        raise HTTPException(
            status_code=404,
            detail="No MQTT industrial integration is configured for this station.",
        )
    return integration


async def list_integrations(
    db: AsyncSession, *, user_id: str
) -> list[CrystalIndustrialIntegration]:
    await authorize_crystal_operator(db, user_id)
    return await _repo(db).list_integrations()


async def get_integration(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id)
    entity = await _repo(db).get_integration(integration_id)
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
    delivery_state.resolve_trigger_expiry_seconds(timeout_settings)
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
    if protocol == "mqtt":
        result = MqttAdapter().validate_configuration(
            endpoint=endpoint,
            node_mappings=node_mappings,
            handshake=handshake,
            credentials=credentials,
            certificate_pem=certificate_pem,
        )
        if not result.configuration_valid:
            raise HTTPException(status_code=422, detail=result.message)
    try:
        await _repo(db).add_integration(entity)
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
    connection_fields = {
        "station_id",
        "endpoint",
        "node_mappings",
        "handshake",
        "credentials",
        "certificate_pem",
    }
    connection_changed = any(
        key in connection_fields and value is not None for key, value in changes.items()
    )
    cipher = IntegrationSecretCipher()
    for key, value in changes.items():
        if value is None:
            continue
        if key == "node_mappings":
            entity.node_mappings_json = value
        elif key == "handshake":
            entity.handshake_json = value
        elif key == "timeout_settings":
            delivery_state.resolve_trigger_expiry_seconds(value)
            entity.timeout_settings_json = value
        elif key == "credentials":
            entity.encrypted_credentials = cipher.encrypt(value) if value else None
        else:
            setattr(entity, key, value)
    if entity.protocol == "mqtt":
        credentials = (
            cipher.decrypt(entity.encrypted_credentials) if entity.encrypted_credentials else {}
        )
        result = MqttAdapter().validate_configuration(
            endpoint=entity.endpoint,
            node_mappings=entity.node_mappings_json,
            handshake=entity.handshake_json,
            credentials=credentials,
            certificate_pem=entity.certificate_pem,
        )
        if not result.configuration_valid:
            raise HTTPException(status_code=422, detail=result.message)
        if connection_changed:
            capability = dict(entity.capability_json or {})
            capability.update(
                {
                    "protocol": "mqtt",
                    "live_connection_supported": True,
                    "connected": False,
                    "heartbeat": False,
                    "reported_by": "configuration_test",
                    "detail": result.message,
                    "failure_detail": None,
                }
            )
            entity.capability_json = capability
            entity.status = IndustrialConnectionStatus.CONFIG_VALID.value
            entity.last_heartbeat_at = None
            entity.last_report_at = None
            entity.last_error = None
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
    if isinstance(adapter, (OpcUaAdapter, MqttAdapter)):
        # Configuration policy only: live MQTT connectivity is reported by the
        # factory-local runtime connector from real broker observations.
        result = adapter.validate_configuration(
            endpoint=entity.endpoint,
            node_mappings=entity.node_mappings_json,
            handshake=entity.handshake_json,
            credentials=credentials,
            certificate_pem=entity.certificate_pem,
        )
    else:
        maybe_result = adapter.test_connection(
            endpoint=entity.endpoint,
            node_mappings=entity.node_mappings_json,
            handshake=entity.handshake_json,
            credentials=credentials,
            certificate_pem=entity.certificate_pem,
        )
        result = await maybe_result if inspect.isawaitable(maybe_result) else maybe_result
    observed = result.configuration_valid and delivery_state.has_recent_connector_report(
        cast(Any, entity)
    )
    entity.last_tested_at = datetime.now(UTC)
    if entity.protocol == "mqtt":
        capability = dict(entity.capability_json or {})
        capability.update(
            {
                "protocol": "mqtt",
                "live_connection_supported": True,
                "connected": observed,
                "heartbeat": bool(capability.get("heartbeat")) if observed else False,
                "reported_by": "runtime_connector" if observed else "configuration_test",
                "detail": result.message,
                "failure_detail": None if result.configuration_valid else result.message,
            }
        )
        entity.capability_json = capability
        entity.status = (
            IndustrialConnectionStatus.CONNECTED.value
            if observed
            else IndustrialConnectionStatus.CONFIG_VALID.value
            if result.configuration_valid
            else IndustrialConnectionStatus.ERROR.value
        )
        entity.last_heartbeat_at = entity.last_heartbeat_at if observed else None
        entity.last_error = (
            None
            if observed
            else result.message
            if not result.configuration_valid
            else capability.get("failure_detail") or entity.last_error
        )
    else:
        capability = dict(entity.capability_json or {})
        capability.update(
            {
                "protocol": entity.protocol,
                "live_connection_supported": False,
                "connected": bool(result.connected),
                "heartbeat": bool(result.heartbeat),
                "reported_by": "configuration_test",
                "detail": result.message,
                "failure_detail": None if result.configuration_valid else result.message,
            }
        )
        entity.capability_json = capability
        entity.last_heartbeat_at = (
            datetime.now(UTC) if result.connected and result.heartbeat else None
        )
        entity.status = (
            IndustrialConnectionStatus.CONNECTED.value
            if result.connected
            else IndustrialConnectionStatus.CONFIG_VALID.value
            if result.configuration_valid
            else IndustrialConnectionStatus.ERROR.value
        )
        entity.last_error = (
            None if result.connected or result.configuration_valid else result.message
        )
    await db.flush()
    await AuditRepository(db).log(
        "crystal.integration.tested",
        user_id=user_id,
        resource_type="crystal_industrial_integration",
        resource_id=entity.id,
        metadata={"connected": result.connected, "observed": observed},
    )
    await db.commit()
    await db.refresh(entity)
    return entity


async def heartbeat(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await get_integration(db, user_id=user_id, integration_id=integration_id)
    if entity.protocol == "opcua":
        raise HTTPException(
            status_code=501,
            detail="Live OPC UA/MQTT heartbeat verification is not implemented.",
        )
    if entity.protocol == "mqtt":
        if not (
            delivery_state.has_recent_connector_report(cast(Any, entity))
            and (entity.capability_json or {}).get("heartbeat") is True
        ):
            raise HTTPException(
                status_code=409,
                detail="MQTT heartbeat has not been observed by the runtime connector.",
            )
        return entity
    return await test_integration(db, user_id=user_id, integration_id=integration_id)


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
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
    camera_id: str | None = None,
    captured_at: datetime | None = None,
    acquisition_started_at: datetime | None = None,
    acquisition_ended_at: datetime | None = None,
    frame_number: int | None = None,
    source_generation: int | None = None,
) -> tuple[CrystalIndustrialTrigger, object]:
    await authorize_crystal_operator(db, user_id, editor=True)
    integration = await get_integration(db, user_id=user_id, integration_id=integration_id)
    resolved_issued, resolved_expires = delivery_state.resolve_trigger_expiry(
        timeout_settings=integration.timeout_settings_json or {},
        issued_at=issued_at or datetime.now(UTC),
        expires_at=expires_at,
    )
    capture_values = (
        captured_at,
        acquisition_started_at,
        acquisition_ended_at,
        frame_number,
    )
    if camera_id is not None and any(value is not None for value in capture_values):
        if (
            captured_at is None
            or acquisition_started_at is None
            or acquisition_ended_at is None
            or frame_number is None
            or resolved_issued is None
            or resolved_expires is None
        ):
            raise HTTPException(
                status_code=422,
                detail="Camera acquisition must fall within the industrial trigger window.",
            )
        if (
            acquisition_started_at < resolved_issued
            or acquisition_ended_at > resolved_expires
            or acquisition_started_at > acquisition_ended_at
            or captured_at < acquisition_started_at
            or captured_at > acquisition_ended_at
        ):
            raise HTTPException(
                status_code=422,
                detail="Camera acquisition must fall within the industrial trigger window.",
            )
    request = _TriggerRequest(
        integration_id=integration_id,
        sequence_id=sequence_id,
        product_id=product_id,
        batch_id=batch_id,
        filename=filename,
        content=content,
        content_type=content_type,
        issued_at=resolved_issued,
        expires_at=resolved_expires,
        camera_id=camera_id,
        captured_at=captured_at,
        acquisition_started_at=acquisition_started_at,
        acquisition_ended_at=acquisition_ended_at,
        frame_number=frame_number,
        source_generation=source_generation,
    )
    repo = _repo(db)
    fingerprint = _trigger_request_fingerprint(request)
    existing = await repo.find_sequence_trigger(
        integration_id=integration_id, sequence_id=sequence_id
    )
    if existing is not None:
        return await _resolve_trigger_duplicate(db, repo, existing, request_fingerprint=fingerprint)

    deployment, version = await _trigger_context(db, integration)
    if deployment is None or version is None:
        if deployment is None:
            return await _persist_unconfigured_trigger(
                db, repo, integration_id, request, fingerprint
            )
        raise HTTPException(status_code=409, detail="Active recipe version is unavailable.")
    return await _persist_trigger_inspection(
        db,
        repo,
        user_id=user_id,
        context=_ActiveTriggerContext(
            integration=integration,
            deployment=deployment,
            version=version,
        ),
        request=request,
        fingerprint=fingerprint,
    )


async def acknowledge_delivery(
    db: AsyncSession, *, user_id: str, delivery_id: str, reason: str | None = None
) -> CrystalIndustrialDelivery:
    await authorize_crystal_operator(db, user_id, editor=True)
    repo = _repo(db)
    delivery = await repo.get_delivery(delivery_id, for_update=True)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    trigger = await repo.get_trigger(delivery.trigger_id)
    if trigger is None:
        raise HTTPException(status_code=404, detail="Industrial trigger not found.")
    integration = await repo.get_integration(trigger.integration_id)
    if integration is None:
        raise HTTPException(status_code=404, detail="Industrial integration not found.")
    if delivery.status == IndustrialDeliveryStatus.ACKNOWLEDGED.value:
        return delivery
    if delivery.status != IndustrialDeliveryStatus.DELIVERED.value:
        raise HTTPException(status_code=409, detail="Delivery has not been sent.")
    resolved_reason = (
        (reason or "").strip() if reason is not None else "Legacy client did not supply a reason."
    )
    if not resolved_reason:
        raise HTTPException(status_code=422, detail="A manual acknowledgement reason is required.")
    moment = datetime.now(UTC)
    delivery.status = IndustrialDeliveryStatus.ACKNOWLEDGED.value
    delivery.acknowledged_at = moment
    delivery.ack_source = "manual"
    delivery.acknowledged_by_id = user_id
    delivery.ack_reason = resolved_reason
    delivery_state.observe_durable_ack(
        delivery, ack_type="manual", protocol=integration.protocol, moment=moment
    )
    await AuditRepository(db).log(
        "crystal.delivery.manually_acknowledged",
        user_id=user_id,
        resource_type="crystal_industrial_delivery",
        resource_id=delivery.id,
        metadata={"reason": resolved_reason, "integration_id": integration.id},
    )
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def replay_deliveries(
    db: AsyncSession, *, user_id: str, integration_id: str, limit: int = 100
) -> list[CrystalIndustrialDelivery]:
    await authorize_crystal_operator(db, user_id, editor=True)
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    items = await _repo(db).claim_replay_deliveries(integration_id, limit=limit)
    await db.commit()
    return items


async def list_triggers(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> list[CrystalIndustrialTrigger]:
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    return await _repo(db).list_triggers(integration_id)


async def list_deliveries(
    db: AsyncSession, *, user_id: str, integration_id: str
) -> list[CrystalIndustrialDelivery]:
    await get_integration(db, user_id=user_id, integration_id=integration_id)
    return await _repo(db).list_deliveries(integration_id)


async def record_inspection_result(
    db: AsyncSession,
    *,
    inspection_id: str,
    status: str,
    decision: str | None,
    error_message: str | None = None,
) -> None:
    repo = _repo(db)
    trigger = await repo.find_inspection_trigger(inspection_id)
    if trigger is None:
        return
    delivery = await repo.get_delivery_for_trigger(trigger.id, for_update=True)
    payload = dict(
        delivery.payload_json
        if delivery is not None and delivery.payload_json
        else delivery_state.build_delivery_payload(trigger)
    )
    if delivery is None:
        delivery = await repo.add_delivery(
            CrystalIndustrialDelivery(
                trigger_id=trigger.id,
                delivery_key=delivery_key_for(trigger.integration_id, trigger.sequence_id),
                payload_json=payload,
            )
        )
    payload.setdefault("event_id", delivery_state.build_delivery_payload(trigger)["event_id"])
    if not payload.get("issued_at"):
        payload["issued_at"] = datetime.now(UTC).isoformat()
    decision_value = decision or (
        InspectionDecision.ERROR.value
        if status == ExecutionStatus.FAILED.value
        else payload.get("result")
    )
    payload.update(
        {
            "sequence_id": trigger.sequence_id,
            "product_id": trigger.product_id,
            "batch_id": trigger.batch_id,
            "inspection_id": inspection_id,
            "status": status,
            "decision": decision_value,
            "result": decision_value,
            "error": error_message or payload.get("error"),
        }
    )
    if payload == (delivery.payload_json or {}) and trigger.status == status:
        return
    trigger.status = status
    trigger.error_message = error_message
    delivery.payload_json = payload
    delivery.status = IndustrialDeliveryStatus.PENDING.value
    delivery.delivered_at = None
    delivery.broker_acked_at = None
    delivery.broker_message_id = None
    delivery.acknowledged_at = None
    delivery.ack_source = None
    delivery.acknowledged_by_id = None
    delivery.ack_reason = None
    await db.flush()


# Runtime connector facing operations ------------------------------------------


def _runtime_qos(integration: CrystalIndustrialIntegration) -> dict[str, int]:
    handshake = integration.handshake_json or {}
    raw_qos = handshake.get("qos")
    qos = raw_qos if isinstance(raw_qos, dict) else {}
    publish = qos.get("publish_qos", handshake.get("publish_qos", 1))
    subscribe = qos.get("subscribe_qos", handshake.get("subscribe_qos", 1))
    return {"subscribe_qos": int(subscribe), "publish_qos": int(publish)}


def _runtime_reconnect(integration: CrystalIndustrialIntegration) -> dict[str, float | int]:
    handshake = integration.handshake_json or {}
    raw_reconnect = handshake.get("reconnect")
    reconnect = raw_reconnect if isinstance(raw_reconnect, dict) else {}
    return {
        "max_attempts": int(reconnect.get("max_attempts", 8)),
        "initial_backoff_seconds": float(reconnect.get("initial_backoff_seconds", 0.5)),
        "max_backoff_seconds": float(reconnect.get("max_backoff_seconds", 8.0)),
    }


async def runtime_integration_config(
    db: AsyncSession, *, station_id: str | None
) -> IndustrialRuntimeConfigResponse:
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    credentials: dict[str, str] = {}
    if integration.encrypted_credentials:
        credentials = IntegrationSecretCipher().decrypt(integration.encrypted_credentials)
    mappings = dict(integration.node_mappings_json or {})
    topics = {
        "trigger_topic": mappings["trigger_topic"],
        "result_topic": mappings["result_topic"],
        "heartbeat_topic": mappings["heartbeat_topic"],
    }
    if mappings.get("ack_topic"):
        topics["ack_topic"] = mappings["ack_topic"]
    handshake = integration.handshake_json or {}
    allowed_hosts = mqtt_allowed_hosts()
    if not allowed_hosts:
        configured_host = urlsplit(integration.endpoint).hostname
        allowed_hosts = {configured_host} if configured_host else set()
    certificate = credentials.pop("client_cert_pem", None)
    client_key = credentials.pop("client_key_pem", None)
    return IndustrialRuntimeConfigResponse(
        integration_id=integration.id,
        station_id=integration.station_id,
        endpoint=integration.endpoint,
        topics=topics,
        qos=_runtime_qos(integration),
        reconnect=_runtime_reconnect(integration),
        credentials=credentials,
        ca_pem=integration.certificate_pem,
        client_cert_pem=certificate,
        client_key_pem=client_key,
        allowed_hosts=sorted(allowed_hosts),
        allow_insecure_simulation=handshake.get("allow_insecure_simulation") is True,
        max_payload_bytes=settings.INDUSTRIAL_MQTT_MAX_PAYLOAD_BYTES,
        trigger_expiry_seconds=delivery_state.resolve_trigger_expiry_seconds(
            integration.timeout_settings_json or {}
        ),
        heartbeat_interval_seconds=float(handshake.get("heartbeat_interval_seconds", 5.0)),
        poll_interval_seconds=float(handshake.get("poll_interval_seconds", 2.0)),
    )


async def runtime_report_connection(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    payload: IndustrialConnectionReportRequest,
    camera_id: str | None = None,
) -> CrystalIndustrialIntegration:
    await authorize_crystal_operator(db, user_id, editor=True)
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    delivery_state.apply_capability_report(
        integration,
        protocol="mqtt",
        connected=payload.connected,
        heartbeat=payload.heartbeat,
        detail=payload.detail,
        failure_detail=payload.detail if not payload.connected else None,
        error_type=payload.error_type,
        reported_by="runtime_connector",
    )
    await db.flush()
    await AuditRepository(db).log(
        "crystal.integration.runtime_report",
        user_id=user_id,
        resource_type="crystal_industrial_integration",
        resource_id=integration.id,
        metadata={
            "connected": payload.connected,
            "heartbeat": payload.heartbeat,
            **({"camera_id": camera_id} if camera_id is not None else {}),
        },
    )
    await db.commit()
    await db.refresh(integration)
    return integration


async def runtime_pending_deliveries(
    db: AsyncSession, *, station_id: str | None, limit: int = 20
) -> list[IndustrialPendingDelivery]:
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    rows = await repo.list_pending_deliveries_with_triggers(
        integration.id, limit=max(1, min(limit, RUNTIME_DELIVERY_LIMIT))
    )
    mappings = dict(integration.node_mappings_json or {})
    result_topic = mappings.get("result_topic", "")
    items: list[IndustrialPendingDelivery] = []
    for delivery, trigger in rows:
        payload = dict(delivery.payload_json or {})
        if payload.get("status") not in {"completed", "failed"}:
            continue
        items.append(
            IndustrialPendingDelivery(
                id=delivery.id,
                sequence_id=trigger.sequence_id,
                product_id=trigger.product_id,
                delivery_key=delivery.delivery_key,
                result_topic=result_topic,
                payload_json=payload,
                attempt_count=int(delivery.attempt_count or 0),
            )
        )
    return items


async def runtime_delivery_failure(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    delivery_id: str,
    error_type: str,
    attempt_number: int,
) -> CrystalIndustrialDelivery:
    await authorize_crystal_operator(db, user_id, editor=True)
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    delivery = await repo.get_delivery(delivery_id, for_update=True)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    trigger = await repo.get_trigger(delivery.trigger_id)
    if trigger is None or trigger.integration_id != integration.id:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    if (
        int(delivery.attempt_count or 0) == attempt_number
        and delivery.last_error == f"delivery publish failed: {error_type}"
    ):
        return delivery
    if delivery.status != IndustrialDeliveryStatus.PENDING.value:
        raise HTTPException(status_code=409, detail="Delivery is not pending.")
    expected_attempt = int(delivery.attempt_count or 0) + 1
    if attempt_number != expected_attempt:
        raise HTTPException(status_code=409, detail="Delivery failure attempt is stale.")
    await delivery_state.mark_delivery_failure(
        delivery,
        error_type=error_type,
        protocol=integration.protocol,
    )
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def runtime_broker_ack(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    delivery_id: str,
    payload: IndustrialBrokerAckRequest,
) -> CrystalIndustrialDelivery:
    await authorize_crystal_operator(db, user_id, editor=True)
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    delivery = await repo.get_delivery(delivery_id, for_update=True)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    trigger = await repo.get_trigger(delivery.trigger_id)
    if trigger is None or trigger.integration_id != integration.id:
        raise HTTPException(status_code=404, detail="Industrial delivery not found.")
    if delivery.status == IndustrialDeliveryStatus.ACKNOWLEDGED.value:
        return delivery
    if delivery.status == IndustrialDeliveryStatus.DELIVERED.value:
        if delivery.broker_message_id == payload.broker_message_id:
            return delivery
        raise HTTPException(
            status_code=409, detail="Delivery was acknowledged by a different publish."
        )
    if delivery.status != IndustrialDeliveryStatus.PENDING.value:
        raise HTTPException(status_code=409, detail="Delivery is not pending.")
    if (delivery.payload_json or {}).get("status") not in {"completed", "failed"}:
        raise HTTPException(status_code=409, detail="Delivery has no terminal inspection result.")
    await delivery_state.record_broker_ack(
        delivery,
        broker_message_id=payload.broker_message_id,
        protocol=integration.protocol,
    )
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def runtime_acknowledge(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    payload: IndustrialDownstreamAckRequest,
) -> CrystalIndustrialDelivery:
    await authorize_crystal_operator(db, user_id, editor=True)
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    delivery = await delivery_state.acknowledge_downstream(
        repo,
        integration,
        sequence_id=payload.sequence_id,
        product_id=payload.product_id,
    )
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def runtime_trigger(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None,
    payload: IndustrialRuntimeTriggerRequest,
    camera_id: str | None = None,
) -> CrystalIndustrialTrigger:
    repo = _repo(db)
    integration = await _station_integration(db, repo, station_id=station_id, protocol="mqtt")
    content = b""
    if payload.image_base64 is not None:
        try:
            content = base64.b64decode(payload.image_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="Trigger image payload is not valid base64."
            ) from exc
    if len(content) > settings.STORAGE_MAX_OBJECT_BYTES:
        raise HTTPException(status_code=413, detail="Trigger image exceeds the size limit.")
    if payload.camera_id is not None and camera_id is not None and payload.camera_id != camera_id:
        raise HTTPException(
            status_code=409, detail="Trigger camera identity does not match runtime."
        )
    trigger, _inspection = await trigger_inspection(
        db,
        user_id=user_id,
        integration_id=integration.id,
        sequence_id=payload.sequence_id,
        product_id=payload.product_id,
        batch_id=payload.batch_id,
        filename=payload.effective_filename,
        content=content,
        content_type=payload.effective_content_type,
        issued_at=payload.issued_at,
        expires_at=payload.expires_at,
        camera_id=camera_id or payload.camera_id,
        captured_at=payload.captured_at,
        acquisition_started_at=payload.acquisition_started_at,
        acquisition_ended_at=payload.acquisition_ended_at,
        frame_number=payload.frame_number,
        source_generation=payload.source_generation,
    )
    return trigger
