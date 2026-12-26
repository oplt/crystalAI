"""HTTP routes for camera management and standalone-runtime control plane."""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.calibration.schemas import CalibrationRead
from backend.modules.crystal.cameras.models import CrystalCamera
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
)
from backend.modules.crystal.cameras.service import CameraService
from backend.modules.crystal.dependencies import get_crystal_principal as get_current_principal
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
