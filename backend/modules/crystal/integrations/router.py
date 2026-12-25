from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.crystal.integrations import service
from backend.modules.crystal.integrations.models import (
    CrystalIndustrialDelivery,
    CrystalIndustrialTrigger,
)
from backend.modules.crystal.integrations.schemas import (
    IndustrialDeliveryResponse,
    IndustrialIntegrationCreate,
    IndustrialIntegrationResponse,
    IndustrialIntegrationUpdate,
    IndustrialTriggerResponse,
)
from backend.modules.crystal.uploads import read_bounded_upload
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


@router.get("/industrial-integrations", response_model=list[IndustrialIntegrationResponse])
async def list_integrations(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    items = await service.list_integrations(db, user_id=current_user.id, project_id=project_id)
    return [IndustrialIntegrationResponse.model_validate(item) for item in items]


@router.post(
    "/industrial-integrations",
    response_model=IndustrialIntegrationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_integration(
    payload: IndustrialIntegrationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.create_integration(
        db,
        user_id=current_user.id,
        project_id=payload.project_id,
        station_id=payload.station_id,
        name=payload.name,
        protocol=payload.protocol,
        endpoint=payload.endpoint,
        node_mappings=payload.node_mappings,
        handshake=payload.handshake,
        timeout_settings=payload.timeout_settings,
        credentials=payload.credentials,
        certificate_pem=payload.certificate_pem,
    )
    return IndustrialIntegrationResponse.model_validate(entity)


@router.get(
    "/industrial-integrations/{integration_id}", response_model=IndustrialIntegrationResponse
)
async def get_integration(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return IndustrialIntegrationResponse.model_validate(
        await service.get_integration(db, user_id=current_user.id, integration_id=integration_id)
    )


@router.patch(
    "/industrial-integrations/{integration_id}", response_model=IndustrialIntegrationResponse
)
async def update_integration(
    integration_id: str,
    payload: IndustrialIntegrationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    entity = await service.update_integration(
        db,
        user_id=current_user.id,
        integration_id=integration_id,
        changes=payload.model_dump(exclude_unset=True),
    )
    return IndustrialIntegrationResponse.model_validate(entity)


@router.post(
    "/industrial-integrations/{integration_id}/test", response_model=IndustrialIntegrationResponse
)
async def test_integration(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return IndustrialIntegrationResponse.model_validate(
        await service.test_integration(db, user_id=current_user.id, integration_id=integration_id)
    )


@router.post(
    "/industrial-integrations/{integration_id}/heartbeat",
    response_model=IndustrialIntegrationResponse,
)
async def heartbeat(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return IndustrialIntegrationResponse.model_validate(
        await service.heartbeat(db, user_id=current_user.id, integration_id=integration_id)
    )


@router.post(
    "/industrial-integrations/{integration_id}/trigger", response_model=IndustrialTriggerResponse
)
async def trigger_inspection(  # noqa: PLR0913, PLR0917
    integration_id: str,
    sequence_id: str = Form(..., min_length=1, max_length=128),
    product_id: str | None = Form(default=None, min_length=1, max_length=128),
    batch_id: str | None = Form(default=None, min_length=1, max_length=128),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    content = await read_bounded_upload(
        file, max_bytes=settings.STORAGE_MAX_OBJECT_BYTES, label="industrial inspection image"
    )
    trigger, _inspection = await service.trigger_inspection(
        db,
        user_id=current_user.id,
        integration_id=integration_id,
        sequence_id=sequence_id,
        product_id=product_id,
        batch_id=batch_id,
        filename=file.filename or "industrial-trigger.png",
        content=content,
        content_type=file.content_type or "application/octet-stream",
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
        created_at=trigger.created_at,
    )


@router.get(
    "/industrial-integrations/{integration_id}/triggers",
    response_model=list[IndustrialTriggerResponse],
)
async def list_triggers(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    integration = await service.get_integration(
        db, user_id=current_user.id, integration_id=integration_id
    )
    items = list(
        (
            await db.execute(
                select(CrystalIndustrialTrigger)
                .where(CrystalIndustrialTrigger.integration_id == integration.id)
                .order_by(CrystalIndustrialTrigger.created_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return [
        IndustrialTriggerResponse(
            id=x.id,
            integration_id=x.integration_id,
            inspection_id=x.inspection_id,
            sequence_id=x.sequence_id,
            product_id=x.product_id,
            batch_id=x.batch_id,
            status=x.status,
            error_message=x.error_message,
            created_at=x.created_at,
        )
        for x in items
    ]


@router.get(
    "/industrial-integrations/{integration_id}/deliveries",
    response_model=list[IndustrialDeliveryResponse],
)
async def list_deliveries(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    await service.get_integration(db, user_id=current_user.id, integration_id=integration_id)
    stmt = (
        select(CrystalIndustrialDelivery)
        .join(
            CrystalIndustrialTrigger,
            CrystalIndustrialTrigger.id == CrystalIndustrialDelivery.trigger_id,
        )
        .where(CrystalIndustrialTrigger.integration_id == integration_id)
        .order_by(CrystalIndustrialDelivery.created_at.desc())
        .limit(100)
    )
    items = list((await db.execute(stmt)).scalars().all())
    return [IndustrialDeliveryResponse.model_validate(x) for x in items]


@router.post(
    "/industrial-deliveries/{delivery_id}/acknowledge", response_model=IndustrialDeliveryResponse
)
async def acknowledge_delivery(
    delivery_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return IndustrialDeliveryResponse.model_validate(
        await service.acknowledge_delivery(db, user_id=current_user.id, delivery_id=delivery_id)
    )


@router.post(
    "/industrial-integrations/{integration_id}/deliveries/replay",
    response_model=list[IndustrialDeliveryResponse],
)
async def replay_deliveries(
    integration_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    items = await service.replay_deliveries(
        db, user_id=current_user.id, integration_id=integration_id
    )
    return [IndustrialDeliveryResponse.model_validate(x) for x in items]
