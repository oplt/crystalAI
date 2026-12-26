"""Application use cases for the calibration registry."""

import hmac
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.crystal.calibration import repository
from backend.modules.crystal.calibration.models import CalibrationStatus, CrystalCalibration
from backend.modules.crystal.calibration.schemas import (
    CalibrationApproval,
    CalibrationCreate,
    CalibrationGeometry,
    CalibrationUncertainty,
    calibration_checksum,
)
from backend.modules.crystal.cameras.models import CrystalCamera
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get
from backend.modules.crystal.stations.models import CrystalStation


def _content_from_entity(entity: CrystalCalibration) -> dict[str, Any]:
    return {
        "version": entity.version,
        "station_id": entity.station_id,
        "camera_id": entity.camera_id,
        "lens_id": entity.lens_id,
        "geometry": entity.geometry_json,
        "uncertainty": entity.uncertainty_json,
        "notes": entity.notes,
    }


def _verify_entity(entity: CrystalCalibration) -> None:
    """Fail closed if stored content or its digest no longer agrees."""

    try:
        CalibrationGeometry.model_validate(entity.geometry_json)
        CalibrationUncertainty.model_validate(entity.uncertainty_json)
        expected = calibration_checksum(_content_from_entity(entity))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration content is invalid.",
        ) from exc
    if not hmac.compare_digest(expected, entity.checksum):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration checksum does not match its content.",
        )


async def create_calibration(
    db: AsyncSession, *, user_id: str, payload: CalibrationCreate
) -> CrystalCalibration:
    await authorize_crystal_operator(db, user_id, editor=True)
    station = await workspace_get(db, CrystalStation, payload.station_id)
    if station is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Station not found.")
    if payload.camera_id is not None:
        camera = await workspace_get(db, CrystalCamera, payload.camera_id)
        if camera is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found.")
        if camera.station_id != station.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Camera does not belong to the calibration station.",
            )

    existing = await repository.find_version(
        db,
        station_id=payload.station_id,
        camera_id=payload.camera_id,
        lens_id=payload.lens_id,
        version=payload.version,
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration version already exists for this scope.",
        )

    content = payload.model_dump(mode="json")
    checksum = calibration_checksum(content)
    try:
        entity = await repository.create_calibration(
            db,
            station_id=payload.station_id,
            camera_id=payload.camera_id,
            lens_id=payload.lens_id,
            version=payload.version,
            geometry_json=payload.geometry.model_dump(mode="json"),
            uncertainty_json=payload.uncertainty.model_dump(mode="json"),
            checksum=checksum,
            status=CalibrationStatus.UPLOADED.value,
            notes=payload.notes,
            created_by_id=user_id,
        )
        await db.commit()
        return entity
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration version already exists for this scope.",
        ) from exc


async def list_calibrations(
    db: AsyncSession,
    *,
    user_id: str,
    station_id: str | None = None,
    camera_id: str | None = None,
    lens_id: str | None = None,
    limit: int = 100,
) -> list[CrystalCalibration]:
    await authorize_crystal_operator(db, user_id)
    return await repository.list_calibrations(
        db,
        station_id=station_id,
        camera_id=camera_id,
        lens_id=lens_id,
        limit=limit,
    )


async def get_calibration(
    db: AsyncSession, *, user_id: str, calibration_id: str
) -> CrystalCalibration:
    await authorize_crystal_operator(db, user_id)
    entity = await repository.get_calibration(db, calibration_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Calibration not found.")
    return entity


async def review_calibration(
    db: AsyncSession,
    *,
    user_id: str,
    calibration_id: str,
    payload: CalibrationApproval,
) -> CrystalCalibration:
    await authorize_crystal_operator(db, user_id, editor=True)
    entity = await repository.get_calibration(db, calibration_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Calibration not found.")
    _verify_entity(entity)
    entity = await repository.update_calibration_status(
        db,
        entity,
        status=payload.status,
        approved_by_id=user_id,
        approval_notes=payload.notes,
    )
    await db.commit()
    return entity


async def get_approved_calibration(
    db: AsyncSession, *, user_id: str, calibration_id: str
) -> CrystalCalibration:
    """Resolve an approved version for runtime use, rejecting stale content."""

    entity = await get_calibration(db, user_id=user_id, calibration_id=calibration_id)
    if entity.status != CalibrationStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration version is not approved.",
        )
    _verify_entity(entity)
    return entity


async def get_approved_calibration_record(
    db: AsyncSession, *, calibration_id: str
) -> CrystalCalibration:
    """Resolve an approved record after the caller's runtime scope check."""

    entity = await repository.get_calibration(db, calibration_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Calibration not found.")
    if entity.status != CalibrationStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration version is not approved.",
        )
    _verify_entity(entity)
    return entity
