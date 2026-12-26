"""Manual lightweight recovery without Celery Beat."""

from __future__ import annotations

import asyncio

from backend.core.db.session import SessionLocal
from backend.modules.crystal.inspections.service import InspectionService
from backend.modules.crystal.training import service


async def recover() -> tuple[int, int]:
    async with SessionLocal() as db:
        inspections = await InspectionService(db).recover_inspections(limit=100)
        training = await service.recover_stale_jobs(db)
        await db.commit()
        return inspections, training


if __name__ == "__main__":
    inspections, training = asyncio.run(recover())
    print(  # noqa: T201 - explicit CLI output
        f"Recovery complete: inspections={inspections}, training={training}",
        flush=True,
    )
