"""HTTP routes for camera management and standalone-runtime control plane."""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.calibration.schemas import CalibrationRead
from backend.modules.crystal.cameras.live_preview import (
    open_camera_preview,
    stream_camera_preview,
)
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.cameras.runtime_controller import start_continuous_runtime
from backend.modules.crystal.cameras.schemas import (
    CameraCreate,
    CameraHealthResponse,
    CameraResponse,
    CameraUpdate,
    RuntimeEventRequest,
    RuntimeEventResponse,
    RuntimeHeartbeatRequest,
    RuntimeRecipeResponse,
    RuntimeRegisterRequest,
    RuntimeRegisterResponse,
    RuntimeStartResponse,
)
from backend.modules.crystal.cameras.service import CameraService
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
from backend.modules.crystal.integrations import service as industrial_service
from backend.modules.crystal.integrations.schemas import (
    IndustrialBrokerAckRequest,
    IndustrialConnectionReportRequest,
    IndustrialDeliveryFailureRequest,
    IndustrialDeliveryResponse,
    IndustrialDownstreamAckRequest,
    IndustrialIntegrationResponse,
    IndustrialPendingDelivery,
    IndustrialRuntimeConfigResponse,
    IndustrialRuntimeTriggerRequest,
    IndustrialTriggerResponse,
)
from backend.modules.identity.public import Principal

router = APIRouter()


async def _runtime_camera(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> CrystalCamera:
    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Runtime bearer authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await CameraService(db).authenticate_runtime(token.strip())


@router.post(
    "/cameras/runtime/register",
    response_model=RuntimeRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_runtime(
    payload: RuntimeRegisterRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RuntimeRegisterResponse:
    camera, token = await CameraService(db).register_runtime(
        user_id=current_user.id, **payload.model_dump()
    )
    return RuntimeRegisterResponse(camera_id=camera.id, token=token)


@router.post("/cameras/runtime/heartbeat", response_model=CameraResponse)
async def runtime_heartbeat(
    payload: RuntimeHeartbeatRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> CameraResponse:
    entity = await CameraService(db).heartbeat(camera, payload)
    return CameraResponse.model_validate(entity)


@router.get("/cameras/runtime/recipe", response_model=RuntimeRecipeResponse)
async def runtime_recipe(
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> RuntimeRecipeResponse:
    return await CameraService(db).get_recipe(camera)


@router.get("/cameras/runtime/artifacts/{model_version_id}")
async def runtime_artifact(
    model_version_id: str,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> Response:
    version, content = await CameraService(db).get_runtime_artifact(camera, model_version_id)
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "X-Model-Checksum": version.checksum,
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/cameras/runtime/calibrations/{calibration_id}", response_model=CalibrationRead)
async def runtime_calibration(
    calibration_id: str,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> CalibrationRead:
    entity = await CameraService(db).get_runtime_calibration(camera, calibration_id)
    return CalibrationRead.model_validate(entity)


@router.post("/cameras/runtime/events", response_model=RuntimeEventResponse)
async def runtime_events(
    payload: RuntimeEventRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> RuntimeEventResponse:
    return await CameraService(db).ingest_event(camera, payload)


@router.get("/cameras/runtime/industrial/config", response_model=IndustrialRuntimeConfigResponse)
async def runtime_industrial_config(
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialRuntimeConfigResponse:
    return await industrial_service.runtime_integration_config(db, station_id=camera.station_id)


@router.post(
    "/cameras/runtime/industrial/connection",
    response_model=IndustrialIntegrationResponse,
)
async def runtime_industrial_connection(
    payload: IndustrialConnectionReportRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialIntegrationResponse:
    entity = await industrial_service.runtime_report_connection(
        db,
        user_id=camera.created_by_id,
        station_id=camera.station_id,
        payload=payload,
        camera_id=camera.id,
    )
    return IndustrialIntegrationResponse.model_validate(entity)


@router.get(
    "/cameras/runtime/industrial/deliveries",
    response_model=list[IndustrialPendingDelivery],
)
async def runtime_industrial_deliveries(
    limit: int = Query(default=20, ge=1, le=100),
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> list[IndustrialPendingDelivery]:
    return await industrial_service.runtime_pending_deliveries(
        db, station_id=camera.station_id, limit=limit
    )


@router.post(
    "/cameras/runtime/industrial/deliveries/{delivery_id}/broker-ack",
    response_model=IndustrialDeliveryResponse,
)
async def runtime_industrial_broker_ack(
    delivery_id: str,
    payload: IndustrialBrokerAckRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialDeliveryResponse:
    entity = await industrial_service.runtime_broker_ack(
        db,
        user_id=camera.created_by_id,
        station_id=camera.station_id,
        delivery_id=delivery_id,
        payload=payload,
    )
    return IndustrialDeliveryResponse.model_validate(entity)


@router.post(
    "/cameras/runtime/industrial/deliveries/{delivery_id}/failure",
    response_model=IndustrialDeliveryResponse,
)
async def runtime_industrial_delivery_failure(
    delivery_id: str,
    payload: IndustrialDeliveryFailureRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialDeliveryResponse:
    entity = await industrial_service.runtime_delivery_failure(
        db,
        user_id=camera.created_by_id,
        station_id=camera.station_id,
        delivery_id=delivery_id,
        error_type=payload.error_type,
        attempt_number=payload.attempt_number,
    )
    return IndustrialDeliveryResponse.model_validate(entity)


@router.post("/cameras/runtime/industrial/ack", response_model=IndustrialDeliveryResponse)
async def runtime_industrial_ack(
    payload: IndustrialDownstreamAckRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialDeliveryResponse:
    entity = await industrial_service.runtime_acknowledge(
        db,
        user_id=camera.created_by_id,
        station_id=camera.station_id,
        payload=payload,
    )
    return IndustrialDeliveryResponse.model_validate(entity)


@router.post("/cameras/runtime/industrial/trigger", response_model=IndustrialTriggerResponse)
async def runtime_industrial_trigger(
    payload: IndustrialRuntimeTriggerRequest,
    camera: CrystalCamera = Depends(_runtime_camera),
    db: AsyncSession = Depends(get_db),
) -> IndustrialTriggerResponse:
    trigger = await industrial_service.runtime_trigger(
        db,
        user_id=camera.created_by_id,
        station_id=camera.station_id,
        payload=payload,
        camera_id=camera.id,
    )
    return IndustrialTriggerResponse(
        id=trigger.id,
        integration_id=trigger.integration_id,
        inspection_id=trigger.inspection_id,
        sequence_id=trigger.sequence_id,
        product_id=trigger.product_id,
        batch_id=trigger.batch_id,
        status=trigger.status,
        error_message=trigger.error_message,
        expires_at=trigger.expires_at,
        created_at=trigger.created_at,
    )


@router.get("/cameras", response_model=list[CameraResponse])
async def list_cameras(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> list[CameraResponse]:
    entities = await CameraService(db).list_cameras(
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )
    return [CameraResponse.model_validate(entity) for entity in entities]


@router.post("/cameras", response_model=CameraResponse, status_code=status.HTTP_201_CREATED)
async def create_camera(
    payload: CameraCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CameraResponse:
    entity = await CameraService(db).create_camera(user_id=current_user.id, **payload.model_dump())
    return CameraResponse.model_validate(entity)


@router.get("/cameras/{camera_id}/health", response_model=CameraHealthResponse)
async def camera_health(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CameraHealthResponse:
    service = CameraService(db)
    camera = await service.get_camera(user_id=current_user.id, camera_id=camera_id)
    return await service.get_health(camera)


@router.get("/cameras/{camera_id}/preview", response_class=Response)
async def camera_preview(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> Response:
    service = CameraService(db)
    camera = await service.get_camera(user_id=current_user.id, camera_id=camera_id)
    content = await service.get_preview(camera)
    cache_seconds = getattr(settings, "CRYSTAL_CAMERA_PREVIEW_CACHE_SECONDS", 300)
    return Response(
        content=content,
        media_type="image/jpeg",
        headers={
            "Cache-Control": f"private, max-age={cache_seconds}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/cameras/{camera_id}/preview/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def camera_preview_stream(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> StreamingResponse:
    service = CameraService(db)
    runtime = await open_camera_preview(service, current_user.id, camera_id)
    first_frame = runtime.first_frame
    if first_frame is None:
        await runtime.close()
        raise HTTPException(status_code=503, detail="Camera preview returned no first frame.")

    return StreamingResponse(
        stream_camera_preview(runtime, camera_id, current_user.id),
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Crystal-Frame-Format": "uint32be-jpeg",
        },
    )


@router.post(
    "/cameras/{camera_id}/runtime/start",
    response_model=RuntimeStartResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_camera_runtime(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> RuntimeStartResponse:
    """Start a continuous-inference runtime for this camera.

    Spawns a detached ``crystal-runtime --continuous`` process that connects
    back to the API, fetches the active recipe, downloads the approved model
    artifact and publishes detection results via heartbeats.
    """
    camera, _token = await start_continuous_runtime(
        db, user_id=current_user.id, camera_id=camera_id
    )
    return RuntimeStartResponse(
        camera_id=camera.id,
        status="started",
        message="Continuous inference runtime started. Detections will appear shortly.",
    )


@router.get("/cameras/{camera_id}", response_model=CameraResponse)
async def get_camera(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CameraResponse:
    entity = await CameraService(db).get_camera(user_id=current_user.id, camera_id=camera_id)
    return CameraResponse.model_validate(entity)


@router.patch("/cameras/{camera_id}", response_model=CameraResponse)
async def update_camera(
    camera_id: str,
    payload: CameraUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> CameraResponse:
    entity = await CameraService(db).update_camera(
        user_id=current_user.id,
        camera_id=camera_id,
        **payload.model_dump(exclude_unset=True),
    )
    return CameraResponse.model_validate(entity)


@router.delete("/cameras/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(
    camera_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
) -> None:
    await CameraService(db).delete_camera(user_id=current_user.id, camera_id=camera_id)
